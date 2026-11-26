"""Human session management: visibility, explicit deletion, and terminal flow."""

import argparse
import curses
import json
import os
import re
from pathlib import Path
import shutil
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cli
import db
import indexer
import recent_context
import project_groups
import tool_log
import transcript
from evidence_find import find_candidates
import manage_artifacts
import manage_tui
from manage_tui import SessionManager, clipped, plain, wrapped


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(project_groups, "PROJECT_CONTEXT_CONFIG_PATH", str(tmp_path / "groups.json"))
    data = tmp_path / "data"
    artifacts = data / "transcripts"
    artifacts.mkdir(parents=True)
    monkeypatch.setattr(db, "DATA_DIR", str(data))
    for module in (db, cli):
        monkeypatch.setattr(module, "DB_PATH", str(data / "sessions.db"))
    for module in (cli, transcript, tool_log):
        monkeypatch.setattr(module, "TRANSCRIPT_DIR", str(artifacts))
    conn = db.get_connection()
    db.init_db(conn)
    yield conn, artifacts
    conn.close()


def seed(store, sid="one", **kwargs):
    conn, artifacts = store
    path = artifacts / f"{sid}.md"
    path.write_text("Generated conversation")
    fields = dict(project="project", started_at=datetime.now(timezone.utc).isoformat(),
                  headline="Implemented durable behavior", summary="Unique searchable experiment",
                  transcript_path=str(path))
    fields.update(kwargs)
    db.upsert_session(conn, session_id=sid, **fields)
    return path


def test_inventory_pages_include_hidden_and_unsummarized_not_nested(store):
    conn, _ = store
    for i in range(23):
        seed(store, f"s-{i:02}", started_at=f"2026-09-{i + 1:02}T10:00:00Z",
             summary=None, headline=None, user_messages=f"Prompt {i}")
    db.set_hidden_from_recents(conn, "s-22", True)
    seed(store, "nested", source="pi", source_path="/tmp/run-1/session.jsonl",
         started_at="2026-10-01T00:00:00Z")
    first = db.list_manage_sessions(conn)
    second = db.list_manage_sessions(conn, offset=20)
    assert [s["session_id"] for s in first] == [f"s-{i:02}" for i in range(22, 2, -1)]
    assert [s["session_id"] for s in second] == ["s-02", "s-01", "s-00"]
    assert [s["session_id"] for s in db.list_manage_sessions(conn, hidden_only=True)] == ["s-22"]


def test_hidden_excluded_from_all_context_sections_but_searchable(store, tmp_path, monkeypatch):
    conn, _ = store
    current = tmp_path / "current"
    group = tmp_path / "group"
    config = tmp_path / "groups.json"
    config.write_text(json.dumps({"version": 1, "groups": [{
        "name": "related", "projects": [str(current), str(group)], "files": ["context.md"],
    }]}))
    monkeypatch.setattr(recent_context, "PROJECT_CONTEXT_CONFIG_PATH", str(config))
    now = datetime.now(timezone.utc)
    for project in ("current", "group", "other"):
        for visibility in ("visible", "hidden"):
            sid = f"{project}-{visibility}"
            seed(store, sid, project=project, project_path=str(tmp_path / project),
                 started_at=(now - timedelta(minutes=1)).isoformat(), substance_band="substantial")
            if visibility == "hidden":
                db.set_hidden_from_recents(conn, sid, True)
    context = recent_context.build_recent_context(str(current))
    for project in ("current", "group", "other"):
        assert f"{project}-visible.md" in context
        assert f"{project}-hidden.md" not in context
    assert [s["session_id"] for s in db.get_recent_by_project(conn, "current")] == ["current-visible"]
    assert len(db.get_recent_cross_project(conn, (now - timedelta(days=1)).isoformat())) == 3
    assert len(find_candidates(conn, topic="Unique searchable experiment", limit=20)["results"]) == 6
    db.set_hidden_from_recents(conn, "group-hidden", False)
    assert "group-hidden.md" in recent_context.build_recent_context(str(current))


def test_existing_database_migrates_visible_and_index_refresh_preserves_hidden(store, tmp_path):
    conn, _ = store
    seed(store)
    conn.execute("ALTER TABLE sessions DROP COLUMN hidden_from_recents")
    assert len(db.get_headlined_by_project(conn, "project")) == 1
    db.init_db(conn)
    assert db.get_session(conn, "one")["hidden_from_recents"] == 0
    source = tmp_path / "sample.jsonl"
    shutil.copyfile(Path(__file__).parent / "fixtures" / "sample.jsonl", source)
    first = indexer.index_source_transcript("claude", str(source), indexer.NO_SUMMARY_INDEX_OPTIONS)
    db.set_hidden_from_recents(conn, first.session_id, True)
    second = indexer.index_source_transcript("claude", str(source), indexer.NO_SUMMARY_INDEX_OPTIONS)
    assert second.session_id == first.session_id
    assert db.get_session(conn, first.session_id)["hidden_from_recents"] == 1
    assert Path(second.transcript_path).exists()


def test_delete_any_session_cleans_facts_fts_artifacts_preserves_raw_and_can_reindex(store, tmp_path):
    conn, artifacts = store
    source = tmp_path / "sample.jsonl"
    shutil.copyfile(Path(__file__).parent / "fixtures" / "sample.jsonl", source)
    original_raw = source.read_bytes()
    indexed = indexer.index_source_transcript("claude", str(source), indexer.NO_SUMMARY_INDEX_OPTIONS)
    sid = indexed.session_id
    db.upsert_session(conn, session_id=sid, summary="Valuable experiment", files_touched="production.py")
    # Exercise every owned fact table, including high-value facts that block prune.
    for table in ("tool_calls", "question_answers"):
        conn.execute(f"INSERT INTO {table}(session_id) VALUES (?)", (sid,))
    conn.execute("INSERT INTO skill_invocations(session_id, skill_name) VALUES (?, 'review')", (sid,))
    conn.execute("INSERT INTO file_mutations(session_id, path) VALUES (?, 'production.py')", (sid,))
    child_dir = artifacts / sid
    child_dir.mkdir()
    child = child_dir / "agent-child.md"
    child.write_text("child conversation")
    conn.execute("INSERT INTO subagent_runs(parent_session_id, transcript_path) VALUES (?, ?)", (sid, str(child)))
    conn.commit()
    assert cli.build_footprint_audit(conn, session_ids=[sid])["sessions"][0]["prune"]["eligible"] is False
    result = cli._delete_managed_session(conn, sid)
    assert not result["skipped_artifacts"]
    assert db.get_session(conn, sid) is None
    for table in ("tool_calls", "skill_invocations", "question_answers", "file_mutations"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE session_id=?", (sid,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM subagent_runs WHERE parent_session_id=?", (sid,)).fetchone()[0] == 0
    assert not db.find_session_candidates(conn, query="Valuable")
    assert not Path(indexed.transcript_path).exists()
    assert not Path(indexed.tool_log_path).exists()
    assert not child_dir.exists()
    assert source.read_bytes() == original_raw
    indexer.index_source_transcript("claude", str(source), indexer.NO_SUMMARY_INDEX_OPTIONS)
    assert db.get_session(conn, sid) is not None
    assert Path(indexed.transcript_path).exists()


def test_delete_retains_shared_and_external_artifacts(store, tmp_path):
    conn, artifacts = store
    external = tmp_path / "raw.jsonl"
    external.write_text("source")
    shared = seed(store, "one", tool_log_path=str(external))
    seed(store, "two", transcript_path=str(shared))
    result = cli._delete_managed_session(conn, "one")
    assert set(result["skipped_artifacts"]) == {str(shared), str(external)}
    assert shared.exists() and external.read_text() == "source"
    assert db.get_session(conn, "two") is not None
    assert not cli._is_generated_artifact_path(str(artifacts))


@pytest.mark.parametrize("reference_owner", ["session", "subagent"])
def test_delete_preserves_artifacts_referenced_through_symlinks(store, reference_owner):
    conn, artifacts = store
    shared = seed(store, "one")
    alias = artifacts / "shared-alias.md"
    alias.symlink_to(shared)
    seed(store, "two")
    if reference_owner == "session":
        db.upsert_session(conn, session_id="two", transcript_path=str(alias))
    else:
        conn.execute("INSERT INTO subagent_runs(parent_session_id, transcript_path) VALUES (?, ?)",
                     ("two", str(alias)))
        conn.commit()
    result = cli._delete_managed_session(conn, "one")
    assert str(shared) in result["skipped_artifacts"]
    assert shared.exists() and alias.read_text() == "Generated conversation"
    assert db.get_session(conn, "two") is not None


def test_delete_file_failure_keeps_database_row_for_retry(store, monkeypatch):
    conn, _ = store
    path = seed(store)
    original_remove = os.remove

    def fail(target):
        if target == str(path):
            raise PermissionError("denied")
        original_remove(target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "remove", fail)
        with pytest.raises(OSError):
            cli._delete_managed_session(conn, "one")
    assert db.get_session(conn, "one") is not None
    assert path.exists()
    cli._delete_managed_session(conn, "one")
    assert db.get_session(conn, "one") is None


def test_keyboard_hide_unhide_cancel_and_confirm_delete(store):
    conn, _ = store
    path = seed(store)
    ui = SessionManager(conn, cli._delete_managed_session)
    ui.handle_key("h")
    assert db.get_session(conn, "one")["hidden_from_recents"] == 1
    ui.handle_key("\t")
    assert len(ui.sessions) == 1
    ui.handle_key("h")
    assert db.get_session(conn, "one")["hidden_from_recents"] == 0
    assert ui.sessions == []
    ui.handle_key("\t")
    ui.handle_key("d")
    for key in "h\nq":  # Only y confirms; other keys never act on the session.
        ui.handle_key(key)
    assert ui.delete_target is not None
    assert path.exists() and db.get_session(conn, "one")["hidden_from_recents"] == 0
    ui.handle_key("\x1b")
    assert ui.delete_target is None
    ui.handle_key("d")
    ui.handle_key("n")
    assert ui.delete_target is None and path.exists()
    ui.handle_key("d")
    ui.handle_key("y")
    assert db.get_session(conn, "one") is None
    assert not path.exists()
    assert ui.handle_key("q") is False


@pytest.mark.parametrize("session,command", [
    (dict(source="claude", native_session_id="625004fb-bb0d", cwd="/Users/me/dev/app-feature-x"),
     "cd ~/dev/app-feature-x && claude --resume 625004fb-bb0d"),
    (dict(source="pi", native_session_id="01a1ee80", cwd="/Users/meow/app"), "cd /Users/meow/app && pi --session 01a1ee80"),
    (dict(source="codex", native_session_id="01a1", cwd="/Users/me/a b;rm -rf x"), "cd ~/'a b;rm -rf x' && codex resume 01a1"),
    (dict(source="pi", native_session_id="01a1", cwd=None), "pi --session 01a1"),
    (dict(source="claude", native_session_id=None, cwd="/Users/me/app"), None),
    (dict(source=None, native_session_id="01a1", cwd="/Users/me/app"), None),
    (dict(source="claude", native_session_id="01a1", cwd="/Users/me/app", source_path=None), None),  # Log gone.
])
def test_resume_command_reopens_each_harness_from_its_recorded_directory(monkeypatch, tmp_path, session, command):
    monkeypatch.setenv("HOME", "/Users/me")
    log = tmp_path / "raw.jsonl"
    log.write_text("{}")
    assert manage_tui.resume_command({"source_path": str(log), **session}) == command


def test_reader_resumes_by_copy_or_ghostty_tab_and_the_preview_leaves_it_out(store, monkeypatch, tmp_path):
    conn, _ = store
    monkeypatch.setenv("HOME", "/Users/me")
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    monkeypatch.setattr(manage_artifacts.sys, "platform", "darwin")
    log = tmp_path / "raw.jsonl"
    log.write_text("{}")
    cwd = "/Users/me/Documents/Development/dashboard-web-feature-syn-975-staff-console-sidebar-shell"
    seed(store, source="claude", native_session_id="625004fb-bb0d-48fd-9b46-2666f75d09c8", cwd=cwd,
         source_path=str(log))
    seed(store, "legacy", source="pi", source_path=str(log), started_at="2020-01-01T00:00:00+00:00")
    seed(store, "gone", source="claude", source_path=str(tmp_path / "deleted.jsonl"),
         started_at="2019-01-01T00:00:00+00:00")
    copied, tabs = [], []
    monkeypatch.setattr(manage_tui, "copy_text", copied.append)
    monkeypatch.setattr(manage_tui, "run_in_ghostty_tab", tabs.append)
    ui = SessionManager(conn, cli._delete_managed_session)
    ui.styles = dict.fromkeys(manage_tui.STYLE_ROLES, 0)

    def preview():
        screen = type("Screen", (), {"rows": [], "getmaxyx": lambda self: (40, 60),
                                     "addstr": lambda self, y, x, text, style: self.rows.append(text)})()
        ui.draw_preview(screen, 0, 0, 40, 40)
        return "".join(screen.rows).replace(" ", "")

    command = manage_tui.resume_command(ui.session)
    assert command.startswith("cd ~/Documents/") and "--resume" not in preview()
    ui.handle_key("y")
    assert copied == [command] and ui.status == "Copied resume command."
    ui.handle_key("\n")
    keys = [key[:2] for key in reader_hints(ui)]
    assert ("y", "copy resume") in keys and "t" not in dict(keys)  # Outside Ghostty there is no tab to open.
    ui.handle_key("t")
    ui.handle_key("y")
    assert copied == [command, command] and tabs == []
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    assert ("t", "resume in tab") in [key[:2] for key in reader_hints(ui)]
    ui.handle_key("t")
    assert tabs == [command] and ui.status == "Resumed in a new Ghostty tab."
    ui.handle_key("\x1b")

    ui.handle_key("j")  # Older sessions without a recorded directory resume from wherever it is run.
    ui.handle_key("y")
    assert copied[-1] == "pi --session legacy"

    ui.handle_key("j")  # With the raw log gone there is nothing to resume, here or in the reader.
    assert "resume" not in preview().casefold()
    assert "y" not in dict(action[:2] for action in ui.session_actions())
    ui.handle_key("\n")
    assert not {"y", "t"} & set(dict(key[:2] for key in reader_hints(ui)))
    ui.handle_key("y")
    ui.handle_key("t")
    assert len(copied) == 3 and tabs == [command]


def reader_hints(ui):
    """The reader's hint row, as handed to draw_keys."""
    drawn = []
    ui.draw_keys = lambda screen, y, x, keys, width: drawn.append(keys)
    ui.draw_transcript = lambda *args: None
    screen = type("Screen", (), {"getmaxyx": lambda self: (40, 150), "erase": lambda self: None,
                                 "addstr": lambda self, *args: None, "hline": lambda self, *args: None})()
    ui.draw_reader(screen)
    del ui.draw_keys, ui.draw_transcript
    return drawn[-1]


@pytest.mark.parametrize("compact", [False, True])
def test_preview_names_feature_branches_but_not_default_ones(store, compact):
    conn, _ = store
    seed(store, branch="feature/syn-975-sidebar")
    seed(store, "older", branch="main", started_at="2020-01-01T00:00:00+00:00")
    ui = SessionManager(conn, cli._delete_managed_session)
    ui.styles = dict.fromkeys(manage_tui.STYLE_ROLES, 0)

    def preview():
        rows = []
        screen = type("Screen", (), {"getmaxyx": lambda self: (40, 150),
                                     "addstr": lambda self, y, x, text, style: rows.append(text)})()
        ui.draw_preview(screen, 0, 0, 40, 120, compact=compact)
        return rows

    line = next(row for row in preview() if "feature/syn-975-sidebar" in row)
    assert line.startswith("Today") if compact else line == "project · feature/syn-975-sidebar"
    ui.handle_key("j")
    assert not any("main" in row for row in preview())


def test_navigation_and_confirmation_cannot_change_target(store):
    conn, _ = store
    for i in range(23):
        seed(store, f"s-{i:02}", started_at=f"2026-09-{i + 1:02}T10:00:00Z")
    ui = SessionManager(conn, cli._delete_managed_session)
    ui.handle_key(curses.KEY_DOWN)
    assert ui.session["session_id"] == "s-21"
    ui.handle_key(curses.KEY_RIGHT)
    assert ui.index == 11 and ui.top == 10  # A screen jump keeps the row's place on screen.
    for _ in range(9):
        ui.handle_key("j")
    assert ui.index == 20 and ui.session["session_id"] == "s-02"
    ui.handle_key("d")
    ui.handle_key(curses.KEY_DOWN)
    ui.handle_key("h")  # Inert while confirming, not the hide action.
    ui.handle_key("\n")
    assert ui.delete_target["session_id"] == "s-02"
    assert db.get_session(conn, "s-02")["hidden_from_recents"] == 0
    ui.handle_key("\x03")
    assert ui.delete_target is None
    assert db.get_session(conn, "s-02") is not None


def test_list_scrolls_continuously_beyond_one_query_chunk(store, monkeypatch):
    conn, _ = store
    monkeypatch.setattr(manage_tui, "CHUNK_SIZE", 12)
    for i in range(25):
        seed(store, f"s-{i:02}", started_at=f"2026-09-{i + 1:02}T10:00:00Z")
    ui = SessionManager(conn, cli._delete_managed_session)
    ui.rows = 4
    for _ in range(5):
        ui.handle_key("j")
    assert (ui.index, ui.top) == (5, 2)  # The view scrolls one row at a time.
    ui.handle_key("k")
    assert (ui.index, ui.top) == (4, 2)  # Moving back within view does not scroll.
    ui.handle_key(curses.KEY_SF)
    ui.handle_key(curses.KEY_SF)
    ui.handle_key(curses.KEY_SF)
    assert (ui.index, ui.top) == (16, 14) and ui.session["session_id"] == "s-08"
    for _ in range(4):
        ui.handle_key(curses.KEY_SF)
    assert (ui.index, ui.top) == (24, 21)  # The last screen is full, not trailing blanks.
    ui.handle_key(curses.KEY_SR)
    assert (ui.index, ui.top) == (20, 17)
    for _ in range(9):
        ui.handle_key("p")
    assert (ui.index, ui.top) == (0, 0) and ui.session["session_id"] == "s-24"


def test_nonterminal_is_rejected_without_mutating_store(store, monkeypatch):
    conn, _ = store
    path = seed(store)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit) as error:
        cli.cmd_manage(argparse.Namespace())
    assert error.value.code == 2
    assert path.exists() and db.get_session(conn, "one") is not None


@pytest.mark.parametrize("columns", [60, 112])
def test_preview_paging_makes_every_word_reachable_on_short_terminals(store, columns):
    class Screen:
        def __init__(self):
            self.text = []

        def getmaxyx(self):
            return 24, columns

        def erase(self):
            self.text.clear()

        def addstr(self, y, x, text, style):
            self.text.append(text)

        def hline(self, *args):
            pass

        def refresh(self):
            pass

    conn, _ = store
    words = {f"word{i:03}" for i in range(100)}
    seed(store, summary=" ".join(sorted(words)))
    ui = SessionManager(conn, cli._delete_managed_session)
    ui.styles = dict.fromkeys(manage_tui.STYLE_ROLES, 0)
    screen = Screen()
    seen = set()
    for _ in range(100):
        ui.draw(screen)
        seen.update(re.findall(r"word\d{3}", " ".join(screen.text)))
        if ui.preview_scroll == ui.preview_max:
            break
        ui.handle_key(curses.KEY_NPAGE)
    assert words <= seen


@pytest.mark.parametrize("width", [52, 56, 70])
@pytest.mark.parametrize("user_count,assistant_count,hidden", [(12, 1234, False), (12, 1234, True), (None, 0, False)])
def test_list_keeps_message_counts_visible_on_narrow_rows(store, width, user_count, assistant_count, hidden):
    class Screen:
        def __init__(self):
            self.rows = {}

        def getmaxyx(self):
            return 40, width + 4

        def addstr(self, y, x, text, style):
            self.rows.setdefault(y, []).append(text)

        def hline(self, *args):
            pass

    conn, _ = store
    seed(store, project="A-project-name-long-enough-to-need-truncation", source="claude",
         started_at="2025-01-01T12:00:00Z",
         user_message_count=user_count, assistant_message_count=assistant_count)
    if hidden:
        db.set_hidden_from_recents(conn, "one", True)
    ui = SessionManager(conn, cli._delete_managed_session)
    ui.styles = dict.fromkeys(manage_tui.STYLE_ROLES, 0)
    screen = Screen()
    ui.draw_list(screen, 0, 0, 30, width)
    subtitle = "".join(screen.rows[3])
    suffix = subtitle.split("Claude", 1)[1]
    assert re.findall(r"\?|\d[\d,]*", suffix) == [
        "?" if count is None else f"{count:,}" for count in (user_count, assistant_count)
    ]
    assert manage_tui.cells(subtitle) <= width - 2
    if hidden:
        assert subtitle.endswith("hidden")


def preview_rows(ui, width=60, height=100):
    """Capture the public preview drawing, including row positions and styles."""
    class Screen:
        def __init__(self):
            self.rows = []

        def getmaxyx(self):
            return height, width

        def addstr(self, y, x, text, style):
            self.rows.append((y, text, style))

    ui.styles = dict.fromkeys(manage_tui.STYLE_ROLES, 0)
    ui.styles["muted"] = 1
    screen = Screen()
    ui.draw_preview(screen, 0, 0, height, width)
    return screen.rows


@pytest.mark.parametrize("count", [0, 1, 4, 5, 12])
def test_preview_samples_user_messages_without_duplicates(store, count):
    conn, _ = store
    messages = [f"request{i:02}" for i in range(count)]
    seed(store, summary=None, user_messages="\n---\n".join(messages))
    ui = SessionManager(conn, cli._delete_managed_session)
    rows = preview_rows(ui)
    text = "\n".join(text for _, text, _ in rows)
    expected = messages if count <= 4 else messages[:2] + messages[-2:]
    assert re.findall(r"request\d{2}", text) == expected
    numbers = [int(number) for number in re.findall(rf"{manage_tui.BAND_BAR} +(\d+)", text)]
    assert numbers == [messages.index(message) + 1 for message in expected]
    omitted = [(text, style) for _, text, style in rows if "omitted" in text]
    if count > 4:
        assert len(omitted) == 1
        assert re.search(rf"\b{count - 4}\b", omitted[0][0])
        assert omitted[0][1] == ui.styles["muted"]
        assert text.index(messages[1]) < text.index("omitted") < text.index(messages[-2])
    else:
        assert not omitted


@pytest.mark.parametrize("width", [24, 60])
def test_preview_truncates_each_message_to_three_cell_safe_lines(store, width):
    conn, _ = store
    seed(store, user_messages="\n---\n".join([
        "begin " + "界語 " * 100 + "unreachable_tail",
        "short_request",
    ]))
    ui = SessionManager(conn, cli._delete_managed_session)
    rows = preview_rows(ui, width=width)
    message_rows = [(y, text) for y, text, _ in rows if "begin" in text or "界" in text]
    assert len(message_rows) == 3
    assert message_rows[-1][1].endswith("…")
    assert all(manage_tui.cells(text) <= width for _, text in message_rows)
    text = "\n".join(text for _, text, _ in rows)
    assert "unreachable_tail" not in text
    assert text.count("short_request") == 1
    assert "Unique searchable experiment" in " ".join(text.split())


@pytest.mark.parametrize("query", ["openingneedle", "middleneedle", "tailneedle"])
def test_preview_keeps_search_evidence_outside_the_visible_sample(store, query):
    conn, _ = store
    messages = ["openingneedle"] if query == "openingneedle" else [
        "opening request", "second request", "middleneedle",
        "penultimate request", "padding " * 100 + "tailneedle",
    ]
    seed(store, user_messages="\n---\n".join(messages))
    ui = SessionManager(conn, cli._delete_managed_session)
    keys(ui, f"/{query}\n")
    assert ui.total == 1
    text = " ".join(text for _, text, _ in preview_rows(ui))
    # Visible matches are not duplicated; omitted/truncated matches retain an excerpt.
    assert text.count(query) == 1


def test_preview_message_sample_remains_reachable_by_paging(store):
    conn, _ = store
    seed(store, summary="A long summary. " * 100,
         user_messages="\n---\n".join(f"request{i:02}" for i in range(8)))
    ui = SessionManager(conn, cli._delete_managed_session)
    seen = set()
    for _ in range(100):
        rows = preview_rows(ui, width=40, height=20)
        seen.update(re.findall(r"request\d{2}", " ".join(text for _, text, _ in rows)))
        if ui.preview_scroll == ui.preview_max:
            break
        ui.handle_key(curses.KEY_NPAGE)
    assert seen == {"request00", "request01", "request06", "request07"}


def keys(ui, text):
    for key in text:
        ui.handle_key(key)


def choose(ui, value):
    """Navigate a visible picker by its value, then activate it."""
    target = next(i for i, option in enumerate(ui.panel_options()) if option[0] == value)
    while ui.panel_selected != target:
        ui.handle_key(curses.KEY_DOWN)
    ui.handle_key("\n")


def test_search_is_inventory_wide_and_input_never_dispatches_actions(store):
    conn, _ = store
    for i in range(24):
        seed(store, f"s-{i:02}", headline="ordinary", summary="routine",
             started_at=f"2026-09-{i + 1:02}T10:00:00Z")
    seed(store, "target", headline="hqdr unusual authentication", summary="uncommon",
         started_at="2025-01-01T00:00:00Z")
    ui = SessionManager(conn, cli._delete_managed_session)
    keys(ui, "/hqdr")
    assert ui.panel == "search" and ui.delete_target is None
    assert db.get_session(conn, "target")["hidden_from_recents"] == 0
    assert ui.total == 25  # Draft input has not changed the result set.
    keys(ui, "\n")
    assert ui.total == 1 and ui.sessions[0]["session_id"] == "target"
    keys(ui, "/\x15discard\x1b")
    assert ui.filters.query == "hqdr" and ui.total == 1
    keys(ui, "c")
    assert ui.total == 25 and not ui.filters.query
    ui.handle_key(curses.KEY_RIGHT)
    assert ui.index == 10
    keys(ui, "/hqdr\n")
    assert ui.index == 0 and ui.total == 1


def test_filters_apply_directly_and_survive_refresh_and_hide(store):
    conn, _ = store
    seed(store, "one", project="alpha", source="pi")
    seed(store, "two", project="beta", source="claude")
    ui = SessionManager(conn, cli._delete_managed_session)
    keys(ui, "falp")
    assert ui.filters.project is None and ui.total == 2
    keys(ui, "\x1b")
    assert ui.panel is None and ui.filters.project is None
    keys(ui, "falp\n")
    assert ui.panel is None and ui.total == 1
    keys(ui, "f\t\t")
    choose(ui, "pi")
    keys(ui, "f\t\t\t")
    choose(ui, "visible")
    assert ui.total == 1 and ui.sessions[0]["session_id"] == "one"
    keys(ui, "rh")
    assert ui.total == 0 and ui.filters.project == "alpha"
    keys(ui, "\t")
    assert ui.total == 1 and ui.hidden_only
    keys(ui, "h")
    assert ui.total == 0
    keys(ui, "\t")
    assert ui.total == 1 and ui.filters.source == "pi"


def test_group_and_project_scopes_are_alternatives_with_independent_search_and_sort(store, tmp_path):
    conn, _ = store
    (tmp_path / "groups.json").write_text(json.dumps({"version": 1, "groups": [
        {"name": "alpha", "projects": ["/work/alpha", "/work/beta"], "files": ["context.md"]},
        {"name": "empty", "projects": ["/unindexed"], "files": ["context.md"]},
    ]}))
    seed(store, "one", project="alpha", project_path="/work/alpha")
    seed(store, "two", project="beta", project_path="/work/beta")
    seed(store, "three", project="gamma", project_path="/work/gamma")
    ui = SessionManager(conn, cli._delete_managed_session)
    keys(ui, "/experiment\ns")
    choose(ui, "oldest")
    keys(ui, "falp")
    options = ui.panel_options()
    assert len(options) == 2  # A same-named group and project stay distinct.
    group_value = next(value for value, _ in options if value != "/work/alpha")
    assert ui.total == 3  # Merely focusing a candidate never applies it.
    choose(ui, group_value)
    assert ui.filters.project_group == "alpha" and ui.filters.project is None
    assert {s["session_id"] for s in ui.sessions} == {"one", "two"}
    keys(ui, "rf")
    assert ui.current_option() == group_value
    assert ui.panel_options()[ui.panel_selected][0] == group_value
    ui.handle_key(curses.KEY_DOWN)
    ui.handle_key(curses.KEY_RESIZE)
    keys(ui, "\x1b")
    assert ui.filters.project_group == "alpha"
    keys(ui, "f")
    choose(ui, "/work/alpha")
    assert ui.filters.project_group is None and ui.filters.project == "/work/alpha"
    assert ui.total == 1
    keys(ui, "f")
    choose(ui, group_value)
    keys(ui, "f")
    choose(ui, None)
    assert ui.total == 3 and ui.filters.project_group is None and ui.filters.project is None
    assert ui.filters.query == "experiment" and ui.sort == "oldest"
    keys(ui, "fempty\n")
    assert ui.total == 0 and ui.filters.project_group == "empty"
    keys(ui, "f\x12")
    assert ui.total == 3 and ui.filters.project_group is None
    assert ui.filters.query == "experiment" and ui.sort == "oldest"
    keys(ui, "f")
    choose(ui, group_value)
    keys(ui, "c")
    assert ui.total == 3 and not ui.customized


def test_project_selection_survives_resize_and_cursor_only_events(store):
    conn, _ = store
    seed(store, "one", project="alpha")
    seed(store, "two", project="beta")
    ui = SessionManager(conn, cli._delete_managed_session)
    keys(ui, "f")
    ui.handle_key(curses.KEY_DOWN)
    ui.handle_key(curses.KEY_DOWN)
    ui.handle_key(curses.KEY_RESIZE)
    ui.handle_key(curses.KEY_LEFT)
    ui.handle_key("\n")
    assert ui.panel is None and ui.filters.project == "beta"
    assert [s["session_id"] for s in ui.sessions] == ["two"]


def test_custom_dates_validate_before_direct_apply_and_cancel_safely(store):
    conn, _ = store
    seed(store, "one", started_at="2026-09-18T12:00:00+00:00")
    seed(store, "two", started_at="2026-08-01T12:00:00+00:00")
    ui = SessionManager(conn, cli._delete_managed_session)
    keys(ui, "f\t")
    choose(ui, "custom")
    keys(ui, "2026-09-01\t2026-08-31\n")
    assert ui.panel == "range" and ui.panel_error
    assert ui.total == 2
    keys(ui, "\x152026-09-30\n")
    assert ui.panel is None
    assert ui.total == 1 and ui.sessions[0]["session_id"] == "one"
    keys(ui, "f\t")
    choose(ui, "custom")
    keys(ui, "\x152026-02-30\n\n")
    assert ui.panel == "range" and ui.panel_error
    keys(ui, "\x1b\x1b")
    assert ui.filters.since == "2026-09-01"


def test_sort_reset_and_empty_search_remain_navigable(store):
    conn, _ = store
    seed(store, "old", started_at="2025-01-01T00:00:00Z", substance_band="substantial")
    seed(store, "new", started_at="2026-01-01T00:00:00Z", substance_band="low_value")
    ui = SessionManager(conn, cli._delete_managed_session)
    keys(ui, "s")
    choose(ui, "oldest")
    assert ui.sessions[0]["session_id"] == "old"
    keys(ui, "/nonexistentxyz\n")
    assert ui.total == 0
    keys(ui, "dhr")
    assert ui.delete_target is None and ui.sessions == []
    keys(ui, "c")
    assert ui.sort == "auto" and ui.sessions[0]["session_id"] == "new"
    keys(ui, "f")
    ui.handle_key(curses.KEY_BTAB)  # Secondary category without an expansion step.
    choose(ui, "substantial")
    assert [s["session_id"] for s in ui.sessions] == ["old"]
    keys(ui, "?dhrq")
    assert ui.panel is None and ui.delete_target is None
    assert db.get_session(conn, "old")["hidden_from_recents"] == 0


def test_switching_categories_cancels_candidates_and_current_is_not_focus(store):
    conn, _ = store
    seed(store, "one", project="alpha")
    seed(store, "two", project="beta")
    ui = SessionManager(conn, cli._delete_managed_session)
    keys(ui, "falp\t")
    assert ui.panel == "dates" and ui.filters.project is None
    ui.handle_key(curses.KEY_BTAB)
    assert ui.panel == "project" and ui.input == "alp"
    ui.handle_key("\n")
    assert ui.filters.project == "alpha"
    keys(ui, "f")
    ui.handle_key(curses.KEY_DOWN)  # Focus beta, but alpha is still applied.
    assert ui.panel_options()[ui.panel_selected][0] == "beta"
    assert ui.current_option() == "alpha"
    keys(ui, "\x1b")
    assert ui.filters.project == "alpha"
    keys(ui, "fhdqrzzzz\n")
    assert ui.panel == "project" and not ui.panel_options()
    assert ui.filters.project == "alpha" and ui.delete_target is None
    assert db.get_session(conn, "one")["hidden_from_recents"] == 0
    ui.handle_key(curses.KEY_DOWN)  # No choices is a safe, cancellable state.
    keys(ui, "\x15\x1b")
    assert ui.panel is None and ui.filters.project == "alpha"


def test_clear_category_or_all_filters_preserves_other_view_settings(store):
    conn, _ = store
    seed(store, "one", project="alpha", source="pi")
    seed(store, "two", project="beta", source="claude")
    ui = SessionManager(conn, cli._delete_managed_session)
    keys(ui, "/experiment\ns")
    choose(ui, "oldest")
    keys(ui, "falp\nf\t\t")
    choose(ui, "pi")
    keys(ui, "f")
    choose(ui, None)  # All projects clears only this facet.
    assert ui.filters.project is None and ui.filters.source == "pi"
    assert ui.total == 1
    keys(ui, "f\x12")  # Clear filters, not search or sorting.
    assert ui.panel is None and ui.total == 2
    assert ui.filters.query == "experiment" and ui.sort == "oldest"
    assert ui.filters.source is None


def test_terminal_text_cannot_emit_controls_or_drop_wide_characters():
    assert "\x1b" not in plain("hello\x1b[2Jworld\nnext")
    assert clipped("你好world", 5) == "你好w"
    text = "你好世界測試"
    assert "".join(wrapped(text, 4)) == text
