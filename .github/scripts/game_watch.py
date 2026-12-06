"""Game update watcher: tells a map maker what a game update changed, in Discord.

Two sources, neither needing the game client:

- The game's own files. OpenRS2's public archive (archive.openrs2.org) holds every Old School RuneScape cache.
  When a newer one appears, the two are downloaded and compared by the Java tool in tools/game-watch: new monsters,
  NPCs, items and objects, map icons and place names that came or went, and every region whose data changed, with
  a before and after picture of each changed area.
- The OSRS Wiki, once a day. Where a monster, an NPC or an item on the ground is, the game's files do not say (the
  server decides): the wiki's `locline` table does, some hours or days after an update. Its rows are compared with
  the last ones read, and pages or tiles that were not there are reported.

Run as `python game_watch.py <step>`:
    check    is there a newer cache than the last one reported? Sets the outputs `new`, `old_id`, `new_id`.
    report   download and compare the two caches (GAME_WATCH_OLD / GAME_WATCH_NEW, or the ones `check` found), post.
    wiki     read the wiki's spawn table, compare with the last reading, post what is new.
    failed   post that a step of the run failed, with the run's link and the error a step left behind.

Environment:
    GAME_WATCH_WEBHOOK_URL  the Discord webhook of the channel the alerts go to; nothing is posted without it
    GAME_WATCH_PING_USER_ID a Discord user id: the first message of each alert starts with that user's mention
                            and pings them; no one is pinged without it, and no one else ever is
    DRY_RUN                 "true" prints the messages and posts nothing (default)
    GAME_WATCH_STATE        folder that is kept between runs (the last cache reported, the last wiki reading)
    GAME_WATCH_WORK         folder for downloads and the tool's output (default: game-watch-work)
    GAME_WATCH_TOOL         the comparison tool's launcher (default: the one `gradle installDist` builds)
    GAME_WATCH_OLD / GAME_WATCH_NEW   cache ids to compare by hand; the state is then left alone
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import time
import traceback
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common  # noqa: E402

ARCHIVE = "https://archive.openrs2.org"
WIKI_API = "https://oldschool.runescape.wiki/api.php"
MAP_SPAWNS = "https://raw.githubusercontent.com/Brettgod1355/Advanced-Map/main/src/main/resources/com/advancedmap/spawns.tsv"
# The wiki asks every tool for a descriptive User-Agent with a way to reach its owner.
USER_AGENT = "Helper-Bot game watch (https://github.com/Brettgod1355/Helper-Bot; Discord: brett_g)"
DISCORD_LIMIT = 2000
# Text is packed this much under the limit, so the first message of an alert has room for the owner's mention.
ROOM_FOR_PING = 30
# How many rows of one kind a message lists before the rest is left to the attached report, which has them all.
MAX_ROWS = 40
WIKI_PAGE_ROWS = 5000
# Seconds between two requests to the wiki: its own rule for tools is one a second or slower.
WIKI_PAUSE = 1.5
# Sorting new pages into monsters and items: this many pages a request, and no more pages than this a day.
WIKI_KIND_PAGES = 40
WIKI_KIND_MAX = 240
ERROR_FILE = "game-watch-error.txt"
DEFAULT_TOOL = "tools/game-watch/build/install/game-watch/bin/game-watch"


@dataclass
class Message:
    """One Discord message: its text and, for an area's picture or the full report, a file."""

    content: str
    file: Path | None = None
    # the first message of an alert: it starts with the owner's mention when GAME_WATCH_PING_USER_ID is set
    ping: bool = False


def state_dir() -> Path:
    path = Path(os.environ.get("GAME_WATCH_STATE", ".game-watch-state"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def work_dir() -> Path:
    path = Path(os.environ.get("GAME_WATCH_WORK", "game-watch-work"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=1, sort_keys=True), encoding="utf-8")


def get(url: str, **params):
    response = requests.get(url, params=params or None, headers={"User-Agent": USER_AGENT}, timeout=120)
    response.raise_for_status()
    return response


# ---------------------------------------------------------------------------------------------- the game's files


def live_caches(caches: list[dict]) -> list[dict]:
    """The archive's complete Old School caches of the live game, oldest first."""
    out = [c for c in caches
           if c.get("game") == "oldschool" and c.get("environment") == "live" and c.get("timestamp")
           and c.get("indexes") and c.get("valid_indexes") == c.get("indexes")
           and c.get("valid_groups") == c.get("groups")]
    return sorted(out, key=lambda c: c["timestamp"])


def cache_label(cache: dict) -> str:
    return f"cache {cache['id']} ({cache['timestamp'][:10]})"


def find_cache(caches: list[dict], cache_id: int) -> dict:
    for cache in caches:
        if cache.get("id") == cache_id and cache.get("game") == "oldschool":
            return cache
    raise SystemExit(f"The archive has no Old School cache {cache_id}.")


def check() -> None:
    """Is the archive's newest cache newer than the last one reported? The first run only notes where it starts."""
    caches = live_caches(get(f"{ARCHIVE}/caches.json").json())
    if not caches:
        raise SystemExit("The archive lists no complete Old School cache.")
    newest = caches[-1]
    state_file = state_dir() / "cache.json"
    state = read_json(state_file)
    last = state.get("id")
    if last is None:
        write_json(state_file, {"id": newest["id"], "timestamp": newest["timestamp"]})
        print(f"First run: watching from {cache_label(newest)}.")
        deliver([Message(f"👀 Game watch is on. Watching for game updates after {cache_label(newest)}.", ping=True)])
        common.set_output("new", "false")
        return
    if newest["id"] == last or newest["timestamp"] <= state.get("timestamp", ""):
        print(f"Nothing new: {cache_label(newest)} is the last one reported.")
        common.set_output("new", "false")
        return
    print(f"New: {cache_label(newest)}; the last one reported is cache {last}.")
    common.set_output("new", "true")
    common.set_output("old_id", str(last))
    common.set_output("new_id", str(newest["id"]))


def download(cache_id: int) -> Path:
    """One cache from the archive, unpacked; kept in the work folder, so a second step does not fetch it again."""
    folder = work_dir() / f"cache-{cache_id}"
    if not (folder / "cache" / "main_file_cache.dat2").is_file():
        print(f"Downloading cache {cache_id} ...")
        body = get(f"{ARCHIVE}/caches/runescape/{cache_id}/disk.zip").content
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            archive.extractall(folder)
    return folder / "cache"


def run_tool(old: Path, new: Path, out: Path, old_label: str, new_label: str) -> dict:
    tool = os.environ.get("GAME_WATCH_TOOL", "").strip() or DEFAULT_TOOL
    command = [tool, str(old), str(new), str(out), old_label, new_label]
    print("Comparing:", " ".join(command))
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode != 0 or not (out / "report.json").is_file():
        tail = "\n".join((done.stderr or done.stdout or "").strip().splitlines()[-15:])
        raise RuntimeError(f"The comparison tool failed (exit {done.returncode}):\n{tail}")
    return json.loads((out / "report.json").read_text(encoding="utf-8"))


def report() -> None:
    manual_old = os.environ.get("GAME_WATCH_OLD", "").strip()
    manual_new = os.environ.get("GAME_WATCH_NEW", "").strip()
    caches = get(f"{ARCHIVE}/caches.json").json()
    state_file = state_dir() / "cache.json"
    if manual_old and manual_new:
        old, new = find_cache(caches, int(manual_old)), find_cache(caches, int(manual_new))
    else:
        last = read_json(state_file).get("id")
        if last is None:
            raise SystemExit("No cache has been reported yet: run the check step first, or name two caches.")
        old, new = find_cache(caches, int(last)), live_caches(caches)[-1]
    out = work_dir() / f"report-{old['id']}-{new['id']}"
    out.mkdir(parents=True, exist_ok=True)
    result = run_tool(download(old["id"]), download(new["id"]), out, cache_label(old), cache_label(new))
    deliver(update_messages(result, old, new, out))
    if not (manual_old and manual_new):
        # also in a dry run: the same update is not compared again an hour later
        write_json(state_file, {"id": new["id"], "timestamp": new["timestamp"]})


# ------------------------------------------------------------------------------------------------- the messages


def clean(name: str) -> str:
    """A game name without its color tags, safe to put in a Discord message."""
    name = re.sub(r"<[^>]*>", "", name or "").strip()
    return re.sub(r"([*_`~|\\])", r"\\\1", name)


def id_range(ids: list[int]) -> str:
    """Ids as short as they go: 5, 7-9, 12."""
    parts: list[str] = []
    ids = sorted(ids)
    start = prev = ids[0]
    for current in ids[1:] + [None]:
        if current is not None and current == prev + 1:
            prev = current
            continue
        parts.append(str(start) if start == prev else f"{start}-{prev}")
        if current is not None:
            start = prev = current
    return ", ".join(parts)


def listed(rows: list[str], total_note: str = "the attached report has them all") -> list[str]:
    """At most MAX_ROWS rows, and a line that says how many were left out and where they are."""
    if len(rows) <= MAX_ROWS:
        return rows
    return rows[:MAX_ROWS] + [f"- ... and {len(rows) - MAX_ROWS:,} more: {total_note}"]


def sections(result: dict) -> list[tuple[str, list[str]]]:
    """Everything but the changed areas: a heading and its rows for each kind of thing that came, went or changed."""
    out: list[tuple[str, list[str]]] = []
    monsters = [n for n in result.get("npcs_added", []) if n.get("level", 0) > 0]
    others = [n for n in result.get("npcs_added", []) if n.get("level", 0) <= 0]
    if monsters:
        out.append((f"## 👹 New monsters ({len(monsters)})", listed(
            [f"- **{clean(n['name'])}** (level {n['level']}), id {id_range(n['ids'])}" for n in monsters])))
    if result.get("npcs_changed"):
        out.append((f"## 🔁 Monsters and NPCs renamed or releveled ({len(result['npcs_changed'])})", listed(
            [f"- {clean(n['was'])} is now **{clean(n['name'])}** (level {n['level']}), id {n['id']}"
             for n in result["npcs_changed"]])))
    if others:
        out.append((f"## 🧍 New NPCs ({len(others)})", listed(
            [f"- {clean(n['name'])}, id {id_range(n['ids'])}" for n in others])))
    for key, title in (("items", "🎒 New items"), ("objects", "🧱 New objects")):
        added = result.get(f"{key}_added", [])
        if added:
            out.append((f"## {title} ({len(added)})", listed(
                [f"- {clean(n['name'])}, id {id_range(n['ids'])}" for n in added])))
        renamed = result.get(f"{key}_renamed", [])
        if renamed:
            out.append((f"## ✏️ {key.capitalize()} renamed ({len(renamed)})", listed(
                [f"- {clean(n['was']) or '(no name)'} is now **{clean(n['name'])}**, id {n['id']}" for n in renamed])))
    for key, title in (("icons_added", "📍 New map icons"), ("icons_removed", "❌ Map icons removed"),
                       ("labels_added", "🏷️ New place names"), ("labels_removed", "❌ Place names removed")):
        rows = result.get(key, [])
        if rows:
            out.append((f"## {title} ({len(rows)})", listed(
                [f"- **{clean(r['name'])}** at {r['x']}, {r['y']}" + (f", floor {r['plane']}" if r.get("plane") else "")
                 for r in rows])))
    if result.get("errors"):
        out.append(("## ⚠️ Parts that could not be read", [f"- {clean(e)[:300]}" for e in result["errors"]]))
    return out


def area_text(picture: dict, regions: dict[int, dict], total: int) -> str:
    """What changed in one pictured area: its tiles, the counts, and the named objects that came or went."""
    rows = [regions[r] for r in picture["regions"] if r in regions]
    added = sum(r.get("objects_added", 0) for r in rows)
    removed = sum(r.get("objects_removed", 0) for r in rows)
    ground = sum(r.get("tiles_changed", 0) for r in rows)
    fresh = sum(1 for r in rows if r.get("change") == "new")
    gone = sum(1 for r in rows if r.get("change") == "removed")
    floors = sorted({p for r in rows for p in r.get("planes", [])})
    lines = [f"### 🗺️ Area {picture['number']} of {total}: tiles "
             f"{picture['x0']}-{picture['x1']}, {picture['y0']}-{picture['y1']}"]
    what = []
    if fresh:
        what.append(f"{fresh} new region{'s' if fresh != 1 else ''}")
    if gone:
        what.append(f"{gone} region{'s' if gone != 1 else ''} removed")
    if added or removed:
        what.append(f"{added:,} object{'s' if added != 1 else ''} added, {removed:,} removed")
    if ground:
        what.append(f"{ground:,} tiles of ground changed")
    if floors:
        what.append("floor" + ("s " if len(floors) > 1 else " ") + ", ".join(str(f) for f in floors))
    lines.append("- " + "; ".join(what) if what else "- Its data changed, with nothing placed or removed")
    for key, label in (("added_names", "Added"), ("removed_names", "Removed")):
        names: dict[str, int] = {}
        for r in rows:
            for name, count in (r.get(key) or {}).items():
                names[clean(name)] = names.get(clean(name), 0) + count
        if names:
            top = sorted(names.items(), key=lambda kv: (-kv[1], kv[0]))
            shown = ", ".join(f"{name} x{count}" if count > 1 else name for name, count in top[:12])
            more = f", and {len(top) - 12} more kind{'s' if len(top) - 12 != 1 else ''}" if len(top) > 12 else ""
            lines.append(f"- {label}: {shown}{more}")
    if not picture.get("file"):
        lines.append("- No picture: it looks the same on every floor of the map")
    elif picture.get("plane"):
        lines.append(f"- The picture is of floor {picture['plane']}: the ground floor looks the same")
    return "\n".join(lines)


def pack(blocks: list[str]) -> list[str]:
    """Blocks of text joined into as few messages as fit Discord's limit; a block too long is cut at its lines."""
    limit = DISCORD_LIMIT - ROOM_FOR_PING
    out: list[str] = []
    current = ""
    for block in blocks:
        while len(block) > limit:
            cut = block.rfind("\n", 0, limit)
            cut = cut if cut > 0 else limit
            if current:
                out.append(current)
                current = ""
            out.append(block[:cut])
            block = block[cut:].lstrip("\n")
        candidate = f"{current}\n{block}" if current else block
        if len(candidate) <= limit:
            current = candidate
        else:
            out.append(current)
            current = block
    if current:
        out.append(current)
    return out


def update_messages(result: dict, old: dict, new: dict, out: Path) -> list[Message]:
    regions = {r["id"]: r for r in result.get("regions", [])}
    pictures = result.get("pictures", [])
    head = [f"# 🗺️ Game update: cache {old['id']} to {new['id']}",
            f"The game's files of {new['timestamp'][:10]} against those of {old['timestamp'][:10]}."]
    parts = sections(result)
    if regions:
        head.append(f"**{len(regions)} map region{'s' if len(regions) != 1 else ''} changed**, in {len(pictures)} "
                    f"area{'s' if len(pictures) != 1 else ''}: each has a before and after picture below.")
    elif not parts:
        head.append("Nothing a map shows changed: no monsters, items, objects, icons, place names or regions.")
    else:
        head.append("No map region changed.")
    texts = pack(["\n".join(head)] + ["\n".join([title] + rows) for title, rows in parts])
    messages = [Message(text) for text in texts]
    messages[0].ping = True
    messages[-1].file = out / "report.json"
    for picture in pictures:
        file = out / picture["file"] if picture.get("file") else None
        messages.append(Message(area_text(picture, regions, len(pictures))[:DISCORD_LIMIT], file))
    return messages


# ----------------------------------------------------------------------------------------------------- Discord


def ping_user() -> str:
    """The Discord user id to ping, or "" for none: digits only, so nothing else can be slipped into a mention."""
    user = os.environ.get("GAME_WATCH_PING_USER_ID", "").strip()
    return user if user.isdigit() else ""


def post(webhook_url: str, message: Message) -> None:
    # Nothing in the text can ping: only the one user named in GAME_WATCH_PING_USER_ID, and only on a first message.
    payload: dict = {"content": message.content, "allowed_mentions": {"parse": []}}
    user = ping_user()
    if message.ping and user:
        payload = {"content": f"<@{user}>\n{message.content}"[:DISCORD_LIMIT],
                   "allowed_mentions": {"parse": [], "users": [user]}}
    for attempt in range(4):
        if message.file is not None:
            with open(message.file, "rb") as fh:
                response = requests.post(webhook_url, params={"wait": "true"},
                                         data={"payload_json": json.dumps(payload)},
                                         files={"files[0]": (message.file.name, fh)}, timeout=120)
        else:
            response = requests.post(webhook_url, params={"wait": "true"}, json=payload, timeout=60)
        if response.status_code == 429 and attempt < 3:
            time.sleep(float(response.json().get("retry_after", 2)) + 0.5)
            continue
        if response.status_code >= 300:
            raise RuntimeError(f"Discord webhook returned {response.status_code}: {response.text[:300]}")
        return


def deliver(messages: list[Message]) -> None:
    """Posts the messages, or in a dry run (or with no webhook) prints them and adds them to the run's summary."""
    dry_run = common.env_flag("DRY_RUN", default=True)
    webhook = os.environ.get("GAME_WATCH_WEBHOOK_URL", "").strip()
    if dry_run or not webhook:
        why = "dry run" if dry_run else "GAME_WATCH_WEBHOOK_URL is not set"
        print(f"Not posted ({why}); {len(messages)} message(s):")
        summary = [f"### Game watch, not posted ({why})"]
        for message in messages:
            attached = f"\n[file: {message.file.name}]" if message.file else ""
            if message.ping and ping_user():
                attached += "\n[pings the owner]"
            print("-" * 60 + "\n" + message.content + attached)
            summary.append(message.content + attached)
        common.write_step_summary("\n\n".join(summary))
        return
    for index, message in enumerate(messages):
        if index:
            time.sleep(1.2)
        post(webhook, message)
    print(f"Posted {len(messages)} message(s).")


# ---------------------------------------------------------------------------------------------------- the wiki


def spawn_tiles(row: dict) -> list[str]:
    """The tiles of one row of the wiki's spawn table as "x,y,plane"; a coordinate is "3202,3253" or "x:3202,y:3253"."""
    plane = int(row.get("plane") or 0)
    out = []
    for text in row.get("coordinates") or []:
        try:
            if "x:" in text:
                parts = dict(p.split(":", 1) for p in text.split(",") if ":" in p)
                x, y = int(float(parts["x"])), int(float(parts["y"]))
            else:
                x, y = (int(float(v)) for v in text.split(",")[:2])
        except (ValueError, KeyError):
            continue
        out.append(f"{x},{y},{plane}")
    return out


def read_wiki_spawns() -> dict[str, list[str]]:
    """Every page of the wiki's spawn table with its tiles: a few requests of 5,000 rows, paced."""
    pages: dict[str, set[str]] = {}
    offset = 0
    while True:
        query = ("bucket('locline').select('page_name','coordinates','plane','mapid')"
                 f".limit({WIKI_PAGE_ROWS}).offset({offset}).run()")
        rows = get(WIKI_API, action="bucket", query=query, format="json").json().get("bucket")
        if rows is None:
            raise RuntimeError("The wiki's answer has no rows: its spawn table may have changed.")
        for row in rows:
            page = row.get("page_name") or ""
            if page and not page.startswith(("User:", "RuneScape:")) and "/" not in page:
                pages.setdefault(page, set()).update(spawn_tiles(row))
        if len(rows) < WIKI_PAGE_ROWS:
            break
        offset += WIKI_PAGE_ROWS
        time.sleep(WIKI_PAUSE)
    return {page: sorted(found) for page, found in pages.items() if found}


def map_spawn_names(text: str) -> set[str]:
    """The names in Advanced Map's own spawn list (spawns.tsv: kind, name, level, tiles)."""
    names = set()
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) > 1 and not line.startswith("#"):
            names.add(fields[1])
    return names


def spawn_changes(before: dict[str, list[str]], after: dict[str, list[str]]) -> tuple[list[str], dict[str, list[str]]]:
    """Pages the wiki's spawn table did not have before, and for the others the tiles that are new."""
    new_pages = sorted(page for page in after if page not in before)
    more: dict[str, list[str]] = {}
    for page, found in after.items():
        if page in before:
            extra = sorted(set(found) - set(before[page]))
            if extra:
                more[page] = extra
    return new_pages, more


def spot(tile: str) -> str:
    x, y, plane = tile.split(",")
    return f"{x}, {y}" + (f", floor {plane}" if plane != "0" else "")


def page_filter(pages: list[str]) -> str:
    """The `where` of a wiki table query that keeps these pages only."""
    quoted = ['{"page_name","' + page.replace("\\", "\\\\").replace('"', '\\"') + '"}' for page in pages]
    return f".where({quoted[0]})" if len(quoted) == 1 else f".where(bucket.Or({','.join(quoted)}))"


def page_kinds(pages: list[str]) -> dict[str, str]:
    """
    What each page is, by the wiki's own tables: "monster" followed by its combat levels, or "item"; a page in
    neither (an NPC, a piece of scenery) is left out. Two paced requests for every WIKI_KIND_PAGES pages, and at
    most WIKI_KIND_MAX pages: the rest stay unsorted, which the message then says.
    """
    kinds: dict[str, str] = {}
    pages = pages[:WIKI_KIND_MAX]
    for start in range(0, len(pages), WIKI_KIND_PAGES):
        where = page_filter(pages[start:start + WIKI_KIND_PAGES])
        time.sleep(WIKI_PAUSE)
        rows = get(WIKI_API, action="bucket", format="json", query=(
            f"bucket('infobox_monster').select('page_name','combat_level'){where}.limit({WIKI_PAGE_ROWS}).run()"
        )).json().get("bucket") or []
        levels: dict[str, set[int]] = {}
        for row in rows:
            found = levels.setdefault(row.get("page_name") or "", set())
            if str(row.get("combat_level") or "").isdigit():
                found.add(int(row["combat_level"]))
        for page, found in levels.items():
            kinds[page] = "monster" + ("".join(f" {level}" for level in sorted(found)))
        time.sleep(WIKI_PAUSE)
        rows = get(WIKI_API, action="bucket", format="json", query=(
            f"bucket('infobox_item').select('page_name'){where}.limit({WIKI_PAGE_ROWS}).run()"
        )).json().get("bucket") or []
        for row in rows:
            kinds.setdefault(row.get("page_name") or "", "item")
    return kinds


def wiki_messages(new_pages: list[str], more: dict[str, list[str]], after: dict[str, list[str]],
                  on_map: set[str] | None, kinds: dict[str, str] | None = None) -> list[Message]:
    """Monsters first, then items on the ground, then the rest (NPCs and scenery, which the map's list leaves out)."""
    kinds = kinds or {}

    def row(page: str, found: list[str], added: bool) -> str:
        kind = kinds.get(page, "")
        levels = kind.split()[1:]
        level = f" (level {', '.join(levels)})" if levels else ""
        where = "; ".join(spot(t) for t in found[:3]) + (f"; and {len(found) - 3} more" if len(found) > 3 else "")
        count = f"{len(found)} more spot{'s' if len(found) != 1 else ''}" if added \
            else f"{len(found)} spot{'s' if len(found) != 1 else ''}"
        mark = ", not in the map's spawn list" if kind and on_map is not None and page not in on_map else ""
        return f"- {'➕' if added else '🆕'} **{clean(page)}**{level}{mark}: {count}: {where}"

    rows: dict[str, list[str]] = {"monster": [], "item": [], "": []}
    for page in sorted(set(new_pages) | set(more)):
        added = page not in new_pages
        rows[kinds.get(page, "").split()[0] if kinds.get(page) else ""].append(
            row(page, more[page] if added else after[page], added))
    blocks = ["# 🧭 OSRS Wiki: new spawns\nPlaces the wiki's spawn table has now and did not have at the last check. "
              "🆕 is new in the table, ➕ has more spots than before."]
    rest = "open its wiki page for the rest"
    if rows["monster"]:
        blocks.append("\n".join([f"## 👹 Monsters ({len(rows['monster'])})"] + listed(rows["monster"], rest)))
    if rows["item"]:
        blocks.append("\n".join([f"## 🎒 Items on the ground ({len(rows['item'])})"] + listed(rows["item"], rest)))
    if rows[""]:
        unsorted = len(set(new_pages) | set(more)) > WIKI_KIND_MAX
        title = "## 🪑 Other: NPCs and scenery" + (", and what was not sorted" if unsorted else "")
        blocks.append("\n".join([f"{title} ({len(rows[''])})"] + listed(rows[""], rest)))
    messages = [Message(text) for text in pack(blocks)]
    messages[0].ping = True
    return messages


def wiki() -> None:
    state_file = state_dir() / "wiki-spawns.json"
    before = read_json(state_file)
    after = read_wiki_spawns()
    if len(after) < 500:
        raise RuntimeError(f"The wiki's spawn table came back with only {len(after)} pages: not trusted, not kept.")
    if not before:
        write_json(state_file, after)
        print(f"First reading: {len(after):,} pages kept; nothing to compare with yet.")
        return
    new_pages, more = spawn_changes(before, after)
    print(f"{len(after):,} pages; {len(new_pages)} new, {len(more)} with more spots.")
    if new_pages or more:
        try:
            on_map = map_spawn_names(get(MAP_SPAWNS).text)
        except requests.RequestException as exc:
            print(f"Advanced Map's spawn list could not be read ({exc}); rows are not marked.")
            on_map = None
        deliver(wiki_messages(new_pages, more, after, on_map, page_kinds(sorted(set(new_pages) | set(more)))))
    # kept only once the alert is out (or printed, in a dry run): a failed post is tried again the next day
    write_json(state_file, after)


# ---------------------------------------------------------------------------------------------------- failures


def run_url() -> str:
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    return f"{server}/{repository}/actions/runs/{run_id}" if repository and run_id else ""


def failed() -> None:
    """Says in the channel that a step of this run failed: the step's own error when it left one, and the run's link."""
    error_file = work_dir() / ERROR_FILE
    detail = error_file.read_text(encoding="utf-8").strip() if error_file.is_file() else ""
    lines = [f"# ⚠️ Game watch failed ({datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC)",
             f"Step: {os.environ.get('GAME_WATCH_FAILED_STEP', '').strip() or 'not known'}"]
    if detail:
        lines.append("```\n" + detail[-1200:].replace("```", "'''") + "\n```")
    else:
        lines.append("The step left no error of its own: it may have failed before the watcher's script started.")
    if run_url():
        lines.append(f"Run: <{run_url()}>")
    lines.append("Nothing was marked as reported, so the next run tries again.")
    deliver([Message("\n".join(lines)[:DISCORD_LIMIT - ROOM_FOR_PING], ping=True)])


STEPS = {"check": check, "report": report, "wiki": wiki, "failed": failed}


def main() -> None:
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    if step not in STEPS:
        raise SystemExit(f"usage: game_watch.py {'|'.join(STEPS)}")
    print(f"Mode: {'dry run' if common.env_flag('DRY_RUN', default=True) else 'LIVE'}; step: {step}")
    try:
        STEPS[step]()
    except BaseException as exc:
        if step != "failed" and not (isinstance(exc, SystemExit) and exc.code in (0, None)):
            # left for the `failed` step, which posts it: one alert a run, whichever step broke
            (work_dir() / ERROR_FILE).write_text(
                f"{step}: {type(exc).__name__}: {exc}\n" + "".join(traceback.format_exception(exc)[-6:]),
                encoding="utf-8")
        raise


if __name__ == "__main__":
    main()
