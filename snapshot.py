#!/usr/bin/env python3
"""Project board snapshot: one JSON file with what the owner's dashboard shows.

The dashboard (a claude.ai artifact, readable on a phone) cannot read this workstation, so a Claude session runs this
script and uploads its output; see README.md beside it. Everything here is read from the places that already hold it:
jobq's job files, git and GitHub, docs/STATUS.zh-TW.md, df and nvidia-smi. Read-only; needs no GPU.

    python3 scripts/board/snapshot.py --out /path/snapshot.json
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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kb"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "jobq"))
import jobq  # noqa: E402
import kb  # noqa: E402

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
                         "detail": f"{p['age_days']:.0f} d", "url": p["url"]})
    for b in branches:
        if b["flag"] == "push":
            rows.append({"kind": "unpushed", "what": b["branch"], "detail": f"{b['ahead']} commits", "url": ""})
    for d in decisions:
        rows.append({"kind": "decision", "what": d["text"], "detail": "", "url": ""})
    return rows


def snapshot(root: Path, qdir: Path, mount: str, now: float, slow: dict | None = None) -> dict:
    """`slow` carries the branch and PR rows of an earlier snapshot, for a caller that refreshes every minute and
    asks git and GitHub less often."""
    jobs = load_jobs(qdir)
    prs = slow["prs"] if slow else pr_rows(root, now)
    branches = slow["branches"] if slow else branch_table(root, prs)
    zh = root / STATUS_ZH
    text = zh.read_text(encoding="utf-8") if zh.exists() else ""
    decisions = status_decisions(text)
    en = (root / kb.STATUS_PATH).read_text(encoding="utf-8") if (root / kb.STATUS_PATH).exists() else ""
    as_of = re.search(r"As of (\d{4}-\d{2}-\d{2})", en)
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
        "status_as_of": as_of.group(1) if as_of else "",
        "status_pending": len(kb.status_pending(root)[1]),
        "decisions": len(decisions),
        "gpu_free_gb": gpu_free_gb(),
        "ram_free_gb": ram_free_gb(),
        "away": (Path.home() / ".claude" / "away").exists(),
        **disk(mount),
    }
    return {"summary": [summary], "schedule": plan, "jobs": job_rows(jobs, now), "usage": usage, "branches": branches, "prs": prs,
            "lines": status_lines(text), "attention": attention_rows(jobs, prs, branches, decisions, now)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True, help="where to write the JSON")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]), help="checkout to read (default: this one)")
    ap.add_argument("--jobq-dir", default=os.environ.get("JOBQ_DIR", "/media/you/DATA/jobq"))
    ap.add_argument("--mount", default="/media/you/DATA")
    a = ap.parse_args(argv)
    data = snapshot(Path(a.repo), Path(a.jobq_dir), a.mount, time.time())
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    s = data["summary"][0]
    print(f"{out}: {len(data['jobs'])} jobs, {len(data['branches'])} branches, {len(data['prs'])} PRs, "
          f"{len(data['attention'])} items needing the owner; queue {s['running']} running / {s['queued']} queued")
    return 0


if __name__ == "__main__":
    sys.exit(main())
