"""Offline tests of the game watch: no archive, wiki or Discord calls. Run with `python -m pytest tests`."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "scripts"))

import game_watch  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def cache(cache_id: int, day: str, **over) -> dict:
    base = {"id": cache_id, "game": "oldschool", "environment": "live", "timestamp": f"{day}T11:45:05Z",
            "indexes": 25, "valid_indexes": 25, "groups": 100, "valid_groups": 100}
    base.update(over)
    return base


CACHES = [cache(2778, "2026-12-01"), cache(2772, "2026-11-18"), cache(2777, "2026-11-25"),
          cache(2779, "2026-12-02", valid_indexes=24), cache(900, "2026-12-03", game="runescape"),
          cache(2780, "2026-12-03", environment="beta")]

RESULT = {
    "npcs_added": [{"name": "Skeleton captain", "level": 128, "ids": [16932, 16934, 16936, 16937]},
                   {"name": "Olaf Hradson", "level": 0, "ids": [16777, 16785]}],
    "npcs_changed": [{"id": 5, "was": "Man (level 2)", "name": "Guard", "level": 21}],
    "items_added": [{"name": "Captain's log", "ids": [35060, 35061]}],
    "items_renamed": [],
    "objects_added": [{"name": "<col=ffff00>Fremennik warrior</col>", "ids": [63886, 63887]}],
    "objects_renamed": [],
    "icons_added": [{"name": "Docking point", "x": 2755, "y": 3969, "plane": 0}],
    "icons_removed": [{"name": "Trawling shoal", "x": 2815, "y": 4014, "plane": 0}],
    "labels_added": [{"name": "The Graveyard", "x": 2780, "y": 4015}],
    "labels_removed": [],
    "regions": [
        {"id": 11070, "x": 2752, "y": 3968, "change": "changed", "objects_added": 1134, "objects_removed": 188,
         "added_names": {"Barrel": 2, "Cave entrance": 1}, "removed_names": {"Large shipwreck": 3},
         "tiles_changed": 15049, "planes": [0, 1, 2, 3]},
        {"id": 10659, "x": 2624, "y": 10432, "change": "new", "objects_added": 1, "objects_removed": 0,
         "added_names": {}, "removed_names": {}, "tiles_changed": 0, "planes": [1]},
    ],
    "pictures": [
        {"number": 1, "regions": [11070], "x0": 2752, "y0": 3968, "x1": 2815, "y1": 4031, "plane": 0,
         "pixels_changed": 4000, "file": "area-01.png"},
        {"number": 2, "regions": [10659], "x0": 2624, "y0": 10432, "x1": 2687, "y1": 10495, "plane": -1,
         "pixels_changed": 0, "file": None},
    ],
    "errors": [],
}


@pytest.fixture
def folders(monkeypatch, tmp_path):
    monkeypatch.setenv("GAME_WATCH_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("GAME_WATCH_WORK", str(tmp_path / "work"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "outputs.txt"))
    monkeypatch.delenv("GAME_WATCH_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("GAME_WATCH_PING_USER_ID", raising=False)
    monkeypatch.delenv("DRY_RUN", raising=False)
    return tmp_path


def outputs(tmp_path) -> dict:
    file = tmp_path / "outputs.txt"
    return dict(line.split("=", 1) for line in file.read_text(encoding="utf-8").splitlines()) if file.is_file() else {}


def test_only_complete_live_old_school_caches_count_and_the_newest_is_last():
    assert [c["id"] for c in game_watch.live_caches(CACHES)] == [2772, 2777, 2778]
    assert game_watch.cache_label(CACHES[0]) == "cache 2778 (2026-12-01)"
    assert game_watch.find_cache(CACHES, 2777)["timestamp"].startswith("2026-11-25")
    with pytest.raises(SystemExit, match="no Old School cache 900"):
        game_watch.find_cache(CACHES, 900)


def test_the_first_check_only_notes_where_it_starts(folders, monkeypatch, capsys):
    monkeypatch.setattr(game_watch, "get", lambda url, **kw: SimpleNamespace(json=lambda: CACHES))
    game_watch.check()
    assert json.loads((folders / "state" / "cache.json").read_text())["id"] == 2778
    assert outputs(folders) == {"new": "false"}
    assert "Watching for game updates after cache 2778" in capsys.readouterr().out


def test_a_newer_cache_is_handed_to_the_report_step_and_the_same_one_is_not(folders, monkeypatch):
    monkeypatch.setattr(game_watch, "get", lambda url, **kw: SimpleNamespace(json=lambda: CACHES))
    state = folders / "state"
    state.mkdir()
    (state / "cache.json").write_text(json.dumps({"id": 2777, "timestamp": "2026-11-25T11:45:05Z"}))
    game_watch.check()
    assert outputs(folders) == {"new": "true", "old_id": "2777", "new_id": "2778"}
    # the state moves only once the report is out
    assert json.loads((state / "cache.json").read_text())["id"] == 2777

    (folders / "outputs.txt").unlink()
    (state / "cache.json").write_text(json.dumps({"id": 2778, "timestamp": "2026-12-01T11:45:05Z"}))
    game_watch.check()
    assert outputs(folders) == {"new": "false"}


def test_ids_are_told_as_ranges_and_game_names_lose_their_color_tags():
    assert game_watch.id_range([16937, 16932, 16934, 16936]) == "16932, 16934, 16936-16937"
    assert game_watch.id_range([7]) == "7"
    assert game_watch.clean("<col=ffff00>Fremennik warrior</col>") == "Fremennik warrior"
    assert game_watch.clean("a*b_c") == "a\\*b\\_c"


def test_monsters_are_told_apart_from_other_npcs_and_every_kind_has_its_section():
    parts = dict(game_watch.sections(RESULT))
    assert parts["## 👹 New monsters (1)"] == ["- **Skeleton captain** (level 128), id 16932, 16934, 16936-16937"]
    assert parts["## 🧍 New NPCs (1)"] == ["- Olaf Hradson, id 16777, 16785"]
    assert parts["## 🔁 Monsters and NPCs renamed or releveled (1)"] == [
        "- Man (level 2) is now **Guard** (level 21), id 5"]
    assert parts["## 🎒 New items (1)"] == ["- Captain's log, id 35060-35061"]
    assert parts["## 🧱 New objects (1)"] == ["- Fremennik warrior, id 63886-63887"]
    assert parts["## 📍 New map icons (1)"] == ["- **Docking point** at 2755, 3969"]
    assert parts["## ❌ Map icons removed (1)"] == ["- **Trawling shoal** at 2815, 4014"]
    assert parts["## 🏷️ New place names (1)"] == ["- **The Graveyard** at 2780, 4015"]
    assert not any("could not be read" in title for title in parts)
    broken = dict(game_watch.sections({"errors": ["after: could not read the map (boom)"]}))
    assert broken["## ⚠️ Parts that could not be read"] == ["- after: could not read the map (boom)"]


def test_a_long_list_says_how_many_rows_it_leaves_to_the_report():
    many = {"items_added": [{"name": f"Item {i}", "ids": [i]} for i in range(game_watch.MAX_ROWS + 7)]}
    title, rows = game_watch.sections(many)[0]
    assert title == f"## 🎒 New items ({game_watch.MAX_ROWS + 7})"
    assert len(rows) == game_watch.MAX_ROWS + 1
    assert rows[-1] == "- ... and 7 more: the attached report has them all"


def test_an_update_becomes_messages_under_discords_limit_with_the_report_and_each_areas_picture(tmp_path):
    messages = game_watch.update_messages(RESULT, CACHES[2], CACHES[0], tmp_path)
    assert all(len(m.content) <= game_watch.DISCORD_LIMIT for m in messages)
    assert messages[0].content.startswith("# 🗺️ Game update: cache 2777 to 2778\n")
    assert "**2 map regions changed**, in 2 areas" in messages[0].content
    texts = [m for m in messages if not m.content.startswith("### ")]
    assert texts[-1].file == tmp_path / "report.json" and all(m.file is None for m in texts[:-1])
    first, second = [m for m in messages if m.content.startswith("### ")]
    assert first.file == tmp_path / "area-01.png"
    assert first.content.splitlines() == [
        "### 🗺️ Area 1 of 2: tiles 2752-2815, 3968-4031",
        "- 1,134 objects added, 188 removed; 15,049 tiles of ground changed; floors 0, 1, 2, 3",
        "- Added: Barrel x2, Cave entrance",
        "- Removed: Large shipwreck x3",
    ]
    assert second.file is None
    assert second.content.splitlines() == [
        "### 🗺️ Area 2 of 2: tiles 2624-2687, 10432-10495",
        "- 1 new region; 1 object added, 0 removed; floor 1",
        "- No picture: it looks the same on every floor of the map",
    ]


def test_an_update_that_changed_nothing_a_map_shows_says_so(tmp_path):
    messages = game_watch.update_messages({"regions": [], "pictures": []}, CACHES[2], CACHES[0], tmp_path)
    assert len(messages) == 1 and "Nothing a map shows changed" in messages[0].content
    assert messages[0].file == tmp_path / "report.json"


def test_text_is_packed_into_as_few_messages_as_fit_and_cut_only_at_line_ends():
    block = "\n".join(f"- row {i:04d} " + "x" * 30 for i in range(120))
    packed = game_watch.pack(["# head", block, "## tail\n- last"])
    assert all(len(text) <= game_watch.DISCORD_LIMIT for text in packed)
    assert "\n".join(packed).count("- row ") == 120
    assert all(not text.startswith("\n") and "xx\n- row" in text or "row" not in text for text in packed)
    assert game_watch.pack(["a", "b"]) == ["a\nb"]


def test_a_dry_run_posts_nothing_and_a_live_run_posts_each_message_with_no_mentions(folders, monkeypatch, capsys):
    calls = []

    def fake_post(url, **kw):
        calls.append((url, kw))
        return SimpleNamespace(status_code=200, text="", json=lambda: {})

    monkeypatch.setattr(game_watch.requests, "post", fake_post)
    monkeypatch.setattr(game_watch.time, "sleep", lambda seconds: None)
    picture = folders / "area-01.png"
    picture.write_bytes(b"png")
    messages = [game_watch.Message("first"), game_watch.Message("second @everyone", picture)]

    monkeypatch.setenv("GAME_WATCH_WEBHOOK_URL", "https://discord.test/hook")
    game_watch.deliver(messages)
    assert calls == [] and "Not posted (dry run); 2 message(s)" in capsys.readouterr().out

    monkeypatch.setenv("DRY_RUN", "false")
    monkeypatch.delenv("GAME_WATCH_WEBHOOK_URL")
    game_watch.deliver(messages)
    assert calls == [] and "GAME_WATCH_WEBHOOK_URL is not set" in capsys.readouterr().out

    monkeypatch.setenv("GAME_WATCH_WEBHOOK_URL", "https://discord.test/hook")
    game_watch.deliver(messages)
    assert [url for url, kw in calls] == ["https://discord.test/hook"] * 2
    assert calls[0][1]["json"] == {"content": "first", "allowed_mentions": {"parse": []}}
    with_file = calls[1][1]
    assert json.loads(with_file["data"]["payload_json"]) == {"content": "second @everyone",
                                                             "allowed_mentions": {"parse": []}}
    assert with_file["files"]["files[0]"][0] == "area-01.png"


def test_only_the_first_message_of_an_alert_pings_and_only_the_one_user_named(folders, monkeypatch, tmp_path):
    update = game_watch.update_messages(RESULT, CACHES[2], CACHES[0], tmp_path)
    assert [m.ping for m in update] == [True] + [False] * (len(update) - 1)
    wiki = game_watch.wiki_messages(["Bench"], {}, {"Bench": ["9,9,0"]}, None)
    assert [m.ping for m in wiki] == [True] + [False] * (len(wiki) - 1)
    assert all(len(m.content) <= game_watch.DISCORD_LIMIT - game_watch.ROOM_FOR_PING for m in update + wiki)

    sent = []
    monkeypatch.setattr(game_watch.requests, "post", lambda url, **kw: sent.append(kw) or SimpleNamespace(
        status_code=204, text="", json=lambda: {}))
    first = game_watch.Message("# Game update @everyone", ping=True)
    # no id set: nobody is pinged
    game_watch.post("https://discord.test/hook", first)
    assert sent[-1]["json"] == {"content": "# Game update @everyone", "allowed_mentions": {"parse": []}}
    # an id that is not a number is no id
    monkeypatch.setenv("GAME_WATCH_PING_USER_ID", "everyone")
    game_watch.post("https://discord.test/hook", first)
    assert sent[-1]["json"]["allowed_mentions"] == {"parse": []} and "<@" not in sent[-1]["json"]["content"]
    monkeypatch.setenv("GAME_WATCH_PING_USER_ID", "261722719740100608")
    game_watch.post("https://discord.test/hook", first)
    assert sent[-1]["json"] == {"content": "<@261722719740100608>\n# Game update @everyone",
                                "allowed_mentions": {"parse": [], "users": ["261722719740100608"]}}
    game_watch.post("https://discord.test/hook", game_watch.Message("### Area 1"))
    assert sent[-1]["json"] == {"content": "### Area 1", "allowed_mentions": {"parse": []}}
    long = game_watch.Message("x" * (game_watch.DISCORD_LIMIT - game_watch.ROOM_FOR_PING), ping=True)
    game_watch.post("https://discord.test/hook", long)
    assert len(sent[-1]["json"]["content"]) <= game_watch.DISCORD_LIMIT


def test_a_failure_alert_pings_too(folders, monkeypatch, capsys):
    monkeypatch.setenv("GAME_WATCH_PING_USER_ID", "261722719740100608")
    game_watch.failed()
    assert "[pings the owner]" in capsys.readouterr().out


def test_a_rate_limited_post_waits_and_tries_again_and_a_refused_one_is_an_error(monkeypatch):
    answers = [SimpleNamespace(status_code=429, text="slow down", json=lambda: {"retry_after": 0.1}),
               SimpleNamespace(status_code=204, text="", json=lambda: {})]
    waits = []
    monkeypatch.setattr(game_watch.requests, "post", lambda url, **kw: answers.pop(0))
    monkeypatch.setattr(game_watch.time, "sleep", waits.append)
    game_watch.post("https://discord.test/hook", game_watch.Message("hello"))
    assert answers == [] and waits == [0.6]

    monkeypatch.setattr(game_watch.requests, "post",
                        lambda url, **kw: SimpleNamespace(status_code=404, text="Unknown Webhook", json=lambda: {}))
    with pytest.raises(RuntimeError, match="404: Unknown Webhook"):
        game_watch.post("https://discord.test/hook", game_watch.Message("hello"))


def test_the_wikis_spawn_rows_become_tiles_and_what_is_new_is_told_apart():
    assert game_watch.spawn_tiles({"coordinates": ["3202,3253", "x:3210,y:3260,icon:greyPin", "bad"], "plane": 1}) == [
        "3202,3253,1", "3210,3260,1"]
    assert game_watch.spawn_tiles({"coordinates": None}) == []
    before = {"Goblin": ["3250,3240,0"], "Cow": ["3260,3270,0"]}
    after = {"Goblin": ["3250,3240,0", "3251,3241,0"], "Cow": ["3260,3270,0"], "Skeleton captain": ["2790,4010,0"]}
    assert game_watch.spawn_changes(before, after) == (["Skeleton captain"], {"Goblin": ["3251,3241,0"]})
    assert game_watch.spawn_changes(after, after) == ([], {})


def test_a_wiki_alert_marks_what_the_maps_own_spawn_list_does_not_have():
    after = {"Goblin": ["3250,3240,0", "3251,3241,1"], "Skeleton captain": ["2790,4010,0", "1,2,0", "3,4,0", "5,6,0"]}
    names = game_watch.map_spawn_names("# comment\nM\tGoblin\t2\t3250,3240,0\nI\tLeather\t\t1529,3646,0\n")
    assert names == {"Goblin", "Leather"}
    after["Bench"] = ["9,9,0"]
    after["Iron shortsword"] = ["8,8,0"]
    kinds = {"Skeleton captain": "monster 113 128", "Goblin": "monster 2 5", "Iron shortsword": "item"}
    text = "\n".join(m.content for m in game_watch.wiki_messages(
        ["Skeleton captain", "Bench", "Iron shortsword"], {"Goblin": ["3251,3241,1"]}, after, names, kinds))
    assert ("## 👹 Monsters (2)\n"
            "- ➕ **Goblin** (level 2, 5): 1 more spot: 3251, 3241, floor 1\n"
            "- 🆕 **Skeleton captain** (level 113, 128), not in the map's spawn list: 4 spots: 2790, 4010; 1, 2; "
            "3, 4; and 1 more") in text
    assert "## 🎒 Items on the ground (1)\n- 🆕 **Iron shortsword**, not in the map's spawn list: 1 spot: 8, 8" in text
    # scenery and ordinary NPCs are never in the map's list: they are told last and not marked
    assert "## 🪑 Other: NPCs and scenery (1)\n- 🆕 **Bench**: 1 spot: 9, 9" in text
    assert text.index("Monsters") < text.index("Items on the ground") < text.index("Other: NPCs")
    unmarked = game_watch.wiki_messages(["Skeleton captain"], {}, after, None, kinds)[0].content
    assert "not in the map's spawn list" not in unmarked


def test_new_wiki_pages_are_sorted_by_two_paced_requests_a_batch(monkeypatch):
    assert game_watch.page_filter(["Goblin"]) == '.where({"page_name","Goblin"})'
    assert game_watch.page_filter(["Goblin", 'Say "hi"']) == (
        '.where(bucket.Or({"page_name","Goblin"},{"page_name","Say \\"hi\\""}))')
    queries, waits = [], []

    def fake_get(url, **params):
        queries.append(params["query"])
        rows = ([{"page_name": "Skeleton captain", "combat_level": 128}, {"page_name": "Skeleton captain", "combat_level": 113},
                 {"page_name": "Bird", "combat_level": ""}] if "infobox_monster" in params["query"]
                else [{"page_name": "Iron shortsword"}, {"page_name": "Skeleton captain"}])
        return SimpleNamespace(json=lambda: {"bucket": rows})

    monkeypatch.setattr(game_watch, "get", fake_get)
    monkeypatch.setattr(game_watch.time, "sleep", waits.append)
    pages = [f"Page {i}" for i in range(game_watch.WIKI_KIND_PAGES + 1)]
    kinds = game_watch.page_kinds(pages)
    assert kinds == {"Skeleton captain": "monster 113 128", "Bird": "monster", "Iron shortsword": "item"}
    # two batches of pages, a monster and an item query each, a pause before every one
    assert len(queries) == 4 and waits == [game_watch.WIKI_PAUSE] * 4
    assert queries[0].startswith("bucket('infobox_monster').select('page_name','combat_level').where(bucket.Or(")
    assert queries[3] == ("bucket('infobox_item').select('page_name').where({\"page_name\",\"Page 40\"})"
                          f".limit({game_watch.WIKI_PAGE_ROWS}).run()")
    queries.clear()
    game_watch.page_kinds([f"Page {i}" for i in range(game_watch.WIKI_KIND_MAX + 100)])
    assert len(queries) == 2 * game_watch.WIKI_KIND_MAX // game_watch.WIKI_KIND_PAGES


def test_the_wiki_step_keeps_its_first_reading_reports_the_next_and_refuses_a_short_table(folders, monkeypatch, capsys):
    first = {f"Page {i}": [f"{i},{i},0"] for i in range(600)}
    monkeypatch.setattr(game_watch, "read_wiki_spawns", lambda: first)
    game_watch.wiki()
    assert "First reading: 600 pages kept" in capsys.readouterr().out

    second = dict(first, **{"Skeleton captain": ["2790,4010,0"]})
    monkeypatch.setattr(game_watch, "read_wiki_spawns", lambda: second)
    monkeypatch.setattr(game_watch, "get", lambda url, **kw: SimpleNamespace(text="M\tGoblin\t2\t1,1,0\n"))
    monkeypatch.setattr(game_watch, "page_kinds", lambda pages: {"Skeleton captain": "monster 128"})
    game_watch.wiki()
    out = capsys.readouterr().out
    assert "1 new, 0 with more spots" in out
    assert "**Skeleton captain** (level 128), not in the map's spawn list" in out
    assert "Skeleton captain" in json.loads((folders / "state" / "wiki-spawns.json").read_text())

    monkeypatch.setattr(game_watch, "read_wiki_spawns", lambda: {"Only": ["1,1,0"]})
    with pytest.raises(RuntimeError, match="only 1 pages"):
        game_watch.wiki()
    assert len(json.loads((folders / "state" / "wiki-spawns.json").read_text())) == 601


def test_a_failed_step_leaves_its_error_and_the_alert_names_it_with_the_runs_link(folders, monkeypatch, capsys):
    def boom():
        raise RuntimeError("The comparison tool failed (exit 1)")

    monkeypatch.setitem(game_watch.STEPS, "report", boom)
    monkeypatch.setattr(sys, "argv", ["game_watch.py", "report"])
    with pytest.raises(RuntimeError):
        game_watch.main()
    left = (folders / "work" / game_watch.ERROR_FILE).read_text(encoding="utf-8")
    assert left.startswith("report: RuntimeError: The comparison tool failed (exit 1)")

    monkeypatch.setenv("GITHUB_REPOSITORY", "Brettgod1355/Helper-Bot")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    monkeypatch.setenv("GAME_WATCH_FAILED_STEP", "comparing the caches and reporting")
    capsys.readouterr()
    game_watch.failed()
    out = capsys.readouterr().out
    assert "# ⚠️ Game watch failed" in out and "Step: comparing the caches and reporting" in out
    assert "report: RuntimeError: The comparison tool failed (exit 1)" in out
    assert "Run: <https://github.com/Brettgod1355/Helper-Bot/actions/runs/42>" in out


def test_a_failure_before_the_script_ran_still_makes_an_alert(folders, capsys):
    game_watch.failed()
    out = capsys.readouterr().out
    assert "Step: not known" in out and "left no error of its own" in out


def test_the_comparison_tools_failure_carries_its_last_lines(folders, monkeypatch):
    monkeypatch.setattr(game_watch.subprocess, "run", lambda *a, **kw: SimpleNamespace(
        returncode=1, stdout="", stderr="line one\nException in thread main: boom"))
    with pytest.raises(RuntimeError, match="exit 1\\):\nline one\nException in thread main: boom"):
        game_watch.run_tool(folders / "old", folders / "new", folders, "old", "new")


def test_the_workflow_stays_dry_until_it_is_switched_on_and_alerts_when_a_step_fails():
    text = (ROOT / ".github" / "workflows" / "game-watch.yml").read_text(encoding="utf-8")
    assert "default: true" in text.split("dry_run:")[1].split("what:")[0]
    assert "vars.GAME_WATCH_LIVE != 'true'" in text
    assert "GAME_WATCH_WEBHOOK_URL: ${{ secrets.GAME_WATCH_WEBHOOK_URL }}" in text
    assert "if: failure()" in text and "game_watch.py failed" in text
    assert "GAME_WATCH_PING_USER_ID: ${{ vars.GAME_WATCH_PING_USER_ID }}" in text
    assert "contents: read" in text and "write" not in text.split("jobs:")[0]
    # the wiki is read once a day, never by the hourly check
    assert text.count("game_watch.py wiki") == 1 and '"41 9 * * *"' in text
    assert (ROOT / "tools" / "game-watch" / "build.gradle").is_file()
