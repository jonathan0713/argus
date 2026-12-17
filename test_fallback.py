"""The built-in stand-ins for jobq and kb: a machine without them still gets branches and a queue schedule."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import fallback  # noqa: E402


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin", "HOME": str(root)})


def test_branches_without_kb(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "a").write_text("a")
    git(tmp_path, "add", "a")
    git(tmp_path, "commit", "-qm", "a")
    git(tmp_path, "checkout", "-qb", "feature")
    (tmp_path / "b").write_text("b")
    git(tmp_path, "add", "b")
    git(tmp_path, "commit", "-qm", "b")
    base, rows = fallback.branch_rows(tmp_path)
    by = {r["branch"]: r for r in rows}
    assert base == "main"
    assert by["feature"]["ahead"] == 1 and fallback.branch_state(by["feature"]) == "local only"
    assert by["main"]["in_base"] and fallback.branch_state(by["main"]) == "merged"


def test_schedule_without_jobq():
    t = 10_000.0
    jobs = [{"id": "1", "name": "a", "state": "running", "lane": "heavy", "started": t - 600, "expect_min": 30},
            {"id": "2", "name": "b", "state": "queued", "lane": "heavy", "expect_min": 10, "after": ["1"]},
            {"id": "3", "name": "c", "state": "queued", "lane": "heavy"},
            {"id": "4", "name": "d", "state": "failed", "lane": "heavy"},
            {"id": "5", "name": "e", "state": "queued", "lane": "fast", "after": ["4"]}]
    plan = fallback.schedule(jobs, t)
    assert plan["1"]["end"] == t + 1200 and plan["2"]["start"] == t + 1200 and plan["2"]["end"] == t + 1800
    assert plan["3"]["start"] == t + 1800 and plan["3"]["end"] is None and plan["3"]["basis"] == "unknown"
    assert plan["5"]["basis"] == "waits on a failed job"


def test_status_tables_without_kb():
    text = "# S\n## 各工作線一覽\n| 線 | 誰 | 狀態 |\n|---|---|---|\n| **A** | x | [ok](r.md) |\n"
    (table,) = fallback.md_tables(text)
    assert table["section"].endswith("各工作線一覽") and table["rows"][0][1] == ["**A**", "x", "[ok](r.md)"]
    assert fallback.strip_md("**A** [ok](r.md)") == "A ok"


def test_missing_tools_dir_uses_the_fallback(tmp_path, monkeypatch):
    import snapshot as sn
    monkeypatch.setattr(sn, "jobq", None)
    monkeypatch.setattr(sn, "kb", None)
    sn.load_tools(tmp_path / "nowhere")
    assert sn.jobq is fallback and sn.kb is fallback
    assert sn.load_jobs(Path("")) == [] and sn.load_jobs(tmp_path) == []
