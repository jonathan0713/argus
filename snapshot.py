#!/usr/bin/env python3
"""Workbench board snapshot: one JSON file with what the owner's board shows.

Everything here is read from the places that already hold it: jobq's job files, git and GitHub for each project in
the config, a project's docs/STATUS.zh-TW.md when the config says it keeps one, df and nvidia-smi. Read-only; needs
no GPU. The config (see config.example.json) is `$WORKBENCH_BOARD_CONFIG`, else
~/.config/workbench-board/config.json.

    python3 snapshot.py --out /path/snapshot.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

CONFIG_PATH = Path(os.environ.get("WORKBENCH_BOARD_CONFIG",
                                  Path.home() / ".config" / "workbench-board" / "config.json"))
DEFAULTS = {"title": "工作站看板", "tools_dir": "", "jobq_dir": "/media/you/DATA/jobq",
            "mount": "/media/you/DATA", "projects": []}

jobq = kb = None   # jobq.py and kb.py, loaded from the config's tools_dir (they live with the jobq queue's checkout)


def load_config(path: Path | None = None) -> dict:
    """The config with defaults filled in. Projects: [{"name", "path", "status": bool}], paths made absolute."""
    path = Path(path or CONFIG_PATH)
    cfg = dict(DEFAULTS)
    if path.exists():
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    cfg["projects"] = [{"name": p.get("name") or Path(p["path"]).name, "path": Path(p["path"]).expanduser(),
                        "status": bool(p.get("status"))} for p in cfg["projects"]]
    load_tools(cfg["tools_dir"])
    return cfg


def load_tools(tools_dir: str | Path) -> None:
    """Import jobq and kb from <tools_dir>/jobq and <tools_dir>/kb (once)."""
    global jobq, kb
    if jobq is not None or not tools_dir:
        return
    for sub in ("kb", "jobq"):
        sys.path.insert(0, str(Path(tools_dir).expanduser() / sub))
    import jobq as _jobq  # noqa: E402
    import kb as _kb  # noqa: E402
    jobq, kb = _jobq, _kb


STATUS_ZH = "docs/STATUS.zh-TW.md"
JOBS_SHOWN = 40
USAGE_DAYS = 14


def run(*cmd: str, cwd: Path | None = None) -> str:
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def stamp(ts: float | None) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else ""


# ---------------------------------------------------------------- jobq

def load_jobs(qdir: Path) -> list[dict]:
    jobs = []
    for path in (qdir / "jobs").glob("*.json"):
        try:
            jobs.append(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
    return sorted(jobs, key=lambda j: int(j["id"]))


def job_rows(jobs: list[dict], now: float) -> list[dict]:
    rows = []
    for j in reversed(jobs[-JOBS_SHOWN:]):
        end = j.get("ended") or (now if j["state"] == "running" else None)
        minutes = round((end - j["started"]) / 60) if j.get("started") and end else None
        rows.append({"id": j["id"], "name": j["name"], "state": j["state"], "lane": j["lane"],
                     "started": stamp(j.get("started")), "minutes": minutes, "reason": j.get("reason") or "",
                     "after": ",".join(j.get("after") or [])})
    return rows


def schedule_rows(jobs: list[dict], now: float) -> list[dict]:
    """What is running and queued, in the order it should run: expected start and end (clock times, "" when there
    is no honest estimate), the minutes assumed and where they come from. jobq's own schedule, not a second one."""
    plan = jobq.schedule(jobs, now)
    rows = []
    for j in jobs:
        e = plan.get(j["id"])
        if not e:
            continue
        rows.append({"id": j["id"], "name": j["name"], "state": j["state"], "lane": j["lane"],
                     "progress": f"{e['progress'][0]}/{e['progress'][1]}" if e["progress"] else "",
                     "start": stamp(e["start"]), "end": stamp(e["end"]),
                     "minutes": round(e["minutes"]) if e["minutes"] is not None else None, "basis": e["basis"],
                     "_order": (e["start"] is None, e["start"] or 0, int(j["id"]))})
    rows.sort(key=lambda r: r.pop("_order"))
    return rows


def usage_rows(jobs: list[dict], now: float, days: int = USAGE_DAYS) -> list[dict]:
    """Per local day: hours the heavy lane was busy (a job's time is split at midnight), jobs ended, jobs failed."""
    today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for back in range(days - 1, -1, -1):
        start = today - timedelta(days=back)
        lo, hi = start.timestamp(), (start + timedelta(days=1)).timestamp()
        busy, ended, failed = 0.0, 0, 0
        for j in jobs:
            if j.get("lane") != "heavy" or not j.get("started"):
                continue
            end = j.get("ended") or (now if j["state"] == "running" else j["started"])
            busy += max(0.0, min(end, hi) - max(j["started"], lo))
            if j.get("ended") and lo <= j["ended"] < hi:
                ended += 1
                failed += j["state"] == "failed"
        out.append({"day": start.strftime("%Y-%m-%d"), "heavy_hours": round(busy / 3600, 1), "jobs": ended,
                    "failed": failed})
    return out


# ---------------------------------------------------------------- git and GitHub

def pr_rows(root: Path, now: float) -> list[dict]:
    if os.environ.get("BOARD_OFFLINE"):          # tests, and a machine without a network
        return []
    raw = run("gh", "pr", "list", "--state", "open", "--limit", "50", "--json",
              "number,title,headRefName,createdAt,isDraft,url", cwd=root)
    try:
        prs = json.loads(raw or "[]")
    except ValueError:
        prs = []
    rows = []
    for p in prs:
        created = datetime.fromisoformat(p["createdAt"].replace("Z", "+00:00")).timestamp()
        rows.append({"number": p["number"], "title": p["title"], "branch": p["headRefName"],
                     "age_days": round((now - created) / 86400, 1), "draft": bool(p["isDraft"]), "url": p["url"]})
    return sorted(rows, key=lambda r: -r["age_days"])


def branch_table(root: Path, prs: list[dict]) -> list[dict]:
    base, rows = kb.branch_rows(root)
    to_push, to_merge = kb.unintegrated(root, base, rows)
    flag = {label.split("  ")[0]: "push" for label in to_push} | {label.split("  ")[0]: "merge" for label in to_merge}
    pr_of = {p["branch"]: p["number"] for p in prs}
    out = []
    for r in rows:
        if r["in_base"] and r["branch"] != "main":
            continue  # merged: nothing left to integrate
        out.append({"branch": r["branch"], "last": kb.day(r["ts"]), "ahead": r["ahead"], "state": kb.branch_state(r),
                    "flag": flag.get(r["branch"], ""), "pr": pr_of.get(r["branch"]), "worktree": r["wt_label"]})
    return out


# ---------------------------------------------------------------- STATUS

def status_lines(text: str) -> list[dict]:
    """The rows of STATUS's lines-of-work table (zh-TW page): line, owner, state."""
    for table in kb.md_tables(text):
        if table["section"].endswith("各工作線一覽") and len(table["header"]) >= 3:
            return [{"line": kb.strip_md(c[0]), "owner": kb.strip_md(c[1]), "state": kb.short(kb.strip_md(c[2]), 260)}
                    for _, c in table["rows"] if len(c) >= 3]
    return []


def status_decisions(text: str) -> list[dict]:
    """The numbered items under STATUS's decisions-waiting heading (zh-TW page)."""
    m = re.search(r"^## 等待 owner 決定的事項\s*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    items = re.findall(r"^(\d+)\.\s+(.*)$", m.group(1), re.M) if m else []
    return [{"n": int(n), "text": kb.short(kb.strip_md(body), 240)} for n, body in items]


# ---------------------------------------------------------------- the machine

def disk(mount: str) -> dict:
    try:
        st = os.statvfs(mount)
    except OSError:
        return {}
    total, free = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
    return {"data_used_gb": round((total - free) / 2**30), "data_total_gb": round(total / 2**30),
            "data_pct": round(100 * (total - free) / total)}


def gpu_free_gb() -> float | None:
    out = run("nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits").split()
    return round(int(out[0]) / 1024, 1) if out and out[0].isdigit() else None


def ram_free_gb() -> float | None:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return round(int(line.split()[1]) / 2**20, 1)
    return None


# ---------------------------------------------------------------- what needs the owner

def attention_rows(jobs: list[dict], prs: list[dict], branches: list[dict], decisions: list[dict],
                   now: float) -> list[dict]:
    rows = []
    for j in reversed(jobs):
        if j["state"] == "failed" and now - (j.get("ended") or 0) < 86400:
            rows.append({"kind": "failed_job", "what": f"jobq {j['id']} {j['name']}", "detail": j.get("reason") or "",
                         "url": ""})
    for p in prs:
        if p["age_days"] > 2 and not p["draft"]:
            rows.append({"kind": "stale_pr", "what": f"#{p['number']} {p['title']}",
                         "detail": f"{p['age_days']:.0f} d", "url": p["url"], "project": p.get("project", "")})
    for b in branches:
        if b["flag"] == "push":
            rows.append({"kind": "unpushed", "what": b["branch"], "detail": f"{b['ahead']} commits", "url": "",
                         "project": b.get("project", "")})
    for d in decisions:
        rows.append({"kind": "decision", "what": d["text"], "detail": "", "url": "", "project": d.get("project", "")})
    return rows


def snapshot(projects: list[dict] | Path, qdir: Path, mount: str, now: float, slow: dict | None = None) -> dict:
    """`projects` as load_config gives them (a bare path means one project that keeps a STATUS). `slow` carries the
    branch and PR rows of an earlier snapshot, for a caller that refreshes every minute and asks git and GitHub less
    often."""
    if isinstance(projects, Path):
        projects = [{"name": projects.name, "path": projects, "status": True}]
    jobs = load_jobs(qdir)
    if slow:
        prs, branches = slow["prs"], slow["branches"]
    else:
        prs, branches = [], []
        for p in projects:
            if not (p["path"] / ".git").exists():
                continue
            mine = [r | {"project": p["name"]} for r in pr_rows(p["path"], now)]
            prs += mine
            branches += [r | {"project": p["name"]} for r in branch_table(p["path"], mine)]
    decisions, lines, as_of, pending = [], [], "", 0
    for p in projects:
        if not p["status"]:
            continue
        zh = p["path"] / STATUS_ZH
        text = zh.read_text(encoding="utf-8") if zh.exists() else ""
        decisions += [d | {"project": p["name"]} for d in status_decisions(text)]
        lines += [r | {"project": p["name"]} for r in status_lines(text)]
        en = (p["path"] / kb.STATUS_PATH).read_text(encoding="utf-8") if (p["path"] / kb.STATUS_PATH).exists() else ""
        m = re.search(r"As of (\d{4}-\d{2}-\d{2})", en)
        as_of = as_of or (m.group(1) if m else "")
        pending += len(kb.status_pending(p["path"])[1])
    day_ago = now - 86400
    recent = [j for j in jobs if (j.get("ended") or 0) > day_ago]
    usage = usage_rows(jobs, now)
    os.environ.setdefault("JOBQ_DIR", str(qdir))      # jobq reads its logs for progress lines
    plan = schedule_rows(jobs, now)
    heavy = [r for r in plan if r["lane"] == "heavy"]
    summary = {
        "snapshot_at": stamp(now),
        "running": sum(j["state"] == "running" for j in jobs),
        "queued": sum(j["state"] == "queued" for j in jobs),
        "failed_24h": sum(j["state"] == "failed" for j in recent),
        "done_24h": sum(j["state"] == "done" for j in recent),
        "heavy_hours_today": usage[-1]["heavy_hours"],
        "queue_ends": max((r["end"] for r in heavy), default="") if heavy and all(r["end"] for r in heavy) else "",
        "no_estimate": sum(not r["end"] for r in plan),
        "unpushed_branches": sum(b["flag"] == "push" for b in branches),
        "open_prs": len(prs),
        "stale_prs": sum(p["age_days"] > 2 and not p["draft"] for p in prs),
        "status_as_of": as_of,
        "status_pending": pending,
        "status_kept": any(p["status"] for p in projects),
        "projects": len(projects),
        "decisions": len(decisions),
        "gpu_free_gb": gpu_free_gb(),
        "ram_free_gb": ram_free_gb(),
        "away": (Path.home() / ".claude" / "away").exists(),
        **disk(mount),
    }
    return {"summary": [summary], "schedule": plan, "jobs": job_rows(jobs, now), "usage": usage, "branches": branches, "prs": prs,
            "lines": lines, "attention": attention_rows(jobs, prs, branches, decisions, now)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True, help="where to write the JSON")
    ap.add_argument("--config", type=Path, help=f"config file (default: {CONFIG_PATH})")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    data = snapshot(cfg["projects"], Path(cfg["jobq_dir"]), cfg["mount"], time.time())
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    s = data["summary"][0]
    print(f"{out}: {len(data['jobs'])} jobs, {len(data['branches'])} branches, {len(data['prs'])} PRs "
          f"in {s['projects']} projects, {len(data['attention'])} items needing the owner; "
          f"queue {s['running']} running / {s['queued']} queued")
    return 0


if __name__ == "__main__":
    sys.exit(main())
