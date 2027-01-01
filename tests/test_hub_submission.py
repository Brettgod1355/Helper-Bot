"""Offline tests of the submission posts: no Claude, GitHub or Discord calls."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))

import common  # noqa: E402
import hub_release  # noqa: E402
import hub_submission as hs  # noqa: E402

SHA = "2a611d437425095a370ba84c2073db7564aa76fc"
HOOK = "https://chat.example.test/hook/secret-part"
UPDATE = f"@@ -1,2 +1,2 @@\n repository=https://github.com/Brettgod1355/gotr-autopilot.git\n-commit={'7' * 40}\n+commit={SHA}"
TAKEOVER = ("@@ -1,2 +1,2 @@\n-repository=https://github.com/A/gotr-autopilot.git\n"
            f"+repository=https://github.com/B/gotr-autopilot.git\n commit={SHA}")
PLUGINS = [hub_release.Plugin("gotr-autopilot", "Brettgod1355/gotr-autopilot", "GOTR Autopilot", {})]
ANSWER = {"bullets": ["**Pouches:** tells you to repair them"], "thanks": "Thanks to everyone who sent ideas!"}


def pull(number, patch=UPDATE, path="plugins/gotr-autopilot", status="modified", draft=False, body="What's new: pouches"):
    return SimpleNamespace(number=number, title="Update GOTR Autopilot to 1.2", body=body, draft=draft,
                           html_url=f"https://github.com/runelite/plugin-hub/pull/{number}",
                           get_files=lambda: [SimpleNamespace(filename=path, status=status, patch=patch)])


class World:
    """The Hub's open pull requests, and what was sent and asked."""

    def __init__(self, monkeypatch, tmp_path):
        self.pulls, self.sent, self.asked = [], [], []
        self.claude, self.discord_down = ANSWER, False
        self.state = tmp_path / "state" / "state.json"
        monkeypatch.setattr(common, "ask_claude", self._ask)
        monkeypatch.setattr(hs, "version_at", lambda gh, update: "1.2")
        monkeypatch.setattr(hs, "release_channel", lambda webhook: "42")
        monkeypatch.setattr(hub_release, "send_to_webhook", self._send)
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    def _ask(self, system, prompt, **kwargs):
        self.asked.append(prompt)
        if isinstance(self.claude, Exception):
            raise self.claude
        return f"```json\n{json.dumps(self.claude)}\n```"

    def _send(self, webhook, payload):
        if self.discord_down:
            raise RuntimeError("Discord could not be reached (ConnectionError)")
        self.sent.append(payload)

    def run(self, **kwargs):
        issue = SimpleNamespace(number=5, pull_request=None)  # an issue of theirs is not a submission
        hub = SimpleNamespace(
            get_issues=lambda state, creator: [issue] + [SimpleNamespace(number=p.number, pull_request=True)
                                                         for p in self.pulls],
            get_pull=lambda n: next(p for p in self.pulls if p.number == n))
        options = dict(dry_run=False, manual=False, webhook=HOOK, release_webhook=HOOK)
        return hs.run(None, hub, PLUGINS, "Brettgod1355", self.state, **{**options, **kwargs})


@pytest.fixture
def world(monkeypatch, tmp_path):
    return World(monkeypatch, tmp_path)


@pytest.fixture
def started(world):
    assert world.run() == 0  # the first run, with nothing open
    return world


def test_what_is_open_on_the_first_run_is_not_posted(world):
    world.pulls = [pull(23664)]
    assert world.run() == 0 and world.run() == 0
    assert world.sent == [] and world.asked == []


def test_a_new_update_is_posted_once_in_the_owners_layout_and_pings_nobody(started):
    started.pulls = [pull(23700)]
    assert started.run() == 0
    assert started.sent == [{"content": (
        "📬 **GOTR Autopilot 1.2 has been submitted for review!**\n\n"
        "It's waiting on the RuneLite team now, and I'll post again once it's live on the Plugin Hub in <#42>\n\n"
        "What's coming:\n- **Pouches:** tells you to repair them\n\n"
        "Thanks to everyone who sent ideas!\n\n"
        "Follow the review here: <https://github.com/runelite/plugin-hub/pull/23700>"), "allowed_mentions": {"parse": []}}]
    started.run()
    assert len(started.sent) == 1 and len(started.asked) == 1


def test_a_draft_waits_until_it_is_ready_even_from_the_first_run(world):
    world.pulls = [pull(23700, draft=True)]
    world.run()
    world.run()
    assert world.sent == []
    world.pulls = [pull(23700)]
    world.run()
    assert len(world.sent) == 1


@pytest.mark.parametrize("other", [
    dict(patch=TAKEOVER),
    dict(patch=TAKEOVER.replace(f" commit={SHA}", f"-commit={'7' * 40}\n+commit={SHA}")),
    dict(status="added", patch=f"@@ -0,0 +1,2 @@\n+repository=https://github.com/B/x.git\n+commit={SHA}"),
    dict(path="plugins/someone-elses"),
    dict(path="README.md"),
    dict(patch=None),
])
def test_what_is_not_an_update_of_a_watched_plugin_is_skipped_for_good(started, other):
    started.pulls = [pull(23700, **other)]
    assert started.run() == 0
    assert started.sent == [] and started.asked == []
    assert json.loads(started.state.read_text())["handled"] == [23700]


def test_discord_down_sends_the_same_text_later_without_asking_claude_again(started):
    started.pulls, started.discord_down = [pull(23700)], True
    assert started.run() == 1 and started.run() == 1
    started.discord_down = False
    assert started.run() == 0 and started.run() == 0
    assert len(started.sent) == 1 and len(started.asked) == 1
    assert json.loads(started.state.read_text()) == {"handled": [23700], "written": {}}


@pytest.mark.parametrize("claude", [RuntimeError("overloaded"), {"bullets": "not a list"}, {}])
def test_a_bad_answer_from_claude_still_posts_the_heading_and_the_link(started, claude):
    started.pulls, started.claude = [pull(23700)], claude
    assert started.run() == 0
    text = started.sent[0]["content"]
    assert "GOTR Autopilot 1.2 has been submitted" in text and "pull/23700" in text and "What's coming" not in text


def test_an_empty_description_asks_claude_nothing(started):
    started.pulls = [pull(23700, body="<!-- the Hub's template -->\n"), pull(23701, body=None)]
    assert started.run() == 0
    assert started.asked == [] and len(started.sent) == 2


def test_dry_runs_post_and_remember_nothing(started):
    started.pulls = [pull(23700)]
    before = started.state.read_text()
    assert started.run(dry_run=True) == 0 and started.asked == []  # a scheduled one does not even ask Claude
    assert started.run(dry_run=True, manual=True, webhook="") == 0 and len(started.asked) == 1
    assert started.sent == [] and started.state.read_text() == before


def test_without_the_webhook_nothing_is_done_or_remembered(world):
    world.pulls = [pull(23700)]
    assert world.run(webhook="") == 0
    assert not world.state.exists()  # so the first run with it is still a first run


def test_a_broken_state_file_starts_over_without_posting(started):
    started.state.write_text("{oops")
    started.pulls = [pull(23700)]
    assert started.run() == 0 and started.sent == []


def test_one_failing_pull_request_does_not_stop_the_next(started):
    broken = pull(23700)
    broken.get_files = lambda: (_ for _ in ()).throw(RuntimeError("502"))
    started.pulls = [broken, pull(23701)]
    assert started.run() == 1
    assert len(started.sent) == 1 and "23701" in started.sent[0]["content"]


def test_the_post_always_fits_and_keeps_its_link():
    long = {"bullets": ["- **A:** " + "x" * 600] * 9, "thanks": "y" * 1900}
    text = hs.render(PLUGINS[0], None, long, "https://example.test/pull/1", "")
    assert len(text) <= 2000 and text.endswith("<https://example.test/pull/1>")
    assert text.startswith("📬 **An update to GOTR Autopilot has been submitted") and "<#" not in text
    short = hs.render(PLUGINS[0], "1.2", {"bullets": [f"- b{i}" for i in range(9)]}, "u", "")
    assert short.count("\n- b") == hs.MAX_BULLETS and "- - " not in short


def test_the_version_is_left_out_when_it_cannot_be_trusted(monkeypatch):
    update = hs.Update(PLUGINS[0], SHA)
    gh = SimpleNamespace(get_repo=lambda name: None)
    for text, expected in (("version=1.2", "1.2"), ("version=1.0-SNAPSHOT", None), (None, None)):
        monkeypatch.setattr(hub_release, "file_at", lambda repo, path, ref: text if path.endswith("properties") else None)
        assert hs.version_at(gh, update) == expected
    assert hs.version_at(SimpleNamespace(get_repo=lambda name: 1 / 0), update) is None


def test_a_failed_connection_never_names_the_webhook(monkeypatch):
    """Helper-Bot is public, and GitHub hides a secret only where it is printed whole."""
    def down(*args, **kwargs):
        raise requests.ConnectionError("Max retries exceeded with url: /hook/secret-part")
    monkeypatch.setattr(requests, "post", down)
    monkeypatch.setattr(requests, "get", down)
    with pytest.raises(RuntimeError) as caught:
        hub_release.send_to_webhook(HOOK, {"content": "x"})
    assert "secret-part" not in str(caught.value) and caught.value.__suppress_context__
    assert hs.release_channel(HOOK) == ""


def test_the_release_channel_is_linked_only_when_it_is_known(monkeypatch):
    def answer(code, body):
        monkeypatch.setattr(requests, "get", lambda *a, **k: SimpleNamespace(status_code=code, json=lambda: body))
        return hs.release_channel(HOOK)
    assert answer(200, {"channel_id": "1550161"}) == "1550161"
    assert answer(200, {"channel_id": "1> @everyone"}) == "" and answer(404, {}) == "" and hs.release_channel("") == ""


def test_it_asks_opus_5_6_the_way_that_model_takes_it():
    params = common.request_params("claude-opus-5-6", "s", "u", max_tokens=100, effort="medium", thinking_budget=None)
    assert params["output_config"] == {"effort": "medium"} and params["fallbacks"] == "default"
    assert "thinking" not in params  # always on there; turning it off or giving it a budget is refused
    text = (ROOT / ".github" / "workflows" / "hub-release-watcher.yml").read_text(encoding="utf-8")
    assert "claude-opus-5-6" in text.split("HUB_SUBMISSION_STATE")[1]


def test_the_workflow_runs_it_after_the_releases_with_the_same_modes():
    text = (ROOT / ".github" / "workflows" / "hub-release-watcher.yml").read_text(encoding="utf-8")
    assert text.index("scripts/hub_release.py") < text.index("scripts/hub_submission.py")
    for name in ("DRY_RUN", "MANUAL"):
        lines = [line.strip() for line in text.splitlines() if line.strip().startswith(f"{name}:")]
        assert len(lines) == 2 and lines[0] == lines[1]
