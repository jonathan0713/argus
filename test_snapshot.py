"""Board snapshot tests: the pure parts (usage per day, STATUS parsing, what needs the owner, the config).

kb and jobq come from the config's tools_dir when it has them, else fallback.py."""
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import snapshot as sn  # noqa: E402

sn.load_config(sn.CONFIG_PATH if sn.CONFIG_PATH.exists() else Path(__file__).parent / "config.example.json")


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


SNAP = {
    "summary": [{"queued": 1, "queue_ends": "2026-11-21 02:20", "no_estimate": 0, "running": 1, "failed_24h": 2, "done_24h": 9,
                 "unpushed_branches": 1, "open_prs": 1, "status_pending": 0, "data_pct": 74, "gpu_free_gb": 2.7}],
    "schedule": [{"id": "7", "name": "train-a", "state": "running", "lane": "heavy", "progress": "25/100",
                  "start": "2026-11-21 01:00", "end": "2026-11-21 02:00", "minutes": 60, "basis": "progress"},
                 {"id": "8", "name": "eval-a", "state": "queued", "lane": "heavy", "progress": "", "start": "2026-11-21 02:00",
                  "end": "2026-11-21 02:20", "minutes": 20, "basis": "declared"}],
    "jobs": [{"id": "6", "name": "old", "state": "failed", "started": "2026-11-20 23:00", "minutes": 3, "reason": "exit code 1"}],
    "branches": [{"branch": "main", "last": "2026-11-20", "ahead": 0, "state": "merged, dirty", "flag": "", "pr": None},
                 {"branch": "claude/x", "last": "2026-11-20", "ahead": 3, "state": "2 unpushed", "flag": "push", "pr": 9}],
    "prs": [{"number": 9, "title": "A PR", "age_days": 2.5, "draft": False, "url": "https://github.com/o/r/pull/9"}],
    "lines": [{"line": "Grasping line", "owner": "Team A", "state": "參考模型"}], "attention": [], "usage": [],
}


def test_app_says_what_runs_and_when_it_ends():
    import app
    now = ts("2026-11-21 01:30")
    view = app.now_view(SNAP, now)
    assert (view["title"], view["name"], view["eta"], view["elapsed"]) == ("現在在跑　#7", "train-a", "預計 02:00 結束", "已跑 30 分鐘")
    assert view["progress"] == (25, 100) and view["basis"] == "估計依據：依目前進度（全程約 1 小時）"
    assert app.queue_line(SNAP, now) == "預計 02:20 全部跑完"
    assert app.bar_text(SNAP, now) == "train-a　預計 02:00 結束　已跑 30 分鐘　25/100"
    idle = {**SNAP, "schedule": [], "summary": [{**SNAP["summary"][0], "queued": 0}]}
    assert app.now_view(idle, now)["name"] == "佇列是空的，沒有工作在跑"
    assert app.queue_line(idle, now) == "目前沒有正在跑或排隊中的工作。"
    unknown = {**SNAP, "summary": [{**SNAP["summary"][0], "queue_ends": "", "no_estimate": 2}]}
    assert app.queue_line(unknown, now) == "2 個工作沒有時間估計"


def test_app_tables_translate_states_and_leave_main_out():
    import app
    t = app.tables(SNAP)
    assert t["schedule"][1][0] == ["7", "train-a", "執行中", "25/100", "01:00", "02:00", 60, "依目前進度"]
    assert t["schedule"][2] == ["warn", None] and t["jobs"][2] == ["bad"]
    assert t["branches"][1] == [["claude/x", "2026-11-20", 3, "2 個未推送", "超過一天未推送", 9, ""]]
    assert [app.basis_text(b) for b in ("declared, overdue", "history, same name (3)", "unknown", "waits on a failed job")] == [
        "排工作時申報（已超時）", "同類工作的歷史", "沒有估計", "前一個工作失敗，不會執行"]
    assert ("24 小時內失敗", 2, True) in app.tiles(SNAP) and ("DATA 用量 %", 74, False) in app.tiles(SNAP)


def test_drive_is_not_ready_until_it_is_mounted(tmp_path):
    drive = tmp_path / "DATA"
    assert not sn.drive_ready(str(drive))                 # no mount point yet
    drive.mkdir(mode=0o000)                               # udisks made the folder, for root only, and is still mounting
    try:
        if __import__("os").getuid():                     # root reads it anyway
            assert not sn.drive_ready(str(drive))
    finally:
        drive.chmod(0o700)
    assert sn.drive_ready(str(drive))


def test_app_draws_without_a_display(tmp_path):
    import subprocess
    pytest = __import__("pytest")
    try:
        import PyQt5  # noqa: F401
    except ImportError:
        pytest.skip("PyQt5 is not installed for this Python")
    (tmp_path / "jobq/jobs").mkdir(parents=True)
    cfg = tmp_path / "config.json"                        # no tools_dir: the built-in fallback, as on a new machine
    cfg.write_text(json.dumps({"jobq_dir": str(tmp_path / "jobq"), "mount": str(tmp_path),
                               "projects": [{"name": "here", "path": str(Path(__file__).parent)}]}))
    png = tmp_path / "board.png"
    env = {**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen", "BOARD_OFFLINE": "1"}
    res = subprocess.run([sys.executable, str(Path(__file__).parent / "app.py"), "--config", str(cfg),
                          "--snapshot-png", str(png)], capture_output=True, text=True, env=env, timeout=120)
    assert res.returncode == 0, res.stderr[-600:]
    assert png.stat().st_size > 20_000 and (tmp_path / "board-small.png").stat().st_size > 500


def test_app_route_view_knows_on_time_late_and_unknown():
    import app
    now = ts("2026-11-21 01:30")
    v = app.now_view(SNAP, now)
    assert (v["start"], v["end"], v["status"], v["remaining"]) == ("01:00", "02:00", "on_time", "還有 30 分鐘")
    assert v["fraction"] == 0.25                                   # the job's own progress, 25/100, not the clock
    by_clock = {**SNAP, "schedule": [{**SNAP["schedule"][0], "progress": ""}]}
    assert app.now_view(by_clock, now)["fraction"] == 0.5
    late = {**SNAP, "schedule": [{**SNAP["schedule"][0], "progress": "", "end": "", "minutes": 20, "basis": "declared, overdue"}]}
    v = app.now_view(late, now)
    assert (v["status"], v["end"], v["remaining"], v["fraction"]) == ("late", "01:20", "比預計晚了 10 分鐘", 1.0)
    unknown = {**SNAP, "schedule": [{**SNAP["schedule"][0], "progress": "", "end": "", "minutes": None, "basis": "unknown"}]}
    v = app.now_view(unknown, now)
    assert (v["status"], v["end"], v["fraction"], v["remaining"]) == ("unknown", "", None, "")
    assert app.now_view({**SNAP, "schedule": []}, now)["status"] == "idle"


def test_app_departures_and_attention_counts():
    import app
    blocked = {"id": "9", "name": "retry", "state": "queued", "lane": "heavy", "progress": "", "start": "", "end": "",
               "minutes": None, "basis": "waits on a failed job"}
    rows = app.departures({**SNAP, "schedule": SNAP["schedule"] + [blocked]})
    assert [(r["time"], r["id"], r["name"], r["length"], r["note"], r["blocked"]) for r in rows] == [
        ("02:00", "8", "eval-a", "20 分鐘", "排工作時申報", False), ("", "9", "retry", "", "前一個工作失敗，不會執行", True)]
    assert "預計 02:00 開始，02:20 結束" in rows[0]["tip"] and "開始時間還算不出來" in rows[1]["tip"]
    attention = [{"kind": "decision"}, {"kind": "failed_job"}, {"kind": "decision"}, {"kind": "unpushed"}]
    assert app.attention_counts({"attention": attention}) == []          # only sessions are counted now
    sessions = [{"level": "attention"}, {"level": "done"}, {"level": "done"}, {"level": "running"}]
    assert app.attention_counts({"attention": attention, "sessions": sessions}) == [
        ("session 等你介入", 1, "warn"), ("session 完成", 2, "info")]


def test_app_speaks_in_plain_lengths_days_and_one_headline():
    import app
    assert [app.span(m) for m in (0.4, 1, 45, 60, 125, None)] == ["不到 1 分鐘", "1 分鐘", "45 分鐘", "1 小時", "2 小時 5 分", ""]
    now = ts("2026-11-21 23:30")
    assert [app.when(s, now) for s in ("2026-11-21 23:56", "2026-11-22 02:10", "2026-11-20 08:00", "2026-11-25 09:00", "")] == [
        "23:56", "明天 02:10", "昨天 08:00", "11-25 09:00", ""]
    attention = [{"kind": "failed_job"}, {"kind": "unpushed"}, {"kind": "unpushed"}, {"kind": "decision"}]
    busy = {**SNAP, "attention": attention, "summary": [{**SNAP["summary"][0], "queue_ends": "2026-11-22 02:20"}]}
    assert app.headline(busy, now) == ("現在有 1 個工作在跑，後面排了 1 個，預計 明天 02:20 全部跑完。"
                                       "沒有 session 在等你。")
    idle = {**SNAP, "attention": [], "summary": [{**SNAP["summary"][0], "running": 0, "queued": 0}]}
    assert app.headline(idle, now) == "佇列是空的，GPU 現在可以用。沒有 session 在等你。"
    done = {"jobs": [{"state": "failed", "started": "2026-11-21 20:00", "minutes": 3, "name": "x"},
                     {"state": "done", "started": "2026-11-21 19:00", "minutes": 75, "name": "train-a"}]}
    assert app.last_done(done) == "上一個完成的工作：train-a（19:00 開始，跑了 1 小時 15 分）"


def test_config_fills_defaults_names_projects_and_marks_status(tmp_path):
    cfg_path = tmp_path / "c.json"
    cfg_path.write_text(json.dumps({"projects": [{"path": "~/a/proj"}, {"name": "I", "path": "/x", "status": True}]}))
    cfg = sn.load_config(cfg_path)
    assert cfg["title"] == "Argus" and cfg["mount"] == sn.DEFAULTS["mount"]
    assert [(p["name"], p["status"]) for p in cfg["projects"]] == [("proj", False), ("I", True)]
    assert cfg["projects"][0]["path"] == Path.home() / "a" / "proj"


def _hwmon(root, name, c, **limits):
    h = root / f"hwmon{len(list(root.iterdir()))}"
    h.mkdir()
    (h / "name").write_text(name + "\n")
    (h / "temp1_input").write_text(str(int(c * 1000)))
    for key, value in limits.items():
        (h / f"temp1_{key}").write_text(str(int(value * 1000)))


def test_temperatures_hold_each_part_to_its_own_threshold(tmp_path):
    _hwmon(tmp_path, "coretemp", 69, crit=100)
    _hwmon(tmp_path, "nvme", 84, max=83.85)
    _hwmon(tmp_path, "acpitz", 28)
    temps = sn.temperatures(tmp_path, smi="48\n", slow="1500, 200\n")       # slowed for heat 1.7 ms since boot
    assert temps == [{"name": "GPU", "c": 48, "limit": 83, "over": False, "slow_us": 1700},
                     {"name": "CPU", "c": 69, "limit": 95, "over": False},
                     {"name": "SSD 1", "c": 84, "limit": 84, "over": True}]
    assert sn.temperatures(tmp_path / "none", smi="83\n", slow="[N/A], [N/A]\n") == \
        [{"name": "GPU", "c": 83, "limit": 83, "over": True, "slow_us": None}]           # the GPU's own 83 °C line
    assert sn.temperatures(tmp_path / "none", smi="", slow="") == []                   # no GPU, no sensors


def _gpu(c, slow_us=0):
    return [{"name": "GPU", "c": c, "limit": 83, "over": c >= 83, "slow_us": slow_us}]


def test_a_part_is_hot_only_after_two_reads_past_its_limit():
    first = sn.confirm_temps(None, _gpu(84), 1000)
    assert not first[0]["hot"]                                       # one read past it is a blip, not heat
    soon = sn.confirm_temps(first, _gpu(84), 1001)                   # a session hook's read a second later
    assert not soon[0]["hot"]
    second = sn.confirm_temps(soon, _gpu(85), 1030)
    assert second[0]["hot"] and second[0]["over_since"] == 1000
    dip = sn.confirm_temps(sn.confirm_temps(None, _gpu(84), 0), _gpu(80), 30)
    assert not dip[0]["hot"] and dip[0]["over_since"] is None        # back under the line: the run starts over
    assert not sn.confirm_temps(dip, _gpu(84), 60)[0]["hot"]
    assert not sn.confirm_temps(None, _gpu(90), 0)[0]["hot"]         # the first read never counts


def test_a_gpu_slowed_for_heat_is_said_at_once():
    import app
    a = sn.confirm_temps(None, _gpu(70, 5_000_000), 0)
    assert not a[0]["slowed"]                                        # first read: nothing to compare with
    b = sn.confirm_temps(a, _gpu(70, 7_300_000), 30)
    assert b[0]["slowed"] and b[0]["slowed_s"] == 2.3 and not b[0]["hot"]
    assert not sn.confirm_temps(b, _gpu(70, 7_300_000), 60)[0]["slowed"]        # no new slowdown
    assert not sn.confirm_temps(b, _gpu(70, 0), 60)[0]["slowed"]                # driver reloaded: count restarts
    assert not sn.confirm_temps(b, _gpu(70, None), 60)[0]["slowed"]             # driver does not say
    data = {**SNAP, "temps": b}
    line = "GPU 因過熱自動降速，上次讀取後累計 2.3 秒"
    assert app.hot_lines(data) == [line]
    assert app.headline(data, 0).startswith(f"溫度警報：{line}。")
    assert app.tiles(data)[-1] == ("GPU 溫度 °C", None, True)                   # the GPU tile turns red
    assert app.hot_notices(set(), data) == ([("critical", "GPU 過熱降速", line)], {"GPU 降速"})
    assert app.hot_notices({"GPU 降速"}, data)[0] == []                          # still slowing: said already
    tiny = sn.confirm_temps(a, _gpu(70, 5_030_000), 30)
    assert app.hot_lines({**SNAP, "temps": tiny}) == ["GPU 因過熱自動降速，上次讀取後不到 0.1 秒"]


def test_heat_is_said_first_and_announced_once():
    import app
    data = {**SNAP, "temps": [{"name": "GPU", "c": 84, "limit": 83, "hot": True},
                              {"name": "CPU", "c": 60, "limit": 95, "hot": False}]}
    assert app.hot_lines(data) == ["GPU 84°C，超過警戒 83°C"]
    assert app.headline(data, 0).startswith("溫度警報：GPU 84°C，超過警戒 83°C。")
    assert app.attention_counts(data)[0] == ("溫度過高", 1, "bad")
    assert app.hot_notices(None, data) == ([], {"GPU"})                              # first read: no notice
    assert app.hot_notices(set(), data) == ([("critical", "溫度過高", "GPU 84°C，超過警戒 83°C")], {"GPU"})
    assert app.hot_notices({"GPU"}, data)[0] == []                                   # still hot: said already


def _job(jid, state, lane="heavy", **kw):
    return {"id": jid, "name": f"j{jid}", "state": state, "lane": lane, **kw}


def test_last_nights_gpu_wait_and_preflight_failure_are_both_alerts(tmp_path):
    now = 100_000.0
    holders = [{"pid": 7, "cmd": "python3 serve.py", "gb": 4.1, "job": ""}]
    waiting = [_job("3018", "done"),
               _job("3019", "queued", wait_reason="GPU: need 13.9 GB free, have 9.8", waiting_since=now - 74 * 60)]
    rows = sn.stuck_rows(waiting, tmp_path, now, holders)
    assert [(r["id"], r["kind"], r["minutes"]) for r in rows] == [("3019", "wait", 74)]
    assert rows[0]["holders"] == holders
    assert sn.stuck_rows(waiting, tmp_path, now - 70 * 60, holders) == []          # 4 minutes: still a wait
    busy = waiting + [_job("3030", "running")]
    assert sn.stuck_rows(busy, tmp_path, now, holders) == []                      # its lane is working
    other = [_job("3019", "queued", wait_reason="next", waiting_since=now - 3600)]
    assert sn.stuck_rows(other, tmp_path, now, holders) == []                     # not the machine's doing

    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "3019.log").write_text(
        "...\nInsufficientResources: training resource preflight failed; NVIDIA GPU memory: need 14.0 GiB, "
        "have 13.8 GiB\n")
    failed = [_job("3019", "failed", ended=now - 600, reason="exit code 1"),
              _job("3020", "blocked", blocked_by="3019"), _job("3021", "blocked", blocked_by="3019")]
    rows = sn.stuck_rows(failed, tmp_path, now, holders)
    assert [(r["kind"], r["blocks"]) for r in rows] == [("failed", ["3020", "3021"])]
    assert rows[0]["why"].startswith("resource preflight failed; NVIDIA GPU memory: need 14.0 GiB")
    (tmp_path / "logs" / "3019.log").write_text("AssertionError: shapes differ\n")
    assert sn.stuck_rows(failed, tmp_path, now, holders) == []                    # a bug, not the machine


def test_stuck_jobs_lead_the_board_and_are_announced_once():
    import app
    data = {**SNAP, "stuck": [{"id": "3019", "name": "train", "kind": "wait", "minutes": 74,
                               "why": "GPU: need 13.9 GB free, have 9.8", "blocks": [],
                               "holders": [{"pid": 7, "cmd": "python3 serve.py", "gb": 4.1, "job": ""},
                                           {"pid": 8, "cmd": "sunshine", "gb": 0.2, "job": ""}]}]}
    line = "#3019 train 卡了 1 小時 14 分：GPU: need 13.9 GB free, have 9.8；GPU 被 python3 serve.py（4.1 G） 占著"
    assert app.stuck_lines(data) == [line]
    assert app.attention_counts(data)[0] == ("排程卡住", 1, "bad")
    assert app.headline(data, 0).startswith("排程卡住：1 個工作被資源擋住")
    assert app.stuck_notices(None, data) == ([], {"3019:wait"})
    assert app.stuck_notices(set(), data)[0] == [("critical", "排程卡住", line)]
    assert app.stuck_notices({"3019:wait"}, data)[0] == []


def test_the_phone_view_carries_the_boards_words_and_no_paths():
    import app
    data = {**SNAP, "sessions": [{"id": "s1", "title": "訓練 A", "project": "lab", "level": "attention",
                                  "since": 0, "asks": "AskUserQuestion", "jobs": [], "failed": [], "branches": [],
                                  "cwd": "/home/x/secret", "open": "claude://code/continue?session=local_1"}],
            "feeds": {"news": [{"title": "GR00T N2", "url": "https://n/x", "source": "NVIDIA", "at": 0}]}}
    v = app.phone_view(data, 0)
    assert v["sessions"][0]["word"] == "等你介入" and v["sessions"][0]["lines"] == ["在等你回答問題"]
    assert v["news"] == [{"title": "GR00T N2", "url": "https://n/x", "note": "NVIDIA"}]
    text = json.dumps(v, ensure_ascii=False)
    assert "/home/x/secret" not in text and "claude://" not in text


def test_a_failure_whose_blocked_step_was_run_again_is_no_longer_stuck(tmp_path):
    now = 100_000.0
    jobs = [_job("3474", "failed", ended=now - 600, reason="killed by memory cap"),
            {**_job("3475", "blocked", blocked_by="3474"), "name": "photo"},
            {**_job("3476", "blocked", blocked_by="3475"), "name": "prime"}]
    assert [r["blocks"] for r in sn.stuck_rows(jobs, tmp_path, now, [])] == [["3475"]]
    queued_again = jobs + [{**_job("3478", "queued"), "name": "photo"}]
    assert sn.stuck_rows(queued_again, tmp_path, now, []) == []
    failed_again = jobs + [{**_job("3478", "failed"), "name": "photo"}]
    assert len(sn.stuck_rows(failed_again, tmp_path, now, [])) == 1             # the re-run failed too: still stuck
