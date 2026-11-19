"""Board snapshot tests: the pure parts (usage per day, STATUS parsing, what needs the owner)."""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import snapshot as sn  # noqa: E402


def ts(text: str) -> float:
    return datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()


def job(jid, state, start, end=None, lane="heavy", **extra):
    return {"id": jid, "name": f"job{jid}", "state": state, "lane": lane, "started": ts(start),
            "ended": ts(end) if end else None, **extra}


def test_usage_splits_a_job_at_midnight_and_counts_ends():
    now = ts("2026-11-20 12:00")
    jobs = [job("1", "done", "2026-11-18 22:00", "2026-11-19 03:00"),      # 2 h on the 18th, 3 h on the 19th
            job("2", "failed", "2026-11-19 10:00", "2026-11-19 10:30"),
            job("3", "running", "2026-11-20 11:00"),                         # still running: 1 h so far today
            job("4", "done", "2026-11-19 00:00", "2026-11-19 05:00", lane="light")]
    rows = {r["day"]: r for r in sn.usage_rows(jobs, now, days=3)}
    assert rows["2026-11-18"] == {"day": "2026-11-18", "heavy_hours": 2.0, "jobs": 0, "failed": 0}
    assert rows["2026-11-19"] == {"day": "2026-11-19", "heavy_hours": 3.5, "jobs": 2, "failed": 1}
    assert rows["2026-11-20"]["heavy_hours"] == 1.0


def test_job_rows_are_newest_first_with_minutes():
    now = ts("2026-11-20 12:00")
    rows = sn.job_rows([job("1", "done", "2026-11-20 09:00", "2026-11-20 09:45", after=["0"]),
                        job("2", "running", "2026-11-20 11:30")], now)
    assert [r["id"] for r in rows] == ["2", "1"]
    assert rows[0]["minutes"] == 30 and rows[1]["minutes"] == 45 and rows[1]["after"] == "0"


STATUS = """# 專案現況

## 各工作線一覽

| 工作線 | 負責 | 狀態 | 參考 |
|---|---|---|---|
| Grasping line | Team A | 參考模型：**base** 60k → fine-tune 10k，[報告](validation/x.md) | [下方](#x) |
| 相機 | 硬體 | 沒有實機執行 | [規格](specs/c.md) |

## 等待 owner 決定的事項

1. **論文的 benchmark：** [調查](research/s.md)建議 benchmark X。
2. **DATA 在 71 %**，目標 35 %。

## 文件地圖

1. 這不是待決事項。
"""


def test_status_lines_and_decisions_come_from_the_zh_page():
    lines = sn.status_lines(STATUS)
    assert [r["line"] for r in lines] == ["Grasping line", "相機"]
    assert lines[0]["owner"] == "Team A" and lines[0]["state"].startswith("參考模型：base 60k")
    decisions = sn.status_decisions(STATUS)
    assert [d["n"] for d in decisions] == [1, 2]
    assert decisions[0]["text"].startswith("論文的 benchmark：") and "這不是" not in str(decisions)


def test_attention_lists_recent_failures_stale_prs_unpushed_branches_and_decisions():
    now = ts("2026-11-20 12:00")
    jobs = [job("7", "failed", "2026-11-20 08:00", "2026-11-20 08:05", reason="exit code 1"),
            job("8", "failed", "2026-11-10 08:00", "2026-11-10 08:05", reason="old"),
            job("9", "done", "2026-11-20 09:00", "2026-11-20 09:05")]
    prs = [{"number": 5, "title": "old pr", "branch": "b", "age_days": 3.2, "draft": False, "url": "u"},
           {"number": 6, "title": "new pr", "branch": "c", "age_days": 0.5, "draft": False, "url": "v"},
           {"number": 4, "title": "draft", "branch": "d", "age_days": 30.0, "draft": True, "url": "w"}]
    branches = [{"branch": "claude/x", "flag": "push", "ahead": 3}, {"branch": "claude/y", "flag": "", "ahead": 1}]
    rows = sn.attention_rows(jobs, prs, branches, [{"n": 1, "text": "pick a benchmark"}], now)
    assert [(r["kind"], r["what"]) for r in rows] == [
        ("failed_job", "jobq 7 job7"), ("stale_pr", "#5 old pr"), ("unpushed", "claude/x"),
        ("decision", "pick a benchmark")]


def test_schedule_rows_are_in_running_order_with_clock_times(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBQ_DIR", str(tmp_path))
    now = ts("2026-11-20 12:00")
    base = {"prio": 0, "after": [], "script": "run.sh", "attempt": 1}
    jobs = [{**job("1", "running", "2026-11-20 11:50"), **base, "expect_min": 30},
            {**job("2", "queued", "2026-11-20 11:00"), **base, "started": None, "expect_min": 15},
            {**job("3", "queued", "2026-11-20 11:00"), **base, "started": None, "script": "other.sh"}]
    rows = sn.schedule_rows(jobs, now)
    assert [(r["id"], r["start"][-5:], r["end"][-5:]) for r in rows] == [
        ("1", "11:50", "12:20"), ("2", "12:20", "12:35"), ("3", "12:35", "")]
    assert rows[0]["basis"] == "declared" and rows[2]["basis"] == "unknown" and rows[2]["minutes"] is None
