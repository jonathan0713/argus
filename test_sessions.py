"""Session state: the hook's transitions and files, and how the snapshot ties sessions to jobs and branches."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent / "hooks"))
import agent_event as hook  # noqa: E402
import snapshot as sn  # noqa: E402

PROJECTS = [{"name": "proj", "path": Path("/w/proj"), "status": True}, {"name": "m", "path": Path("/w/m"), "status": False}]


def ev(name, sid="s1", **extra):
    return {"hook_event_name": name, "session_id": sid, "cwd": "/w/proj", "transcript_path": "", **extra}


def test_hook_walks_running_needs_you_running_done_and_writes_only_on_change(tmp_path):
    assert hook.record(ev("UserPromptSubmit"), tmp_path, now=100)["state"] == "running"
    assert hook.record(ev("PostToolUse", tool_name="Bash"), tmp_path, now=110) is None          # no change, no write
    asked = hook.record(ev("PreToolUse", tool_name="AskUserQuestion"), tmp_path, now=120)
    assert asked["state"] == "needs_you" and asked["asks"] == "AskUserQuestion" and asked["turn_started"] == 100
    assert hook.record(ev("PostToolUse", tool_name="AskUserQuestion"), tmp_path, now=130)["state"] == "running"
    done = hook.record(ev("Stop"), tmp_path, now=200)
    assert done["state"] == "done" and done["since"] == 200
    saved = json.loads((tmp_path / "sessions" / "s1.json").read_text())
    assert saved["state"] == "done" and saved["cwd"] == "/w/proj"


def test_hook_reads_permission_notifications_and_ignores_idle_reminders(tmp_path):
    hook.record(ev("UserPromptSubmit"), tmp_path, now=1)
    assert hook.record(ev("Notification", notification_type="idle_prompt", message="Claude is waiting"), tmp_path, now=2) is None
    assert hook.record(ev("Notification", message="Claude needs your permission to use Bash"), tmp_path, now=3)["state"] == "needs_you"
    assert hook.record(ev("Stop", session_id="../x"), tmp_path, now=4) is None
    assert not (tmp_path.parent / "x.json").exists()


def test_hook_never_fails_on_bad_input(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO("not json"))
    assert hook.main() == 0 and capsys.readouterr().out == ""


def job(jid, state, session="s1", ended=None):
    return {"id": jid, "name": f"j{jid}", "state": state, "session": session, "ended": ended, "cwd": "/w/proj"}


def test_sessions_take_their_jobs_failures_and_unpushed_branch(monkeypatch):
    monkeypatch.setattr(sn, "transcript_facts", lambda _p: {"title": "訓練 A", "branch": "claude/a"})
    monkeypatch.setattr(sn, "find_transcript", lambda _s: "")
    now = 10_000.0
    sessions = {"s1": {"session_id": "s1", "state": "running", "at": now - 60, "cwd": "/w/proj/.claude/worktrees/a"},
                "s2": {"session_id": "s2", "state": "needs_you", "at": now - 30, "cwd": "/w/m"}}
    jobs = [job("1", "running"), job("2", "queued"), job("3", "failed", ended=now - 100), job("4", "done")]
    branches = [{"branch": "claude/a", "flag": "push", "project": "proj"}, {"branch": "claude/a", "flag": "push", "project": "m"}]
    rows = {r["id"]: r for r in sn.session_rows(sessions, jobs, branches, PROJECTS, {}, now)}
    s1 = rows["s1"]
    assert (s1["level"], s1["project"], s1["title"]) == ("running", "proj", "訓練 A")    # a failure does not turn it red
    assert [j["id"] for j in s1["jobs"]] == ["1", "2"] and [j["id"] for j in s1["failed"]] == ["3"]
    assert s1["branches"] == ["claude/a"] and rows["s2"]["level"] == "attention" and rows["s2"]["branches"] == ["claude/a"]
    assert [r["id"] for r in sn.session_rows(sessions, jobs, branches, PROJECTS, {}, now)] == ["s2", "s1"]   # waiting first


def test_a_dismissed_session_hides_until_something_new_happens(monkeypatch):
    monkeypatch.setattr(sn, "transcript_facts", lambda _p: {})
    monkeypatch.setattr(sn, "find_transcript", lambda _s: "")
    now = 10_000.0
    sessions = {"s1": {"session_id": "s1", "state": "done", "at": now - 600, "cwd": "/w/proj"}}
    assert [r["level"] for r in sn.session_rows(sessions, [], [], PROJECTS, {}, now)] == ["done"]
    assert sn.session_rows(sessions, [], [], PROJECTS, {"s1": now - 300}, now) == []
    sessions["s1"].update(state="needs_you", at=now - 10)                       # a new event after the dismissal
    assert [r["level"] for r in sn.session_rows(sessions, [], [], PROJECTS, {"s1": now - 300}, now)] == ["attention"]
    new_fail = [job("9", "failed", ended=now - 5)]
    sessions["s1"].update(state="done", at=now - 400)
    assert sn.session_rows(sessions, new_fail, [], PROJECTS, {"s1": now - 300}, now) == []   # a failure brings nothing back
    assert sn.session_rows({}, new_fail, [], PROJECTS, {}, now) == []                        # nor shows a session alone


def test_ended_and_idle_sessions_without_jobs_do_not_show(monkeypatch):
    monkeypatch.setattr(sn, "transcript_facts", lambda _p: {})
    now = 10_000.0
    sessions = {"a": {"session_id": "a", "state": "ended", "at": now - 5, "cwd": "/w/proj"},
                "b": {"session_id": "b", "state": "idle", "at": now - 5, "cwd": "/w/proj"}}
    assert sn.session_rows(sessions, [], [], PROJECTS, {}, now) == []


def test_dismiss_writes_the_mark(tmp_path):
    sn.dismiss(tmp_path, "s1", 50.0)
    assert sn.load_dismissed(tmp_path) == {"s1": 50.0}


def test_attention_leaves_session_jobs_and_claimed_branches_to_the_cards():
    now = 10_000.0
    jobs = [job("1", "failed", ended=now - 10), job("2", "failed", session="", ended=now - 10)]
    branches = [{"branch": "claude/a", "flag": "push", "ahead": 1, "project": "proj"},
                {"branch": "claude/b", "flag": "push", "ahead": 2, "project": "proj"}]
    rows = sn.attention_rows(jobs, [], branches, [], now, frozenset({("proj", "claude/a")}))
    assert [(r["kind"], r["what"]) for r in rows] == [("failed_job", "jobq 2 j2"), ("unpushed", "claude/b")]


def card(level, **extra):
    return {"id": "s1", "title": "訓練 A", "project": "proj", "level": level, "asks": "", "since": 1000.0,
            "turn_started": None, "jobs": [], "failed": [], "branches": [], **extra}


def test_card_lines_say_what_waits_failed_runs_and_is_unpushed():
    import app
    r = card("running", asks="", failed=[{"id": "3", "name": "j3", "reason": "exit code 1"}],
             jobs=[{"id": "1", "state": "running"}, {"id": "2", "state": "queued"}], branches=["claude/a"])
    assert app.session_lines(r) == [("#3 j3 失敗：exit code 1", "sub", "3"), ("工作 #1 執行中、#2 排隊中", "sub", ""),
                                    ("分支 claude/a 超過一天未推送", "warn", "")]
    assert app.session_lines(card("attention", asks="AskUserQuestion"))[0] == ("在等你回答問題", "warn", "")
    assert app.session_lines(card("attention", asks="Bash"))[0] == ("在等你核准 Bash", "warn", "")


def test_notices_only_on_change_and_long_turns():
    import app
    assert app.notices(None, [card("attention")]) == []                                   # first read: baseline
    assert app.notices({"s1": "running"}, [card("attention")]) == [("normal", "需要你介入", "proj　訓練 A")]
    assert app.notices({"s1": "attention"}, [card("attention")]) == []
    long_turn = card("done", since=1000.0, turn_started=1000.0 - 600)
    assert app.notices({"s1": "running"}, [long_turn]) == [("low", "完成了", "proj　訓練 A（跑了 10 分鐘）")]
    assert app.notices({"s1": "running"}, [card("done", turn_started=1000.0 - 30)]) == []   # a short answer: quiet


def test_a_session_open_before_the_hook_shows_at_its_next_tool_call(tmp_path):
    assert hook.record(ev("PostToolUse", tool_name="Bash"), tmp_path, now=5)["state"] == "running"


def test_desktop_ids_map_cli_sessions_to_the_app_and_skip_archived(tmp_path):
    folder = tmp_path / "acct" / "org"
    folder.mkdir(parents=True)
    (folder / "local_a.json").write_text(json.dumps({"cliSessionId": "c1", "lastAssistantCliSessionId": "c2"}))
    (folder / "local_b.json").write_text(json.dumps({"cliSessionId": "c3", "isArchived": True}))
    (folder / "local_c.json").write_text("not json")
    assert sn.desktop_ids(tmp_path) == {"c1": "local_a", "c2": "local_a"}
    assert sn.open_url("local_a") == "claude://code/continue?session=local_a&source=argus"
    assert sn.open_url("") == ""


def _line(**d):
    return json.dumps(d) + "\n"


def test_background_tasks_run_until_their_notice_and_are_read_as_the_file_grows(tmp_path):
    f = tmp_path / "t.jsonl"
    f.write_text(_line(type="user", toolUseResult={"backgroundTaskId": "b1"}, timestamp="2026-12-09T10:00:00Z")
                 + _line(type="user", toolUseResult={"status": "async_launched", "agentId": "a1"},
                         timestamp="2026-12-09T10:00:00Z"))
    now = sn._ts("2026-12-09T11:00:00Z")
    assert sorted(sn.background_tasks(f, now)) == ["a1", "b1"]
    with f.open("a") as h:
        h.write(_line(type="user", message={"content": "<task-notification>\n<task-id>b1</task-id>\n"}))
    assert sn.background_tasks(f, now) == ["a1"]
    assert sn.background_tasks(f, now + 13 * 3600) == []          # no notice in 12 hours: taken as gone


def test_a_finished_turn_with_work_still_running_is_waiting_not_done(tmp_path):
    now = 10_000.0
    sessions = {"s1": {"session_id": "s1", "state": "done", "since": now - 60, "at": now - 60,
                       "cwd": "/w/proj", "transcript": ""}}
    queued = [job("7", "running", session="s1")]
    assert sn.session_rows(sessions, queued, [], PROJECTS, {}, now)[0]["level"] == "waiting"
    assert sn.session_rows(sessions, [], [], PROJECTS, {}, now)[0]["level"] == "done"


def test_the_notice_when_the_work_behind_an_answer_ends():
    import app
    assert app.notices({"s1": "waiting"}, [card("done")]) == [("low", "工作跑完了", "proj　訓練 A")]

