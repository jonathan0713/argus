#!/usr/bin/python3
"""Argus: a desktop app (PyQt5) for the owner. What runs now and when it ends, what comes next, what
needs the owner, across the projects listed in the config (see config.example.json).

    /usr/bin/python3 app.py                 # run it
    /usr/bin/python3 app.py --install       # a launcher in the app menu and on the desktop
    /usr/bin/python3 app.py --install --autostart   # and start it at login
    /usr/bin/python3 app.py --uninstall

The look follows airport conventions, the way Flighty (Apple Design Award 2023, Interaction) treats a flight: the
running job is a route from its start time to its expected end with a marker moving along it, a status word says
whether it is on time, and the queue is a departures list. One accent colour for times; green, red only for status.

It reads the snapshot (`snapshot.py`) in a background thread every 30 seconds; branches
and pull requests, which ask git and GitHub, every 5 minutes. It only reads: no job is started, stopped or changed
from here. It needs the system Python (PyQt5 comes with it on this machine); no package is installed.
"""
from __future__ import annotations

import argparse
import html
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import feeds  # noqa: E402
import web  # noqa: E402
import snapshot as sn  # noqa: E402

REFRESH_SECONDS, SLOW_SECONDS, STALE_SECONDS = 30, 300, 180
DRIVE_WAIT_SECONDS, DRIVE_POLL_MS = 60, 1000   # started at login before the drive is mounted: wait, then read anyway
DONE_NOTIFY_MINUTES = 3     # a finished turn is announced only when it ran at least this long
APP_ID = "argus"
LEGACY_IDS = ("workbench-board", "lab-board")   # earlier names: launchers to remove, settings to carry over
TITLE = ["Argus"]             # from the config's "title"

STATE = {"done": ("完成", "ok"), "failed": ("失敗", "bad"), "running": ("執行中", "warn"), "queued": ("排隊中", ""),
         "cancelled": ("已取消", ""), "blocked": ("被擋住", "bad")}
KIND = {"failed_job": ("工作失敗", "bad"), "stale_pr": ("PR 待合併", "warn"), "unpushed": ("未推送", "warn"),
        "decision": ("待你決定", "muted")}
LEVEL = {"attention": ("等你介入", "warn"), "done": ("完成", "info"), "waiting": ("有初步回覆，工作還在跑", "info"),
         "running": ("執行中", "muted"),
         "idle": ("閒置", "muted")}
NEEDS_ROWS = 6                  # 需要你處理 is this many session lines high; more scroll (owner, 2026-12-09)
SEEN: set[tuple] = set()        # (session, level, since) the owner has hovered: its line stops blinking
BLINK_MS = 650
ASKS = {"AskUserQuestion": "在等你回答問題", "ExitPlanMode": "在等你核准計畫"}
FLAG = {"push": "超過一天未推送", "merge": "超過兩天未合併"}
STATUS_WORD = {"on_time": ("準時", "ok"), "late": ("已超時", "bad"), "unknown": ("沒有估計", "muted"), "idle": ("空閒", "muted")}


# ---------------------------------------------------------------- text, without a display (tested)

def hhmm(stamp: str | None) -> str:
    return (stamp or "")[11:16]


def epoch(stamp: str | None) -> float | None:
    return datetime.strptime(stamp, "%Y-%m-%d %H:%M").timestamp() if stamp else None


def span(minutes: float | None) -> str:
    """A length of time the way a person says it: 45 分鐘, 2 小時 5 分, 不到 1 分鐘."""
    if minutes is None:
        return ""
    m = round(minutes)
    if m < 1:
        return "不到 1 分鐘"
    if m < 60:
        return f"{m} 分鐘"
    return f"{m // 60} 小時" + (f" {m % 60} 分" if m % 60 else "")


def when(stamp: str | None, now: float) -> str:
    """A clock time with the day only when it is not today: 03:56, 明天 02:10, 11-23 09:00."""
    if not stamp:
        return ""
    day = datetime.strptime(stamp[:10], "%Y-%m-%d").date()
    gap = (day - datetime.fromtimestamp(now).date()).days
    lead = {0: "", 1: "明天 ", -1: "昨天 "}.get(gap, stamp[5:10] + " ")
    return lead + stamp[11:16]


def headline(data: dict, now: float) -> str:
    """The whole board in one or two plain sentences."""
    s = data["summary"][0]
    if s["running"]:
        first = f"現在有 {s['running']} 個工作在跑"
        first += f"，後面排了 {s['queued']} 個" if s["queued"] else "，後面沒有排隊的工作"
        if s["queue_ends"]:
            first += f"，預計 {when(s['queue_ends'], now)} 全部跑完。"
        elif s["no_estimate"]:
            first += f"；其中 {s['no_estimate']} 個沒有時間估計，算不出什麼時候跑完。"
        else:
            first += "。"
    elif s["queued"]:
        first = f"目前沒有工作在跑，但有 {s['queued']} 個在排隊（在等資源或等前一步）。"
    else:
        first = "佇列是空的，GPU 現在可以用。"
    needs = [f"{n} 個{' ' if label[:1].isascii() else ''}{label}" for label, n, _ in attention_counts(data)
             if label not in ("溫度過高", "排程卡住")]
    second = ("需要你看的：" + "、".join(needs) + "。") if needs else "沒有 session 在等你。"
    heat = "".join(f"{line}。" for line in hot_lines(data))
    stuck = f"排程卡住：{len(data['stuck'])} 個工作被資源擋住，見右邊。" if data.get("stuck") else ""
    return (f"溫度警報：{heat}" if heat else "") + stuck + first + second


def last_done(data: dict) -> str:
    """The most recent job that finished, for the idle card."""
    for r in data["jobs"]:
        if r["state"] == "done" and r["started"]:
            return f"上一個完成的工作：{r['name']}（{r['started'][11:16]} 開始，跑了 {span(r['minutes'])}）"
    return ""


def basis_text(basis: str | None) -> str:
    b = basis or ""
    late = "（已超時）" if "overdue" in b else ""
    if b == "progress":
        return "依目前進度"
    if b.startswith("declared"):
        return "排工作時申報" + late
    if b.startswith("history"):
        return "同類工作的歷史" + late
    if b == "waits on a failed job":
        return "前一個工作失敗，不會執行"
    return "沒有估計"


def branch_state(state: str) -> str:
    known = {"local only": "只在本機", "pushed": "已推送", "merged": "已合併", "merged, dirty": "已合併（有未提交的變更）"}
    return known.get(state, state.replace(" unpushed", " 個未推送"))


def now_view(data: dict, now: float) -> dict:
    """The running job as a route: where it started, where it should end, how far along, and whether it is on time."""
    running = [r for r in data["schedule"] if r["state"] == "running"]
    s = data["summary"][0]
    if not running:
        idle = "沒有工作在跑，但有工作在排隊（等資源或等前一步）" if s["queued"] else "佇列是空的，沒有工作在跑"
        return {"running": False, "title": "現在", "name": idle, "eta": "", "elapsed": "", "progress": None, "basis": "",
                "id": "", "start": "", "end": "", "fraction": None, "remaining": "", "status": "idle", "session": ""}
    r = running[0]
    started = epoch(r["start"]) or now
    end = epoch(r["end"])
    done_total = tuple(int(x) for x in r["progress"].split("/")) if r["progress"] else None
    planned = started + r["minutes"] * 60 if r["minutes"] is not None else None
    if end is not None:
        status = "on_time"
        remaining = "還有 " + span(max(0.0, (end - now) / 60))
        fraction = done_total[0] / done_total[1] if done_total else (now - started) / max(60.0, end - started)
    elif planned is not None:                      # ran past its estimate: no honest end time
        status, fraction = "late", 1.0
        remaining = "比預計晚了 " + span(max(0.0, (now - planned) / 60))
    else:
        status, fraction, remaining = "unknown", None, ""
    return {"running": True, "title": f"現在在跑　#{r['id']}", "name": r["name"], "id": r["id"],
            "eta": f"預計 {hhmm(r['end'])} 結束" if r["end"] else "沒有預計結束時間",
            "elapsed": "已跑 " + span(max(0.0, (now - started) / 60)), "progress": done_total,
            "basis": "估計依據：" + basis_text(r["basis"]) + (f"（全程約 {span(r['minutes'])}）" if r["minutes"] is not None else ""),
            "start": hhmm(r["start"]), "end": hhmm(r["end"]) or (time.strftime("%H:%M", time.localtime(planned)) if planned else ""),
            "fraction": None if fraction is None else min(1.0, max(0.0, fraction)), "remaining": remaining, "status": status,
            "session": r.get("session", "")}


def queue_line(data: dict, now: float) -> str:
    s = data["summary"][0]
    if not data["schedule"]:
        return "目前沒有正在跑或排隊中的工作。"
    if s["queue_ends"]:
        return f"預計 {when(s['queue_ends'], now)} 全部跑完"
    return f"{s['no_estimate']} 個工作沒有時間估計"


def bar_text(data: dict, now: float) -> str:
    """One line for the small bar and the tray icon's tooltip."""
    v = now_view(data, now)
    if not v["running"]:
        return v["name"]
    progress = f"　{v['progress'][0]}/{v['progress'][1]}" if v["progress"] else ""
    return f"{v['name']}　{v['eta']}　{v['elapsed']}{progress}"


def departures(data: dict) -> list[dict]:
    """The queue as a departures list: when each waiting job should start, how long it takes, on what basis."""
    return [{"time": hhmm(r["start"]), "id": r["id"], "name": r["name"], "length": span(r["minutes"]), "session": r.get("session", ""),
             "note": basis_text(r["basis"]), "blocked": r["basis"] == "waits on a failed job",
             "tip": f"#{r['id']}　{r['name']}\n" + (f"預計 {hhmm(r['start'])} 開始" if r["start"] else "開始時間還算不出來")
                    + (f"，{hhmm(r['end'])} 結束" if r["end"] else "") + f"\n估計依據：{basis_text(r['basis'])}\n點兩下開啟這個工作的 log"}
            for r in data["schedule"] if r["state"] == "queued"]


def ago(ts: float | None, now: float) -> str:
    if not ts:
        return ""
    m = (now - ts) / 60
    return "剛剛" if m < 1 else f"{span(m)}前"


def session_lines(r: dict) -> list[tuple[str, str, str]]:
    """The lines under a session card's title: (text, tone, job id to link to its log or "")."""
    out = []
    if r["level"] == "attention":
        asks = r.get("asks") or ""
        out.append((ASKS.get(asks) or ("在等你核准 " + asks if asks else "在等你"), "warn", ""))
    for j in r["failed"]:
        out.append((f"#{j['id']} {j['name']} 失敗" + (f"：{j['reason']}" if j["reason"] else ""), "sub", j["id"]))
    if r["jobs"]:
        words = "、".join(f"#{j['id']} {STATE.get(j['state'], (j['state'],))[0]}" for j in r["jobs"][:6])
        more = f" 等 {len(r['jobs'])} 個" if len(r["jobs"]) > 6 else ""
        out.append((f"工作 {words}{more}", "sub", ""))
    if r.get("background"):
        out.append((f"背景任務 {r['background']} 個還在跑", "sub", ""))
    for b in r["branches"]:
        out.append((f"分支 {b} 超過一天未推送", "warn", ""))
    return out


def notices(prev: dict[str, str] | None, sessions: list[dict]) -> list[tuple[str, str, str]]:
    """Desktop notices for sessions that just changed level: (urgency, summary, body). Nothing on the first read.
    A failed job is not announced here: jobq already sends its own notice when a job ends for good."""
    return [n[1:] for n in session_notices(prev, sessions)]


def session_notices(prev: dict[str, str] | None, sessions: list[dict]) -> list[tuple[str, str, str, str]]:
    """notices() with the session id first: (id, urgency, summary, body), for the floating cards."""
    if prev is None:
        return []
    out = []
    for r in sessions:
        old, level = prev.get(r["id"]), r["level"]
        if level == old:
            continue
        where = f"{r['project']}　" if r["project"] else ""
        if level == "attention":
            out.append((r["id"], "normal", "需要你介入", where + r["title"]))
        elif level == "done" and old == "waiting":
            out.append((r["id"], "low", "工作跑完了", where + r["title"]))
        elif level == "done" and old != "done":
            ran = (r["since"] - r["turn_started"]) / 60 if r.get("turn_started") else 0
            if ran >= DONE_NOTIFY_MINUTES:
                out.append((r["id"], "low", "完成了", f"{where}{r['title']}（跑了 {span(ran)}）"))
    return out


def attention_counts(data: dict) -> list[tuple[str, int, str]]:
    """(label, how many, tone) per session level that needs the owner, zero counts left out. Unpushed branches,
    failed jobs and STATUS decisions are not counted here (owner, 2026-12-09: 其他 went unread); their pages and the
    tiles still show them."""
    out = [("溫度過高", len(hot_lines(data)), "bad")] if hot_lines(data) else []
    if data.get("stuck"):
        out.append(("排程卡住", len(data["stuck"]), "bad"))
    for level in ("attention", "done"):
        n = sum(r["level"] == level for r in data.get("sessions", []))
        if n:
            out.append((f"session {LEVEL[level][0]}", n, LEVEL[level][1]))
    return out


def tables(data: dict) -> dict[str, tuple[list[str], list[list], list[str | None]]]:
    """Per detail page: headers, rows of plain values, and each row's tone (ok, warn, bad or None)."""
    def tone(state):
        return STATE.get(state, (state, ""))[1] or None
    branches = [r for r in data["branches"] if r["branch"] != "main" or r["ahead"]]   # main itself only when it is ahead
    return {
        "schedule": (["#", "名稱", "狀態", "進度", "開始", "結束", "分", "依據"],
                     [[r["id"], r["name"], STATE.get(r["state"], (r["state"],))[0], r["progress"], hhmm(r["start"]),
                       hhmm(r["end"]), r["minutes"], basis_text(r["basis"])] for r in data["schedule"]],
                     [tone(r["state"]) for r in data["schedule"]]),
        "jobs": (["#", "名稱", "狀態", "開始", "分", "原因"],
                 [[r["id"], r["name"], STATE.get(r["state"], (r["state"],))[0], (r["started"] or "")[5:], r["minutes"],
                   r["reason"]] for r in data["jobs"]], [tone(r["state"]) for r in data["jobs"]]),
        "branches": (["分支", "最後 commit", "領先", "狀態", "提醒", "PR", "專案"],
                     [[r["branch"], r["last"], r["ahead"], branch_state(r["state"]), FLAG.get(r["flag"], ""), r["pr"],
                       r.get("project", "")] for r in branches], ["warn" if r["flag"] else None for r in branches]),
        "prs": (["#", "標題", "已開天數", "草稿", "專案"],
                [[r["number"], r["title"], r["age_days"], "是" if r["draft"] else "", r.get("project", "")]
                 for r in data["prs"]], [None for _ in data["prs"]]),
        "lines": (["工作線", "負責", "狀態", "專案"],
                  [[r["line"], r["owner"], r["state"], r.get("project", "")] for r in data["lines"]],
                  [None for _ in data["lines"]]),
    }


def tiles(data: dict) -> list[tuple[str, object, bool]]:
    s = data["summary"][0]
    return [("24 小時內失敗", s["failed_24h"], s["failed_24h"] > 0), ("24 小時內完成", s["done_24h"], False),
            ("未推送的分支", s["unpushed_branches"], False), ("開啟中的 PR", s["open_prs"], False),
            *([("STATUS 未收進", s["status_pending"], s["status_pending"] > 0)] if s.get("status_kept", True) else []),
            (f"{s.get('disk_name') or 'DATA'} 用量 %", s.get("data_pct"), (s.get("data_pct") or 0) >= 85), ("GPU 可用 G", s.get("gpu_free_gb"), False),
            ("GPU 溫度 °C", s.get("gpu_c"), any((t["hot"] or t.get("slowed")) and t["name"].startswith("GPU")
                                              for t in data.get("temps", [])))]


def phone_view(data: dict, now: float) -> dict:
    """What the phone page shows (web.py serves it as JSON): the same words as the board, no paths, no actions."""
    v = now_view(data, now)
    sessions = []
    for r in data.get("sessions", []):
        word, tone = LEVEL[r["level"]]
        sessions.append({"title": r["title"], "project": r["project"], "word": word, "ago": ago(r["since"], now),
                         "color": C["faint"] if r["level"] == "running" else C[tone],
                         "hollow": r["level"] in ("running", "waiting"),
                         "lines": [t for t, _tone, _job in session_lines(r)]})
    f = data.get("feeds") or {}
    return {
        "title": TITLE[0], "at": time.strftime("%H:%M", time.localtime(now)), "headline": headline(data, now),
        "alerts": stuck_lines(data) + hot_lines(data),
        "sessions": sessions,
        "now": {"running": v["running"], "name": v["name"], "id": v["id"], "start": v["start"], "end": v["end"],
                "fraction": v["fraction"], "remaining": v["remaining"], "elapsed": v["elapsed"], "status": v["status"]},
        "next": [{"time": d["time"], "id": d["id"], "name": d["name"], "length": d["length"], "blocked": d["blocked"]}
                 for d in departures(data)],
        "queue": queue_line(data, now),
        "tiles": [{"name": n, "value": "—" if v_ is None else v_, "bad": bool(b)} for n, v_, b in tiles(data)],
        "papers": [{"title": x["title"], "url": x["url"], "note": x.get("venue", "")} for x in f.get("papers") or []],
        "news": [{"title": x["title"], "url": x["url"], "note": x["source"]} for x in f.get("news") or []],
        "colors": {k: C[k] for k in ("bg", "card", "raised", "text", "sub", "faint", "bad", "warn", "info", "ok", "amber")},
    }


def stuck_lines(data: dict) -> list[str]:
    """One line per job the machine holds back, for the top of 需要你處理: what, why, how long, who holds the GPU."""
    out = []
    for r in data.get("stuck", []):
        if r["kind"] == "wait":
            line = f"#{r['id']} {r['name']} 卡了 {span(r['minutes'])}：{r['why']}"
        else:
            line = (f"#{r['id']} {r['name']} 因資源不足失敗（{r['why'][:60]}），"
                    f"擋住 {'、'.join('#' + b for b in r['blocks'])}")
        holders = [h for h in r.get("holders", []) if h["gb"] >= 0.5]
        if holders:
            line += "；GPU 被 " + "、".join(f"{'jobq #' + h['job'] if h['job'] else h['cmd']}（{h['gb']:g} G）"
                                           for h in holders[:3]) + " 占著"
        out.append(line)
    return out


def stuck_notices(prev: set[str] | None, data: dict) -> tuple[list[tuple[str, str, str]], set[str]]:
    """A critical desktop notice (it stays on screen) when a job becomes stuck; once per job and kind."""
    keys = {f"{r['id']}:{r['kind']}" for r in data.get("stuck", [])}
    if prev is None:
        return [], keys
    out = [("critical", "排程卡住", line) for r, line in zip(data.get("stuck", []), stuck_lines(data))
           if f"{r['id']}:{r['kind']}" not in prev]
    return out, keys


def hot_items(data: dict) -> list[tuple[str, str, str]]:
    """(key, notice title, line) per part past its limit over two reads (snapshot.confirm_temps), and per GPU that
    slowed itself down for heat since the read before."""
    out = []
    for t in data.get("temps", []):
        if t["hot"]:
            out.append((t["name"], "溫度過高", f"{t['name']} {t['c']}°C，超過警戒 {t['limit']}°C"))
        if t.get("slowed"):
            took = f"累計 {t['slowed_s']} 秒" if t["slowed_s"] >= 0.1 else "不到 0.1 秒"
            out.append((f"{t['name']} 降速", "GPU 過熱降速", f"{t['name']} 因過熱自動降速，上次讀取後{took}"))
    return out


def hot_lines(data: dict) -> list[str]:
    """One line per heat alert, for the top of 需要你處理."""
    return [line for _key, _title, line in hot_items(data)]


def hot_notices(prev: set[str] | None, data: dict) -> tuple[list[tuple[str, str, str]], set[str]]:
    """A critical desktop notice when a heat alert begins (not on the first read, not again while it lasts)."""
    items = hot_items(data)
    keys = {key for key, _title, _line in items}
    if prev is None:
        return [], keys
    return [("critical", title, line) for key, title, line in items if key not in prev], keys


# ---------------------------------------------------------------- launcher

LAUNCHER = """[Desktop Entry]
Type=Application
Name={title}
Comment=jobq 排程、各專案的分支與 PR、需要處理的事項
Exec=/usr/bin/python3 {script}
Icon=utilities-system-monitor
Terminal=false
Categories=Development;
StartupWMClass={app}
"""


def launcher_paths(autostart: bool) -> list[Path]:
    paths = [Path.home() / ".local/share/applications" / f"{APP_ID}.desktop"]
    if (Path.home() / "Desktop").is_dir():
        paths.append(Path.home() / "Desktop" / f"{APP_ID}.desktop")
    if autostart:
        paths.append(Path.home() / ".config/autostart" / f"{APP_ID}.desktop")
    return paths


def legacy_launchers() -> list[Path]:
    """Launchers under the board's earlier names (an earlier copy kept in another repository, then workbench-board)."""
    return [p for old in LEGACY_IDS for p in (Path.home() / ".local/share/applications" / f"{old}.desktop",
                                              Path.home() / "Desktop" / f"{old}.desktop",
                                              Path.home() / ".config/autostart" / f"{old}.desktop") if p.exists()]


def install(autostart: bool) -> int:
    for path in launcher_paths(autostart):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(LAUNCHER.format(script=HERE / "app.py", app=APP_ID, title=TITLE[0]))
        path.chmod(0o755)
        print(f"wrote {path}")
    for path in legacy_launchers():
        path.unlink()
        print(f"removed the old launcher {path}")
    print(f"「{TITLE[0]}」is in the app menu" + ("; it starts at login" if autostart else ""))
    return 0


def uninstall() -> int:
    for path in launcher_paths(autostart=True):
        if path.exists():
            path.unlink()
            print(f"removed {path}")
    return 0


# ---------------------------------------------------------------- the app

# Layout: a top bar (name, pages, clock), then two columns. Left: the route card and the departures list.
# Right: what needs the owner, the day's numbers, GPU hours. Tables live on the other pages.
C = {"bg": "#0F1216", "card": "#171B21", "raised": "#1E232B", "line": "#282E38", "text": "#EEF1F5", "sub": "#8D97A6",
     "faint": "#5B6472", "amber": "#F6B93B", "ok": "#3DD68C", "bad": "#FF6B5E", "warn": "#F6B93B", "info": "#6CB2FF",
     "muted": "#8D97A6"}
C["sub"] = C["muted"] = "#A3ADBB"          # secondary text, light enough to read at a glance
C["faint"] = "#75808F"
SANS, MONO = '"Ubuntu", "Noto Sans CJK TC", sans-serif', '"Ubuntu Mono", "DejaVu Sans Mono", monospace'
ZOOM = [1.0]                               # the owner's text size (Ctrl +, Ctrl -, Ctrl 0), kept between runs
ZOOM_STEPS = (0.85, 1.0, 1.15, 1.3, 1.5, 1.75)


def px(n: float) -> int:
    return max(1, round(n * ZOOM[0]))


def build_qss() -> str:
    return f"""
QWidget {{ background: {C['bg']}; color: {C['text']}; font-family: {SANS}; font-size: {px(16)}px; }}
QFrame#card {{ background: {C['card']}; border-radius: 14px; }}
QFrame#card QWidget {{ background: transparent; }}
QLabel#caps {{ color: {C['sub']}; font-size: {px(13)}px; font-weight: 600; letter-spacing: 1px; }}
QLabel#sub {{ color: {C['sub']}; }}
QLabel#faint {{ color: {C['faint']}; font-size: {px(14)}px; }}
QLabel#headline {{ font-size: {px(18)}px; }}
QLabel#brand {{ font-size: {px(17)}px; font-weight: 700; letter-spacing: 2px; }}
QLabel#clock {{ font-family: {MONO}; font-size: {px(26)}px; font-weight: 700; }}
QLabel#jobname {{ font-size: {px(30)}px; font-weight: 700; }}
QLabel#time {{ font-family: {MONO}; font-size: {px(50)}px; font-weight: 700; }}
QLabel#eta {{ font-family: {MONO}; font-size: {px(50)}px; font-weight: 700; color: {C['amber']}; }}
QLabel#num {{ font-family: {MONO}; font-size: {px(30)}px; font-weight: 700; }}
QLabel#stitle {{ font-size: {px(16)}px; }}
QFrame#session {{ background: transparent; border-radius: 8px; border: 3px solid transparent; }}
QFrame#session:hover {{ background: {C['raised']}; }}
QFrame#session[ring="lit"] {{ border: 3px solid {C['text']}; }}
QFrame#session[ring="warn"] {{ border: 3px solid {C['warn']}; }}
QFrame#session[ring="info"] {{ border: 3px solid {C['info']}; }}
QFrame#session QWidget {{ background: transparent; }}
QToolButton#dismiss {{ background: transparent; color: {C['faint']}; border: none; font-size: {px(18)}px; padding: 0 4px; }}
QToolButton#dismiss:hover {{ color: {C['text']}; }}
QPushButton#tab {{ background: transparent; color: {C['sub']}; border: none; border-radius: 9px; padding: 7px 16px; font-weight: 600; font-size: {px(16)}px; }}
QPushButton#tab:hover {{ color: {C['text']}; }}
QPushButton#tab:checked {{ background: {C['raised']}; color: {C['text']}; }}
QToolButton#more {{ background: transparent; color: {C['sub']}; border: none; font-size: {px(22)}px; padding: 2px 8px; border-radius: 8px; }}
QToolButton#more:hover {{ background: {C['raised']}; color: {C['text']}; }}
QToolButton#more::menu-indicator {{ image: none; }}
QMenu {{ background: {C['raised']}; border: 1px solid {C['line']}; border-radius: 8px; padding: 6px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {C['line']}; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {C['line']}; border-radius: 3px; min-height: 28px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {C['line']}; border-radius: 3px; min-width: 28px; }}
QTableWidget {{ background: transparent; border: none; gridline-color: transparent; selection-background-color: {C['raised']};
               selection-color: {C['text']}; alternate-background-color: transparent; }}
QTableWidget::item {{ padding: 9px 10px; border-bottom: 1px solid {C['line']}; }}
QHeaderView::section {{ background: transparent; color: {C['sub']}; border: none; border-bottom: 1px solid {C['line']};
                       padding: 8px 10px; font-size: {px(13)}px; font-weight: 600; }}
QTableCornerButton::section {{ background: transparent; border: none; }}
QToolTip {{ background: {C['raised']}; color: {C['text']}; border: 1px solid {C['line']}; padding: 8px; font-size: {px(14)}px; }}
"""


def run_app(a) -> int:
    from PyQt5 import QtCore, QtGui, QtNetwork, QtWidgets
    Qt = QtCore.Qt

    class Fetcher(QtCore.QObject):
        fetched = QtCore.pyqtSignal(dict)
        failed = QtCore.pyqtSignal(str)
        waiting = QtCore.pyqtSignal(str)

        def __init__(self):
            super().__init__()
            self.started = time.time()
            self.slow, self.slow_at = None, 0.0     # slow stays None until the first read that worked
            self.temps = None           # the last read's temperatures: a part is hot only over two reads
            self.feeds = feeds.cached()

        @QtCore.pyqtSlot()
        def fetch(self):
            now = time.time()
            if (self.slow is None and not a.snapshot_png and now - self.started < DRIVE_WAIT_SECONDS
                    and not sn.drive_ready(a.cfg["mount"])):
                self.waiting.emit(Path(a.cfg["mount"]).name)
                return
            try:
                slow = self.slow if now - self.slow_at < SLOW_SECONDS else None
                data = sn.snapshot(a.cfg["projects"], a.jobq_dir, a.cfg["mount"], now, slow=slow, prev_temps=self.temps)
                self.temps = data["temps"]
                if slow is None:
                    self.slow, self.slow_at = {"prs": data["prs"], "branches": data["branches"]}, now
                data["_ts"] = now
                data["feeds"] = self.feeds
                self.fetched.emit(data)
                if feeds.stale(self.feeds, now) and not a.snapshot_png:   # hourly, after the board has its data
                    self.feeds = feeds.load(now)
                    self.fetched.emit({**data, "feeds": self.feeds})
            except Exception as exc:  # noqa: BLE001  the window stays up and says so
                self.failed.emit(f"{type(exc).__name__}: {exc}")

    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(TITLE[0])
    app.setDesktopFileName(APP_ID)
    app.setQuitOnLastWindowClosed(False)
    settings = QtCore.QSettings("argus", APP_ID)
    if not settings.allKeys():                     # first run after a rename: keep the owner's size, page and place
        for org, old_id in (("workbench", "workbench-board"), ("lab", "lab-board")):
            old = QtCore.QSettings(org, old_id)
            if old.allKeys():
                for key in old.allKeys():
                    settings.setValue(key, old.value(key))
                break
    if not a.snapshot_png:
        ZOOM[0] = settings.value("zoom", 1.0, type=float)
    app.setStyleSheet(build_qss())
    lock = QtCore.QLockFile(str(Path(QtCore.QDir.tempPath()) / f"{APP_ID}-{os.getuid()}.lock"))
    channel = f"{APP_ID}-{os.getuid()}"            # a second start tells the running one what to do, then exits
    if not a.snapshot_png and not lock.tryLock(100):
        sock = QtNetwork.QLocalSocket()
        sock.connectToServer(channel)
        if sock.waitForConnected(500):
            sock.write(b"toggle" if a.toggle else b"show")
            sock.flush()
            sock.waitForBytesWritten(500)
            sock.disconnectFromServer()
        else:
            print(f"{TITLE[0]} is already running")
        return 0

    def log_url(job_id):
        return QtCore.QUrl.fromLocalFile(str(a.jobq_dir / "logs" / f"{job_id}.log")).toString()

    def text(value="", name=None, wrap=False, align=None):
        w = QtWidgets.QLabel(str(value))
        if name:
            w.setObjectName(name)
        w.setWordWrap(wrap)
        if align:
            w.setAlignment(align)
        return w

    def card(*, margins=(22, 18, 22, 18), spacing=10):
        frame = QtWidgets.QFrame()
        frame.setObjectName("card")
        box = QtWidgets.QVBoxLayout(frame)
        box.setContentsMargins(*margins)
        box.setSpacing(spacing)
        return frame, box

    def clear(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                clear(item.layout())

    class Pill(QtWidgets.QLabel):
        """A status word on a tinted ground."""
        def set(self, word, tone):
            color = QtGui.QColor(C[tone])
            self.setText(word)
            self.setStyleSheet(f"color: {C[tone]}; background: rgba({color.red()},{color.green()},{color.blue()},38); "
                               f"border-radius: {px(12)}px; padding: {px(4)}px {px(14)}px; font-size: {px(14)}px; font-weight: 700;")

    class Route(QtWidgets.QWidget):
        """Start dot, end dot, and a marker as far along the line as the job is."""
        def __init__(self):
            super().__init__()
            self.fraction, self.tone = None, "amber"
            self.setMinimumSize(160, 40)
            self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

        def set(self, fraction, tone):
            self.fraction, self.tone = fraction, tone
            self.update()

        def paintEvent(self, _event):
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            y, x0, x1 = self.height() / 2, 10.0, self.width() - 10.0
            track = QtGui.QPen(QtGui.QColor(C["line"]), 3, Qt.SolidLine if self.fraction is not None else Qt.DashLine, Qt.RoundCap)
            p.setPen(track)
            p.drawLine(QtCore.QPointF(x0, y), QtCore.QPointF(x1, y))
            color = QtGui.QColor(C[self.tone])
            if self.fraction is not None:
                x = x0 + (x1 - x0) * self.fraction
                p.setPen(QtGui.QPen(color, 3, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QtCore.QPointF(x0, y), QtCore.QPointF(x, y))
                halo = QtGui.QColor(color)
                halo.setAlpha(60)
                p.setPen(Qt.NoPen)
                p.setBrush(halo)
                p.drawEllipse(QtCore.QPointF(x, y), 11, 11)
                p.setBrush(color)
                p.drawEllipse(QtCore.QPointF(x, y), 6, 6)
            p.setPen(Qt.NoPen)
            p.setBrush(color if self.fraction is not None else QtGui.QColor(C["faint"]))
            p.drawEllipse(QtCore.QPointF(x0, y), 4.5, 4.5)
            p.setBrush(QtGui.QColor(C["bg"]))
            p.setPen(QtGui.QPen(QtGui.QColor(C["faint"] if self.fraction != 1.0 else C[self.tone]), 2))
            p.drawEllipse(QtCore.QPointF(x1, y), 4.5, 4.5)
            p.end()

    class Hero(QtWidgets.QFrame):
        hovered = QtCore.pyqtSignal(str)

        def __init__(self):
            super().__init__()
            self.setObjectName("card")
            self.session = ""
            box = QtWidgets.QVBoxLayout(self)
            box.setContentsMargins(26, 22, 26, 22)
            box.setSpacing(6)
            head = QtWidgets.QHBoxLayout()
            self.kicker, self.pill = text(name="caps"), Pill()
            head.addWidget(self.kicker)
            head.addStretch(1)
            head.addWidget(self.pill)
            self.name = text(name="jobname", wrap=True)
            self.start, self.end = text(name="time"), text(name="eta", align=Qt.AlignRight)
            self.route = Route()
            times = QtWidgets.QHBoxLayout()
            times.setSpacing(18)
            times.addWidget(self.start)
            times.addWidget(self.route, 1)
            times.addWidget(self.end)
            caps = QtWidgets.QHBoxLayout()
            self.start_cap, self.end_cap = text("開始", "faint"), text("預計結束", "faint", align=Qt.AlignRight)
            caps.addWidget(self.start_cap)
            caps.addStretch(1)
            caps.addWidget(self.end_cap)
            facts = QtWidgets.QHBoxLayout()
            facts.setSpacing(28)
            self.elapsed, self.remaining, self.basis = text(name="sub"), text(name="sub"), text(name="faint")
            self.log = text(name="faint")
            self.log.setTextFormat(Qt.RichText)
            self.log.setOpenExternalLinks(True)
            self.log.setToolTip("用預設的文字檢視器開啟這個工作的 log")
            for w in (self.elapsed, self.remaining, self.basis):
                facts.addWidget(w)
            facts.addStretch(1)
            facts.addWidget(self.log)
            self.last = text(name="sub", wrap=True)
            box.addLayout(head)
            box.addWidget(self.name)
            box.addSpacing(10)
            box.addLayout(times)
            box.addLayout(caps)
            box.addSpacing(8)
            box.addLayout(facts)
            box.addWidget(self.last)

        def enterEvent(self, _e):
            self.hovered.emit(self.session)

        def leaveEvent(self, _e):
            self.hovered.emit("")

        def set_lit(self, on):
            self.setStyleSheet(f"QFrame#card {{ border: 2px solid {C['text'] if on else 'transparent'}; }}")

        def show_data(self, data, now):
            v = now_view(data, now)
            self.session = v["session"]
            word, tone = STATUS_WORD[v["status"]]
            self.pill.set(word, tone)
            self.kicker.setText(f"現在在跑　#{v['id']}" if v["running"] else "現在")
            self.name.setText(v["name"])
            for w in (self.start, self.end, self.route, self.start_cap, self.end_cap, self.elapsed, self.remaining, self.basis, self.log):
                w.setVisible(v["running"])
            self.last.setVisible(not v["running"])
            if not v["running"]:
                self.last.setText(last_done(data))
                return
            self.log.setText(f'<a href="{log_url(v["id"])}" style="color:{C["sub"]}">看 log</a>')
            self.start.setText(v["start"] or "--:--")
            self.end.setText(v["end"] or "--:--")
            late = v["status"] == "late"
            self.end.setStyleSheet(f"color: {C['bad'] if late else C['amber'] if v['status'] == 'on_time' else C['faint']}")
            self.end_cap.setText("原本預計結束" if late else "預計結束" if v["end"] else "沒有估計")
            self.route.set(v["fraction"], "bad" if late else "amber")
            progress = f"　進度 {v['progress'][0]}/{v['progress'][1]}" if v["progress"] else ""
            self.elapsed.setText(v["elapsed"] + progress)
            self.remaining.setText(v["remaining"])
            self.remaining.setStyleSheet(f"color: {C['bad']}" if late else "")
            self.basis.setText(v["basis"])

    class Departures(QtWidgets.QWidget):
        """The waiting jobs as a departures list, painted: time, a connector, the name, how long it takes."""
        opened = QtCore.pyqtSignal(str)
        hovered = QtCore.pyqtSignal(str)

        def __init__(self):
            super().__init__()
            self.rows = []
            self.lit = set()
            self.ROW = px(62)
            self.setMouseTracking(True)

        def set_lit(self, ids):
            if set(ids) != self.lit:
                self.lit = set(ids)
                self.update()

        def mouseMoveEvent(self, e):
            row = self.row_at(e.pos())
            self.hovered.emit(row["session"] if row else "")

        def leaveEvent(self, _e):
            self.hovered.emit("")

        def show_rows(self, rows):
            self.rows = rows
            self.ROW = px(62)
            self.setMinimumHeight(max(self.ROW, len(rows) * self.ROW))
            self.update()

        def row_at(self, pos):
            i = int(pos.y() // self.ROW)
            return self.rows[i] if 0 <= i < len(self.rows) else None

        def event(self, e):
            if e.type() == QtCore.QEvent.ToolTip:
                row = self.row_at(e.pos())
                QtWidgets.QToolTip.showText(e.globalPos(), row["tip"] if row else "", self)
                return True
            return super().event(e)

        def mouseDoubleClickEvent(self, e):
            row = self.row_at(e.pos())
            if row:
                self.opened.emit(row["id"])

        def paintEvent(self, _event):
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            mono = QtGui.QFont("Ubuntu Mono")
            mono.setBold(True)
            mono.setPixelSize(px(22))
            name_font = QtGui.QFont(self.font())
            name_font.setPixelSize(px(17))
            small = QtGui.QFont(self.font())
            small.setPixelSize(px(14))
            pad = px(10)                                            # room for the outline a hovered session draws
            w, tx, cx, nx = self.width() - pad, px(78), pad + px(100), pad + px(124)   # time width, connector x, name x
            if not self.rows:
                p.setPen(QtGui.QColor(C["sub"]))
                p.drawText(QtCore.QRectF(0, 0, w, self.ROW), Qt.AlignVCenter | Qt.AlignLeft, "沒有排隊中的工作。")
            for i, r in enumerate(self.rows):
                top, mid = i * self.ROW, i * self.ROW + self.ROW / 2
                if r["id"] in self.lit:
                    p.setPen(QtGui.QPen(QtGui.QColor(C["text"]), 1.5))
                    p.setBrush(Qt.NoBrush)
                    p.drawRoundedRect(QtCore.QRectF(1, top + 3, self.width() - 2, self.ROW - 6), 8, 8)
                p.setFont(mono)
                p.setPen(QtGui.QColor(C["amber"] if r["time"] else C["faint"]))
                p.drawText(QtCore.QRectF(pad, top, tx, self.ROW), Qt.AlignVCenter | Qt.AlignLeft, r["time"] or "--:--")
                p.setPen(QtGui.QPen(QtGui.QColor(C["line"]), 2))
                if i > 0:
                    p.drawLine(QtCore.QPointF(cx, top), QtCore.QPointF(cx, mid - 8))
                if i < len(self.rows) - 1:
                    p.drawLine(QtCore.QPointF(cx, mid + 8), QtCore.QPointF(cx, top + self.ROW))
                p.setBrush(QtGui.QColor(C["bg"]))
                p.setPen(QtGui.QPen(QtGui.QColor(C["bad"] if r["blocked"] else C["faint"]), 2))
                p.drawEllipse(QtCore.QPointF(cx, mid), 5, 5)
                p.setFont(small)
                p.setPen(QtGui.QColor(C["sub"]))
                length = r["length"] or "—"
                lw = p.fontMetrics().horizontalAdvance(length) + 4
                p.drawText(QtCore.QRectF(w - lw - 4, top, lw, self.ROW), Qt.AlignVCenter | Qt.AlignRight, length)
                room = w - nx - lw - 16
                half = self.ROW / 2
                p.setFont(name_font)
                p.setPen(QtGui.QColor(C["text"]))
                p.drawText(QtCore.QRectF(nx, top + px(6), room, half - px(4)), Qt.AlignBottom | Qt.AlignLeft,
                           p.fontMetrics().elidedText(r["name"], Qt.ElideMiddle, int(room)))
                p.setFont(small)
                p.setPen(QtGui.QColor(C["bad"] if r["blocked"] else C["faint"]))
                p.drawText(QtCore.QRectF(nx, top + half + px(2), room, half - px(8)), Qt.AlignTop | Qt.AlignLeft, f"#{r['id']}　{r['note']}")
            p.end()

    class Bars(QtWidgets.QWidget):
        """Hours the heavy lane was busy on each of the last days; today in the accent colour."""
        def __init__(self):
            super().__init__()
            self.rows = []
            self.setMinimumHeight(72)

        def show_rows(self, rows):
            self.rows = rows
            self.setToolTip("每一條是一天，最右邊是今天。\n" + "\n".join(
                f"{r['day'][5:]}：忙了 {r['heavy_hours']} 小時，跑完 {r['jobs']} 個" + (f"，失敗 {r['failed']} 個" if r["failed"] else "") for r in rows))
            self.update()

        def paintEvent(self, _event):
            if not self.rows:
                return
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            w, h = self.width(), self.height()
            step = w / len(self.rows)
            for i, r in enumerate(self.rows):
                hours = min(24.0, float(r["heavy_hours"] or 0))
                bar = max(3.0, (h - 4) * hours / 24)
                p.setBrush(QtGui.QColor(C["amber"] if i == len(self.rows) - 1 else "#39414E"))
                p.drawRoundedRect(QtCore.QRectF(i * step + step * 0.18, h - bar, step * 0.64, bar), 3, 3)
            p.end()

    class Table(QtWidgets.QTableWidget):
        def __init__(self, stretch_column=1):
            super().__init__()
            self.stretch_column = stretch_column
            self.setEditTriggers(self.NoEditTriggers)
            self.setSelectionBehavior(self.SelectRows)
            self.setShowGrid(False)
            self.verticalHeader().setVisible(False)
            self.setSortingEnabled(True)
            self.setWordWrap(True)
            self.setFocusPolicy(Qt.NoFocus)

        def show_rows(self, headers, rows, row_tones):
            self.setSortingEnabled(False)
            self.setColumnCount(len(headers))
            self.setHorizontalHeaderLabels(headers)
            self.setRowCount(len(rows))
            for i, (row, tone) in enumerate(zip(rows, row_tones)):
                for j, value in enumerate(row):
                    item = QtWidgets.QTableWidgetItem()
                    item.setData(Qt.DisplayRole, "" if value is None else value)       # numbers sort as numbers
                    if isinstance(value, (int, float)):
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if tone and headers[j] in ("狀態", "提醒"):
                        item.setForeground(QtGui.QBrush(QtGui.QColor(C[tone])))
                    self.setItem(i, j, item)
            header = self.horizontalHeader()
            header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
            header.setSectionResizeMode(min(self.stretch_column, len(headers) - 1), QtWidgets.QHeaderView.Stretch)
            self.resizeRowsToContents()
            self.setSortingEnabled(True)

    class SmallBar(QtWidgets.QWidget):
        """One always-on-top line; drag it anywhere, double-click for the full window."""
        opened = QtCore.pyqtSignal()

        def __init__(self):
            super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.dot, self.name, self.eta, self.left = text("●"), text(), text(), text(name="sub")
            self.name.setStyleSheet("font-weight: 700; background: transparent;")
            self.eta.setStyleSheet(f"font-family: {MONO}; font-size: {px(20)}px; font-weight: 700; color: {C['amber']}; background: transparent;")
            box = QtWidgets.QHBoxLayout(self)
            box.setContentsMargins(16, 8, 18, 8)
            box.setSpacing(12)
            for w in (self.dot, self.name, self.eta, self.left):
                w.setAttribute(Qt.WA_TransparentForMouseEvents)
                box.addWidget(w)
            self.left.setStyleSheet(f"color: {C['sub']}; background: transparent;")
            self.setToolTip("拖曳可移動；點兩下回到完整看板")
            self.drag = None

        def show_data(self, data, now):
            v = now_view(data, now)
            tone = {"on_time": "ok", "late": "bad"}.get(v["status"], "faint")
            self.dot.setStyleSheet(f"color: {C[tone]}; background: transparent;")
            self.name.setText(v["name"])
            self.eta.setText(v["end"] if v["running"] else "")
            self.eta.setVisible(bool(v["running"] and v["end"]))
            self.left.setText(v["remaining"] or v["elapsed"])
            self.left.setVisible(bool(v["running"]))
            self.adjustSize()

        def paintEvent(self, _event):
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setPen(QtGui.QPen(QtGui.QColor(C["line"]), 1))
            p.setBrush(QtGui.QColor(C["card"]))
            p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.height() / 2, self.height() / 2)
            p.end()

        def mousePressEvent(self, e):
            self.drag = e.globalPos() - self.frameGeometry().topLeft()

        def mouseMoveEvent(self, e):
            if self.drag is not None:
                self.move(e.globalPos() - self.drag)

        def mouseReleaseEvent(self, _e):
            self.drag = None

        def mouseDoubleClickEvent(self, _e):
            self.opened.emit()

    class Elided(QtWidgets.QLabel):
        """One line of text that ends in … when the row is too narrow."""
        def __init__(self, full, name=None):
            super().__init__()
            self.full = full
            if name:
                self.setObjectName(name)
            self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
            self.setText(full)

        def resizeEvent(self, e):
            self.setText(self.fontMetrics().elidedText(self.full, Qt.ElideRight, max(10, self.width())))
            super().resizeEvent(e)

    class Dot(QtWidgets.QWidget):
        """A state dot drawn, not typed: a filled disc, or a ring with a thick stroke that reads at a glance."""
        def __init__(self, color, hollow=False, size=None):
            super().__init__()
            self.color, self.hollow = QtGui.QColor(color), hollow
            d = size or px(16)
            self.setFixedSize(d, d)

        def paintEvent(self, _e):
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            w = max(3, round(self.width() * 0.2))
            if self.hollow:
                p.setPen(QtGui.QPen(self.color, w))
                p.setBrush(Qt.NoBrush)
                r = QtCore.QRectF(self.rect()).adjusted(w / 2 + 1, w / 2 + 1, -w / 2 - 1, -w / 2 - 1)
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(self.color)
                r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
            p.drawEllipse(r)
            p.end()

    class Popup(QtWidgets.QWidget):
        """A card that floats over every window, top right, when a session needs the owner while the board is not
        in front. It stays until clicked (opens the conversation, or the board for a terminal session), closed with
        ×, or the session moves on; it never takes the keyboard focus."""
        closed = QtCore.pyqtSignal(str)

        def __init__(self, r, summary, body, open_board):
            super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                             | Qt.WindowDoesNotAcceptFocus)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.setAttribute(Qt.WA_DeleteOnClose)
            self.setAttribute(Qt.WA_TranslucentBackground)     # the rounded card is drawn by the frame inside
            self.sid, self.level, self.url, self.open_board = r["id"], r["level"], r.get("open", ""), open_board
            tone = LEVEL[r["level"]][1]
            outer = QtWidgets.QVBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            frame = QtWidgets.QFrame()
            frame.setObjectName("popup")
            frame.setStyleSheet(f"QFrame#popup {{ background: {C['card']}; border: 3px solid {C[tone]}; "
                                f"border-radius: 12px; }} QFrame#popup QWidget {{ background: transparent; }}")
            outer.addWidget(frame)
            row = QtWidgets.QHBoxLayout(frame)
            row.setContentsMargins(px(14), px(10), px(8), px(10))
            row.setSpacing(px(10))
            row.addWidget(Dot(C[tone], hollow=r["level"] == "waiting", size=px(18)))
            col = QtWidgets.QVBoxLayout()
            col.setSpacing(0)
            head = text(summary, "faint")
            head.setStyleSheet(f"color: {C[tone]}; font-weight: 700;")
            col.addWidget(head)
            col.addWidget(Elided(body, "stitle"))
            row.addLayout(col, 1)
            close = QtWidgets.QToolButton()
            close.setObjectName("dismiss")
            close.setText("×")
            close.setCursor(Qt.PointingHandCursor)
            close.clicked.connect(self.close)
            row.addWidget(close, 0, Qt.AlignTop)
            self.setCursor(Qt.PointingHandCursor)
            self.setToolTip("點一下打開這個對話" if self.url else "點一下打開 Argus")
            self.setFixedWidth(px(380))

        def mousePressEvent(self, e):
            if e.button() == Qt.LeftButton:
                if self.url:
                    QtGui.QDesktopServices.openUrl(QtCore.QUrl(self.url))
                else:
                    self.open_board()
                self.close()

        def closeEvent(self, e):
            self.closed.emit(self.sid)
            super().closeEvent(e)

    class SessionRow(QtWidgets.QFrame):
        """One session in 需要你處理, one line like a sidebar entry: title, project, and a dot on the right in its
        state's colour (yellow waits for the owner, blue done, a hollow grey ring while it runs). A click
        opens its jobs, failures and branch below the line; hovering outlines its jobs on the left; × (shown on
        hover) stops following it until it has news."""
        hovered = QtCore.pyqtSignal(str)
        dismissed = QtCore.pyqtSignal(str)
        toggled = QtCore.pyqtSignal(str, bool)

        def __init__(self, r, now, many_projects, expanded):
            super().__init__()
            self.setObjectName("session")
            self.sid = r["id"]
            word, tone = LEVEL[r["level"]]
            self.lit = False
            self.blink = {"attention": "warn", "done": "info"}.get(r["level"], "")
            self.ack = (r["id"], r["level"], r["since"])
            outer = QtWidgets.QVBoxLayout(self)
            outer.setContentsMargins(px(10), px(6), px(6), px(6))
            outer.setSpacing(px(4))
            line = QtWidgets.QHBoxLayout()
            line.setSpacing(px(8))
            self.url = r.get("open", "")
            self.more = QtWidgets.QToolButton()
            self.more.setObjectName("dismiss")
            self.more.setText("▾" if expanded else "▸")
            self.more.setCursor(Qt.PointingHandCursor)
            self.more.setToolTip("展開或收起它的工作、失敗與分支")
            self.more.clicked.connect(self.flip)
            line.addWidget(self.more)
            line.addWidget(Elided(r["title"], "stitle"), 1)
            if many_projects and r["project"]:
                line.addWidget(text(r["project"], "faint"))
            self.close = QtWidgets.QToolButton()
            self.close.setObjectName("dismiss")
            self.close.setText("×")
            self.close.setCursor(Qt.PointingHandCursor)
            self.close.setToolTip("取消關注：先收起來，這個 session 有新事件時會再出現")
            self.close.clicked.connect(lambda: self.dismissed.emit(self.sid))
            self.close.setVisible(False)
            line.addWidget(self.close)
            line.addWidget(Dot(C["faint"] if r["level"] == "running" else C[tone],
                               hollow=r["level"] in ("running", "waiting")))       # hollow: something still runs
            outer.addLayout(line)
            self.detail = QtWidgets.QWidget()
            box = QtWidgets.QVBoxLayout(self.detail)
            box.setContentsMargins(px(4), 0, 0, px(2))
            box.setSpacing(px(2))
            meta = text(f'<span style="color:{C[tone] if r["level"] != "running" else C["sub"]}">{word}</span>　'
                        f'{ago(r["since"], now)}' + (f"　分支 {html.escape(r['branch'])}" if r["branch"] else ""), "faint")
            meta.setTextFormat(Qt.RichText)
            box.addWidget(meta)
            for body, tone_, job_id in session_lines(r):
                body = html.escape(body)
                if job_id:
                    body = f'<a href="{log_url(job_id)}" style="color:{C[tone_]}">{body}</a>'
                w = text(f'<span style="color:{C[tone_]}">{body}</span>', "faint", wrap=True)
                w.setTextFormat(Qt.RichText)
                w.setOpenExternalLinks(True)
                box.addWidget(w)
            self.detail.setVisible(expanded)
            outer.addWidget(self.detail)
            self.setCursor(Qt.PointingHandCursor)
            self.setToolTip(f"{word}，{ago(r['since'], now)}" + (f"（{ASKS.get(r['asks'], r['asks'])}）" if r["asks"] else "")
                            + ("\n點一下打開 Claude app 裡的這個對話" if r.get("open") else "\n點一下展開或收起（終端機的 session，app 裡沒有）")
                            + "\n▸ 展開細節；滑鼠停著時，左邊它派的工作會亮框")
            self.set_lit(False)

        def flip(self):
            self.detail.setVisible(not self.detail.isVisible())
            self.more.setText("▾" if self.detail.isVisible() else "▸")
            self.toggled.emit(self.sid, self.detail.isVisible())

        def mousePressEvent(self, e):
            if e.button() != Qt.LeftButton:
                return
            if self.url:        # into the conversation in the Claude desktop app
                QtGui.QDesktopServices.openUrl(QtCore.QUrl(self.url))
            else:               # a terminal session: the app has no link to it
                self.flip()

        def set_ring(self, ring):
            if self.property("ring") != ring:
                self.setProperty("ring", ring)
                self.style().unpolish(self)
                self.style().polish(self)

        def set_lit(self, on):
            self.lit = on
            self.set_ring("lit" if on else "")

        def pulse(self, phase):
            """The blinking outline of a line that waits for the owner (yellow) or is done (blue), until it is seen."""
            if not self.lit:
                self.set_ring(self.blink if (self.blink and phase and self.ack not in SEEN) else "")

        def enterEvent(self, _e):
            SEEN.add(self.ack)          # hovering counts as seen: the outline stops until the session's next event
            self.close.setVisible(True)
            self.hovered.emit(self.sid)

        def leaveEvent(self, _e):
            self.close.setVisible(False)
            self.hovered.emit("")

    class Window(QtWidgets.QWidget):
        request = QtCore.pyqtSignal()

        def __init__(self):
            super().__init__()
            self.setWindowTitle(TITLE[0])
            self.data = None
            self.levels = None          # session id -> level at the last read, for the desktop notices
            self.hot = None             # parts too hot at the last read
            self.stuck = None           # jobs held back by the machine at the last read
            self.web_board = None       # the phone page's view, when the config turns the page on
            self.popups = {}            # session id -> its floating card, while the board is not in front
            self.cards = []
            self.expanded = set()       # sessions whose details the owner opened, kept across reads
            self.phase = False
            self.blinker = QtCore.QTimer(self)
            self.blinker.timeout.connect(self.blink)
            self.blinker.start(BLINK_MS)
            self.settings = settings
            self.keep_in_tray = self.settings.value("keep_in_tray", False, type=bool)
            root = QtWidgets.QVBoxLayout(self)
            root.setContentsMargins(22, 16, 22, 20)
            root.setSpacing(16)
            root.addLayout(self.top_bar())
            self.pages = QtWidgets.QStackedWidget()
            root.addWidget(self.pages, 1)
            self.pages.addWidget(self.overview())
            self.tables = {"schedule": Table(), "jobs": Table(), "branches": Table(0), "prs": Table(1), "lines": Table(2)}
            for keys in (("schedule", "jobs"), ("branches", "prs"), ("lines",)):
                self.pages.addWidget(self.detail_page(keys))
            self.small = SmallBar()
            self.small.opened.connect(self.show_full)
            self.build_tray()
            keys = [("Ctrl+M", self.show_small), ("F5", self.request.emit), ("Ctrl+Q", self.quit),
                    ("Ctrl+=", lambda: self.zoom(+1)), ("Ctrl++", lambda: self.zoom(+1)), ("Ctrl+-", lambda: self.zoom(-1)),
                    ("Ctrl+0", lambda: self.zoom(0))]
            keys += [(f"Ctrl+{i + 1}", lambda i=i: self.go(i)) for i in range(4)]
            for key, slot in keys:
                QtWidgets.QShortcut(QtGui.QKeySequence(key), self, slot)
            self.resize(1440, 940)
            if not a.snapshot_png:
                self.go(self.settings.value("page", 0, type=int))
                if self.settings.value("geometry"):
                    self.restoreGeometry(self.settings.value("geometry"))
                if self.settings.value("small_pos"):
                    self.small.move(self.settings.value("small_pos"))

        # ---- structure
        def top_bar(self):
            bar = QtWidgets.QHBoxLayout()
            bar.setSpacing(6)
            bar.addWidget(text(TITLE[0], "brand"))
            bar.addSpacing(18)
            self.tabs = QtWidgets.QButtonGroup(self)
            for i, name in enumerate(("總覽", "工作", "分支與 PR", "工作線")):
                b = QtWidgets.QPushButton(name)
                b.setObjectName("tab")
                b.setCheckable(True)
                b.setCursor(Qt.PointingHandCursor)
                b.setChecked(i == 0)
                self.tabs.addButton(b, i)
                bar.addWidget(b)
            self.tabs.idClicked.connect(self.go)
            bar.addStretch(1)
            self.fresh = text(name="faint")
            self.drive_timer = QtCore.QTimer(self)
            self.drive_timer.setSingleShot(True)
            self.drive_timer.timeout.connect(self.request.emit)
            self.clock = text(name="clock")
            more = QtWidgets.QToolButton()
            more.setObjectName("more")
            more.setText("⋯")
            more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
            menu = QtWidgets.QMenu(more)
            menu.addAction("放大文字　Ctrl +", lambda: self.zoom(+1))
            menu.addAction("縮小文字　Ctrl −", lambda: self.zoom(-1))
            menu.addAction("文字大小復原　Ctrl 0", lambda: self.zoom(0))
            menu.addSeparator()
            menu.addAction("小型置頂模式　Ctrl+M", self.show_small)
            menu.addAction("立即更新　F5", self.request.emit)
            keep = menu.addAction("關閉視窗時留在系統列")
            keep.setCheckable(True)
            keep.setChecked(self.keep_in_tray)
            keep.toggled.connect(self.set_keep)
            menu.addSeparator()
            menu.addAction("結束　Ctrl+Q", self.quit)
            more.setMenu(menu)
            for w in (self.fresh, self.clock, more):
                bar.addSpacing(10)
                bar.addWidget(w)
            return bar

        def overview(self):
            page = QtWidgets.QWidget()
            rows = QtWidgets.QVBoxLayout(page)
            rows.setContentsMargins(0, 0, 0, 0)
            rows.setSpacing(16)
            self.headline = text(name="headline", wrap=True)
            rows.addWidget(self.headline)
            cols = QtWidgets.QHBoxLayout()
            cols.setSpacing(16)
            rows.addLayout(cols, 1)
            left = QtWidgets.QVBoxLayout()
            left.setSpacing(16)
            self.hero = Hero()
            self.hero.hovered.connect(self.light)
            left.addWidget(self.hero)
            frame, box = card()
            head = QtWidgets.QHBoxLayout()
            head.addWidget(text("接下來", "caps"))
            head.addStretch(1)
            self.queue_note = text(name="faint")
            head.addWidget(self.queue_note)
            box.addLayout(head)
            self.departures = Departures()
            self.departures.opened.connect(lambda job_id: QtGui.QDesktopServices.openUrl(QtCore.QUrl(log_url(job_id))))
            self.departures.hovered.connect(self.light)
            scroll = QtWidgets.QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(self.departures)
            box.addWidget(scroll, 1)
            left.addWidget(frame, 2)
            reading_frame, box = card()
            self.reading = QtWidgets.QVBoxLayout()
            self.reading.setSpacing(px(3))
            holder = QtWidgets.QWidget()
            holder.setLayout(self.reading)
            scroll = QtWidgets.QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(holder)
            box.addWidget(scroll, 1)
            left.addWidget(reading_frame, 3)
            cols.addLayout(left, 5)

            right = QtWidgets.QVBoxLayout()
            right.setSpacing(16)
            frame, box = card()
            box.addWidget(text("需要你處理", "caps"))
            self.chips = QtWidgets.QHBoxLayout()
            self.chips.setSpacing(8)
            box.addLayout(self.chips)
            holder = QtWidgets.QWidget()
            self.needs = QtWidgets.QVBoxLayout(holder)
            self.needs.setContentsMargins(0, 4, 6, 0)
            self.needs.setSpacing(px(2))
            self.needs_scroll = QtWidgets.QScrollArea()          # about six lines high; more lines scroll
            self.needs_scroll.setWidgetResizable(True)
            self.needs_scroll.setWidget(holder)
            box.addWidget(self.needs_scroll)
            right.addWidget(frame)
            frame, box = card()
            box.addWidget(text("今天", "caps"))
            self.stats = QtWidgets.QGridLayout()
            self.stats.setHorizontalSpacing(18)
            self.stats.setVerticalSpacing(12)
            box.addLayout(self.stats)
            right.addWidget(frame)
            frame, box = card()
            head = QtWidgets.QHBoxLayout()
            head.addWidget(text("GPU 跑道　每天忙碌時數", "caps"))
            head.addStretch(1)
            self.bars_note = text(name="faint")
            head.addWidget(self.bars_note)
            box.addLayout(head)
            self.bars = Bars()
            box.addWidget(self.bars, 1)
            right.addWidget(frame, 1)                            # the room 需要你處理 no longer takes
            cols.addLayout(right, 4)
            return page

        def detail_page(self, keys):
            titles = {"schedule": "排程", "jobs": "最近 40 個工作", "branches": "還沒進 main 的分支", "prs": "開啟中的 PR",
                      "lines": "各工作線（取自 STATUS）"}
            page = QtWidgets.QWidget()
            cols = QtWidgets.QHBoxLayout(page)
            cols.setContentsMargins(0, 0, 0, 0)
            cols.setSpacing(16)
            for key in keys:
                frame, box = card()
                box.addWidget(text(titles[key], "caps"))
                box.addWidget(self.tables[key], 1)
                cols.addWidget(frame, 1)
            return page

        def build_tray(self):
            self.tray = QtWidgets.QSystemTrayIcon(self.icon("idle"), self)
            menu = QtWidgets.QMenu()
            menu.addAction("顯示看板", self.show_full)
            menu.addAction("小型置頂模式", self.show_small)
            menu.addAction("立即更新", self.request.emit)
            menu.addSeparator()
            menu.addAction("結束", self.quit)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(lambda why: self.show_full() if why == QtWidgets.QSystemTrayIcon.Trigger else None)
            self.setWindowIcon(self.icon("idle"))
            if QtWidgets.QSystemTrayIcon.isSystemTrayAvailable() and not a.snapshot_png:
                self.tray.show()

        def icon(self, kind):
            """A dot: grey when idle, amber while a job runs, red when a job failed in the last day."""
            pix = QtGui.QPixmap(64, 64)
            pix.fill(Qt.transparent)
            p = QtGui.QPainter(pix)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setBrush(QtGui.QColor({"idle": C["sub"], "running": C["amber"], "failed": C["bad"], "attention": C["warn"]}[kind]))
            p.setPen(Qt.NoPen)
            p.drawEllipse(8, 8, 48, 48)
            if kind == "attention":                 # a session waits for the owner: a hollow centre, unlike a running job
                p.setBrush(QtGui.QColor(C["bg"]))
                p.drawEllipse(22, 22, 20, 20)
            p.end()
            return QtGui.QIcon(pix)

        def show_reading(self, f, now):
            """Today's Scholar Inbox papers, then the week's big AI and robotics news; each title opens its page."""
            clear(self.reading)

            def link_row(title, url, note, tip):
                row = QtWidgets.QHBoxLayout()
                row.setSpacing(px(10))
                t = Elided(title)
                t.setCursor(Qt.PointingHandCursor)
                t.setToolTip(f"{title}\n{tip}" if tip else title)
                t.mousePressEvent = lambda _e, u=url: QtGui.QDesktopServices.openUrl(QtCore.QUrl(u))
                row.addWidget(t, 1)
                row.addWidget(text(note, "faint"))
                self.reading.addLayout(row)

            head = QtWidgets.QHBoxLayout()
            head.addWidget(text("論文　Scholar Inbox", "caps"))
            head.addStretch(1)
            self.reading.addLayout(head)
            errors = f.get("errors") or {}
            if not f.get("scholar"):
                self.reading.addWidget(text("還沒設定 API key：在 Scholar Inbox 的 Settings → API & MCP Access 建立，"
                                            f"存成 {feeds.KEY_FILE}（一行，chmod 600）", "faint", wrap=True))
            for paper in f.get("papers") or []:
                rel = f"相關 {paper['relevance']}" if paper.get("relevance") is not None else ""
                link_row(paper["title"], paper["url"], "　".join(x for x in (paper.get("venue"), rel) if x),
                         paper.get("date", ""))
            if f.get("scholar") and not f.get("papers"):
                self.reading.addWidget(text("讀不到今天的推薦" + (f"（{errors['Scholar Inbox']}）"
                                                               if "Scholar Inbox" in errors else ""), "faint"))
            self.reading.addSpacing(px(10))
            head = QtWidgets.QHBoxLayout()
            head.addWidget(text("新聞", "caps"))
            head.addStretch(1)
            if f.get("fetched"):
                head.addWidget(text(f"{ago(f['fetched'], now)}更新" + (f"　{len(errors)} 個來源沒讀到" if errors else ""),
                                    "faint"))
            self.reading.addLayout(head)
            for n in f.get("news") or []:
                day = datetime.fromtimestamp(n["at"]).strftime("%m-%d") if n.get("at") else ""
                link_row(n["title"], n["url"], f"{n['source']}　{day}", "")
            if not f.get("news"):
                self.reading.addWidget(text("這一週沒有抓到大新聞" if f.get("fetched") else "第一次抓取中…", "faint"))
            self.reading.addStretch(1)

        def float_up(self, r, summary, body):
            old = self.popups.pop(r["id"], None)
            if old:
                old.close()
            card_ = Popup(r, summary, body, self.show_full)
            card_.closed.connect(lambda sid: self.popups.pop(sid, None) is not None and self.stack())
            self.popups[r["id"]] = card_
            self.stack()
            card_.show()

        def sink(self, sessions):
            """A floating card leaves once its session has moved on (answered, a new turn, dismissed)."""
            now_level = {r["id"]: r["level"] for r in sessions}
            for sid, card_ in list(self.popups.items()):
                if now_level.get(sid) != card_.level:
                    card_.close()

        def stack(self):
            area = QtWidgets.QApplication.primaryScreen().availableGeometry()
            y = area.top() + px(16)
            for card_ in self.popups.values():
                card_.adjustSize()
                card_.move(area.right() - card_.width() - px(16), y)
                y += card_.height() + px(10)

        def changeEvent(self, e):
            if e.type() == QtCore.QEvent.ActivationChange and self.isActiveWindow():
                for card_ in list(self.popups.values()):       # the owner is at the board: the lines say it all
                    card_.close()
            super().changeEvent(e)

        # ---- behaviour
        def blink(self):
            self.phase = not self.phase
            for c in self.cards:
                c.pulse(self.phase)

        def light(self, sid):
            """Outline everything that belongs to one session: its card, its running job, its queued jobs."""
            jobs = {r["id"] for r in (self.data or {}).get("schedule", []) if sid and r.get("session") == sid}
            for c in self.cards:
                c.set_lit(bool(sid) and c.sid == sid)
            self.hero.set_lit(bool(sid) and self.hero.session == sid)
            self.departures.set_lit(jobs)

        def dismiss(self, sid):
            sn.dismiss(sn.AGENT_STATE, sid, time.time())
            for c in self.cards:
                if c.sid == sid:
                    c.hide()
            self.light("")
            self.request.emit()

        def notify(self, urgency, summary, body):
            cmd = os.environ.get("BOARD_NOTIFY", "notify-send")
            if not cmd or a.snapshot_png:
                return
            try:
                subprocess.Popen([*cmd.split(), f"--app-name={TITLE[0]}", f"--urgency={urgency}",
                                  "--icon=utilities-system-monitor", summary, body],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass

        def go(self, index):
            index = max(0, min(self.pages.count() - 1, index))
            self.pages.setCurrentIndex(index)
            self.tabs.button(index).setChecked(True)
            self.settings.setValue("page", index)

        def zoom(self, step):
            """Text size up, down, or back to normal; everything on the board follows, and it is remembered."""
            near = min(range(len(ZOOM_STEPS)), key=lambda i: abs(ZOOM_STEPS[i] - ZOOM[0]))
            ZOOM[0] = 1.0 if step == 0 else ZOOM_STEPS[max(0, min(len(ZOOM_STEPS) - 1, near + step))]
            self.settings.setValue("zoom", ZOOM[0])
            QtWidgets.QApplication.instance().setStyleSheet(build_qss())
            if self.data:
                self.on_data(self.data)

        def set_keep(self, on):
            self.keep_in_tray = on
            self.settings.setValue("keep_in_tray", on)

        def show_full(self):
            self.small.hide()
            self.show()
            self.raise_()
            self.activateWindow()

        def show_small(self):
            self.hide()
            self.small.show()

        def toggle(self):
            """The shortcut (app.py --toggle): hide the board when it is in front, else bring it to the front. A
            window that is open but behind others is shown again, since GNOME lets a newly shown window take focus
            but may refuse to raise one that is already mapped."""
            if self.isVisible() and self.isActiveWindow() and not self.isMinimized():
                self.hide()
                return
            if self.isVisible():
                self.hide()
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
            self.show_full()

        def on_command(self, server):
            sock = server.nextPendingConnection()
            if sock is None:
                return
            sock.waitForReadyRead(500)
            word = bytes(sock.readAll()).decode(errors="replace").strip()
            sock.disconnectFromServer()
            self.toggle() if word == "toggle" else self.show_full()

        def save(self):
            self.settings.setValue("geometry", self.saveGeometry())
            self.settings.setValue("small_pos", self.small.pos())

        def quit(self):
            self.save()
            self.tray.hide()
            self.small.hide()
            QtWidgets.QApplication.quit()

        def closeEvent(self, event):
            """Closing the window ends the app, unless the owner chose to keep it in the tray."""
            if self.keep_in_tray and self.tray.isVisible():
                self.save()
                self.hide()
                event.ignore()
            else:
                event.accept()
                self.quit()

        # ---- data
        def on_data(self, data):
            self.data = data
            now = time.time()
            self.headline.setText(headline(data, now))
            self.hero.show_data(data, now)
            rows = departures(data)
            self.departures.show_rows(rows)
            self.queue_note.setText(queue_line(data, now))
            clear(self.chips)
            for word, n, tone in attention_counts(data):
                pill = Pill()
                pill.set(f"{word} {n}", tone)
                self.chips.addWidget(pill)
            self.chips.addStretch(1)
            clear(self.needs)
            self.cards = []
            sessions = data.get("sessions", [])
            many = data["summary"][0].get("projects", 1) > 1
            for r in sessions:
                c = SessionRow(r, now, many, r["id"] in self.expanded)
                c.hovered.connect(self.light)
                c.toggled.connect(lambda sid, on: self.expanded.add(sid) if on else self.expanded.discard(sid))
                c.dismissed.connect(self.dismiss)
                self.cards.append(c)
                self.needs.addWidget(c)
            for line in reversed(stuck_lines(data)):
                w = text(f"● {line}", wrap=True)
                w.setStyleSheet(f"color: {C['bad']}; font-weight: 700; padding-left: {px(10)}px;")
                self.needs.insertWidget(0, w)
            for line in hot_lines(data):
                w = text(f"● {line}")
                w.setStyleSheet(f"color: {C['bad']}; font-weight: 700; padding-left: {px(10)}px;")
                self.needs.insertWidget(0, w)
            if not sessions:
                self.needs.addWidget(text("目前沒有 session 需要你處理。", "sub"))
            self.needs.addStretch(1)
            row_h = self.cards[0].sizeHint().height() if self.cards else px(43)
            self.needs_scroll.setFixedHeight(NEEDS_ROWS * row_h + (NEEDS_ROWS - 1) * px(2) + 6)
            self.show_reading(data.get("feeds") or {}, now)
            clear(self.stats)
            for i, (name, value, bad) in enumerate(tiles(data)):
                cell = QtWidgets.QVBoxLayout()
                cell.setSpacing(0)
                number = text("—" if value is None else value, "num")
                number.setToolTip({"STATUS 未收進": "有結果已經 commit，但 STATUS 頁還沒寫進去的 commit 數",
                                   "未推送的分支": "超過一天還沒推上 GitHub 的分支數",
                                   f"{data['summary'][0].get('disk_name') or 'DATA'} 用量 %":
                                       "設定裡那顆磁碟已使用的比例；85 % 以上會變紅",
                                   "GPU 可用 G": "現在 GPU 還空著的記憶體",
                                   "GPU 溫度 °C": f"GPU 現在的溫度；連續 30 秒在 {sn.GPU_HOT_C} °C 以上，"
                                                  "或驅動回報它因過熱自動降速時，變紅並通知"}.get(name, name))
                if bad:
                    number.setStyleSheet(f"color: {C['bad']}")
                cell.addWidget(number)
                cell.addWidget(text(name, "faint"))
                self.stats.addLayout(cell, i // 4, i % 4)
            usage = data["usage"]
            self.bars.show_rows(usage)
            if usage:
                mean = sum(float(r["heavy_hours"] or 0) for r in usage) / len(usage)
                self.bars_note.setText(f"今天 {usage[-1]['heavy_hours']} 小時　{len(usage)} 天平均 {mean:.1f} 小時")
            for key, (headers, table_rows, row_tones) in tables(data).items():
                self.tables[key].show_rows(headers, table_rows, row_tones)
            front = self.isActiveWindow() or self.small.isActiveWindow()
            for sid, urgency, summary, body in session_notices(self.levels, sessions):
                self.notify(urgency, summary, body)
                if not front and not a.snapshot_png:
                    self.float_up(next(r for r in sessions if r["id"] == sid), summary, body)
            self.sink(sessions)
            self.levels = {r["id"]: r["level"] for r in sessions}
            if self.web_board is not None:
                self.web_board.set(phone_view(data, now))
            jam, self.stuck = stuck_notices(self.stuck, data)
            for urgency, summary, body in jam:
                self.notify(urgency, summary, body)
            heat, self.hot = hot_notices(self.hot, data)
            for urgency, summary, body in heat:
                self.notify(urgency, summary, body)
            s = data["summary"][0]
            kind = ("attention" if s.get("sessions_attention") else "running" if s["running"]
                    else "failed" if s["failed_24h"] else "idle")
            self.tray.setIcon(self.icon(kind))
            self.setWindowIcon(self.icon(kind))
            self.tick()

        def on_waiting(self, drive):
            self.fresh.setText(f"等 {drive} 磁碟掛上…")
            self.fresh.setStyleSheet(f"color: {C['faint']}")
            self.drive_timer.start(DRIVE_POLL_MS)

        def on_error(self, message):
            self.fresh.setText(f"讀取失敗：{message}")
            self.fresh.setStyleSheet(f"color: {C['bad']}")

        def tick(self):
            self.clock.setText(time.strftime("%H:%M"))
            if not self.data:
                return
            now = time.time()
            age = int(now - self.data["_ts"])
            stale = age > STALE_SECONDS
            self.fresh.setText("資料沒有在更新" if stale else "剛剛更新" if age < 10 else f"{age} 秒前更新")
            self.fresh.setStyleSheet(f"color: {C['bad'] if stale else C['faint']}")
            self.hero.show_data(self.data, now)
            self.small.show_data(self.data, now)
            self.tray.setToolTip(TITLE[0] + "\n" + headline(self.data, now))

    window = Window()
    thread = QtCore.QThread()
    fetcher = Fetcher()
    fetcher.moveToThread(thread)
    window.request.connect(fetcher.fetch)
    fetcher.fetched.connect(window.on_data)
    fetcher.failed.connect(window.on_error)
    fetcher.waiting.connect(window.on_waiting)
    thread.start()

    if a.snapshot_png:                      # draw once without a display, for a check of the layout
        fetcher.fetch()
        window.show()
        app.processEvents()
        window.phase = False
        window.blink()                      # the blinking outlines in their lit phase
        window.grab().save(a.snapshot_png)
        window.small.show()
        app.processEvents()
        window.small.grab().save(a.snapshot_png.replace(".png", "-small.png"))
        if window.data and window.data.get("sessions"):           # and once with the first session lit, as on hover
            window.expanded.add(window.data["sessions"][0]["id"])      # its details open, as after a click
            window.on_data(window.data)
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)   # the old rows, now
            window.light(window.data["sessions"][0]["id"])
            app.processEvents()
            window.grab().save(a.snapshot_png.replace(".png", "-lit.png"))
            first = window.data["sessions"][0]
            pop = Popup(first, LEVEL[first["level"]][0], first["title"], window.show_full)
            pop.adjustSize()
            pop.show()
            app.processEvents()
            pop.grab().save(a.snapshot_png.replace(".png", "-popup.png"))
        thread.quit()
        thread.wait()
        return 0

    signal.signal(signal.SIGINT, lambda *_: window.quit())      # Ctrl+C in the terminal ends it too
    (sn.AGENT_STATE / "sessions").mkdir(parents=True, exist_ok=True)
    soon = QtCore.QTimer()                                       # a session's hook wrote: read again within a second
    soon.setSingleShot(True)
    soon.setInterval(700)
    soon.timeout.connect(window.request.emit)
    watcher = QtCore.QFileSystemWatcher([str(sn.AGENT_STATE / "sessions")])
    watcher.directoryChanged.connect(lambda _p: soon.start())
    refresh = QtCore.QTimer()
    refresh.timeout.connect(window.request.emit)
    refresh.start(REFRESH_SECONDS * 1000)
    second = QtCore.QTimer()
    second.timeout.connect(window.tick)                          # also lets Python see the signal
    second.start(1000)
    site = a.cfg.get("web") or {}
    if site.get("host"):                                         # the phone page, on the one address named
        start_web(window, site)
    QtNetwork.QLocalServer.removeServer(channel)                 # a stale socket left by a crash
    server = QtNetwork.QLocalServer()
    server.newConnection.connect(lambda: window.on_command(server))
    server.listen(channel)
    window.request.emit()
    window.show_small() if a.small else window.show()
    code = app.exec_()
    thread.quit()
    thread.wait()
    return code


WEB_RETRY_SECONDS = 30


def start_web(window, site: dict, attempt: int = 1) -> None:
    """Serve the phone page; while its address is not there yet (at login Argus can start before Tailscale has its
    address, owner 2026-12-11), try again every WEB_RETRY_SECONDS. Each outcome goes to the log (journalctl)."""
    from PyQt5 import QtCore
    host, port = site["host"], site.get("port", 8780)
    board = web.Board()
    try:
        web.serve(board, host, port)
    except ValueError as exc:                                    # an every-interface host: never retried
        print(f"phone page not started: {exc}", flush=True)
        return
    except OSError as exc:
        if attempt == 1 or attempt % 20 == 0:
            print(f"phone page not started yet ({exc}); trying again every {WEB_RETRY_SECONDS} s", flush=True)
        QtCore.QTimer.singleShot(WEB_RETRY_SECONDS * 1000, lambda: start_web(window, site, attempt + 1))
        return
    if window.data:
        board.set(phone_view(window.data, time.time()))
    window.web_board = board
    print(f"phone page: http://{host}:{port}/" + (f" (after {attempt} tries)" if attempt > 1 else ""), flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", type=Path, help=f"config file (default: {sn.CONFIG_PATH})")
    ap.add_argument("--small", action="store_true", help="start as the small always-on-top bar")
    ap.add_argument("--toggle", action="store_true",
                    help="bring the running board to the front, or hide it if it is in front (for a shortcut)")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--autostart", action="store_true", help="with --install: also start at login")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--snapshot-png", help="draw the window once into this PNG and exit (QT_QPA_PLATFORM=offscreen)")
    a = ap.parse_args(argv)
    a.cfg = sn.load_config(a.config)
    TITLE[0] = a.cfg["title"]
    a.jobq_dir = Path(a.cfg["jobq_dir"])
    if a.uninstall:
        return uninstall()
    if a.install:
        return install(a.autostart)
    return run_app(a)


if __name__ == "__main__":
    sys.exit(main())
