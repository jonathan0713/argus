#!/usr/bin/env python3
"""Argus snapshot: one JSON file with what the owner's board shows.

Everything here is read from the places that already hold it: jobq's job files, git and GitHub for each project in
the config, a project's docs/STATUS.zh-TW.md when the config says it keeps one, df and nvidia-smi. Read-only; needs
no GPU. The config (see config.example.json) is `$ARGUS_CONFIG`, else
~/.config/argus/config.json (or, from before the rename, ~/.config/workbench-board/config.json).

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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fallback  # noqa: E402

_NEW_CONFIG = Path.home() / ".config" / "argus" / "config.json"
_OLD_CONFIG = Path.home() / ".config" / "workbench-board" / "config.json"
CONFIG_PATH = Path(os.environ.get("ARGUS_CONFIG") or os.environ.get("WORKBENCH_BOARD_CONFIG")
                   or (_OLD_CONFIG if _OLD_CONFIG.exists() and not _NEW_CONFIG.exists() else _NEW_CONFIG))
DEFAULTS = {"title": "Argus", "tools_dir": "", "jobq_dir": "", "mount": "/", "projects": []}

jobq = kb = None   # jobq.py and kb.py from the config's tools_dir, else fallback.py's smaller versions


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
    """Import jobq and kb from <tools_dir>/jobq and <tools_dir>/kb (once); without them, fallback.py stands in."""
    global jobq, kb
    if jobq is not None:
        return
    jobq = kb = fallback
    if not tools_dir:
        return
    for sub, name in (("jobq", "jobq"), ("kb", "kb")):
        folder = Path(tools_dir).expanduser() / sub
        if not (folder / f"{name}.py").is_file():
            continue
        sys.path.insert(0, str(folder))
        try:
            module = __import__(name)
        except Exception as exc:          # a broken copy must not take the board down
            print(f"argus: {name} from {folder} not used ({exc}); using the built-in version", file=sys.stderr)
            continue
        if name == "jobq":
            jobq = module
        else:
            kb = module


AGENT_STATE = Path(os.environ.get("ARGUS_STATE") or os.environ.get("AGENT_BOARD_STATE")
                   or Path.home() / ".local" / "state" / "argus")
TRANSCRIPTS = Path.home() / ".claude" / "projects"
SESSION_HOURS = 24          # a session shows while it had an event this recent, or while it has jobs running or queued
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
    if not str(qdir) or str(qdir) == "." or not (Path(qdir) / "jobs").is_dir():
        return []                          # no queue configured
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
                     "after": ",".join(j.get("after") or []), "session": j.get("session") or ""})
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
                     "session": j.get("session") or "",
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

def drive_ready(mount: str) -> bool:
    """False while the drive is not there yet: no mount point, or udisks made its folder (root only) but has not
    mounted it. At login that takes a few seconds, and reading in between fails with PermissionError."""
    return os.access(mount, os.R_OK | os.X_OK)


def disk(mount: str) -> dict:
    try:
        st = os.statvfs(mount)
    except OSError:
        return {}
    total, free = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
    return {"data_used_gb": round((total - free) / 2**30), "data_total_gb": round(total / 2**30),
            "data_pct": round(100 * (total - free) / total), "disk_name": Path(mount).name or "磁碟"}


def gpu_free_gb() -> float | None:
    out = run("nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits").split()
    return round(int(out[0]) / 1024, 1) if out and out[0].isdigit() else None


GPU_HOT_C = 83          # the GPU's own reading (the one on the board) at or past this is too hot
CPU_MARGIN_C = 5        # the CPU package this close to its critical temperature is too hot
HEAT_HOLD_SECONDS = 25  # past its limit this long counts as hot: two reads 30 s apart, not one blip
HWMON = Path("/sys/class/hwmon")
GPU_TEMP_QUERY = ("--query-gpu=temperature.gpu", "--format=csv,noheader,nounits")
GPU_SLOW_QUERY = ("--query-gpu=clocks_event_reasons_counters.sw_thermal_slowdown,"
                  "clocks_event_reasons_counters.hw_thermal_slowdown", "--format=csv,noheader,nounits")


def _milli(path: Path) -> float | None:
    try:
        return int(path.read_text().strip()) / 1000
    except (OSError, ValueError):
        return None


def _slow_us(line: str) -> int | None:
    """Microseconds the GPU has spent slowed down for heat since the driver loaded (software plus hardware), from
    one line of GPU_SLOW_QUERY; None when the driver does not say."""
    parts = [x.strip() for x in line.split(",")]
    return sum(int(x) for x in parts) if parts and all(x.isdigit() for x in parts) else None


def temperatures(hwmon: Path = HWMON, smi: str | None = None, slow: str | None = None) -> list[dict]:
    """GPU, CPU package and SSD temperatures, each with the limit it is held to and whether this read is past it
    (`over`): the GPU at or past GPU_HOT_C, the CPU within CPU_MARGIN_C of its critical temperature, an SSD at or past
    its own warning temperature (max). The GPU also carries `slow_us`, the driver's count of time slowed down for
    heat. Whether a part counts as hot is confirm_temps's call, over two reads.

    The GPU used to be held to nvidia-smi's tlimit (the margin left before it slows down); on the RTX 5070 Ti that
    margin is not measured on the reading the board shows and swings 12-21 °C at one steady 67 °C, so the alert fired
    on a blip and said things like "69°C, past 69°C"."""
    out = []
    smi = run("nvidia-smi", *GPU_TEMP_QUERY) if smi is None else smi
    slow = run("nvidia-smi", *GPU_SLOW_QUERY) if slow is None else slow
    counts = [_slow_us(line) for line in slow.splitlines() if line.strip()]
    for i, line in enumerate(l for l in smi.splitlines() if l.strip()):
        first = line.split(",")[0].strip()
        if not first.isdigit():
            continue
        c = int(first)
        out.append({"name": "GPU" if i == 0 else f"GPU {i}", "c": c, "limit": GPU_HOT_C, "over": c >= GPU_HOT_C,
                    "slow_us": counts[i] if i < len(counts) else None})
    ssd = 0
    for h in sorted(hwmon.glob("hwmon*")) if hwmon.is_dir() else []:
        try:
            name = (h / "name").read_text().strip()
        except OSError:
            continue
        c = _milli(h / "temp1_input")
        if c is None:
            continue
        if name in ("coretemp", "k10temp", "zenpower"):
            limit = (_milli(h / "temp1_crit") or 100) - CPU_MARGIN_C
            out.append({"name": "CPU", "c": round(c), "limit": round(limit), "over": c >= limit})
        elif name == "nvme":
            ssd += 1
            limit = _milli(h / "temp1_max")
            if limit:
                out.append({"name": f"SSD {ssd}", "c": round(c), "limit": round(limit), "over": c >= limit})
    return out


def confirm_temps(prev: list[dict] | None, temps: list[dict], now: float) -> list[dict]:
    """The reads of temperatures() tied to the read before (`prev`, as this function returned it; None on the first
    read). A part is `hot` once it has been past its limit at every read for HEAT_HOLD_SECONDS (`over_since` is when
    that run of reads began), so one read past it never counts, nor two reads a second apart. A GPU whose slowdown
    count rose since the read before carries `slowed_s`, the seconds it spent slowed down for heat in between: that
    happened over the whole interval, so it is said at once."""
    before = {t["name"]: t for t in prev or []}
    out = []
    for t in temps:
        p = before.get(t["name"], {})
        since = (p.get("over_since") or now) if t["over"] else None
        row = {**t, "over_since": since, "hot": since is not None and now - since >= HEAT_HOLD_SECONDS}
        if "slow_us" in t:
            a, b = p.get("slow_us"), t["slow_us"]
            gained = b - a if a is not None and b is not None and b > a else 0  # a driver reload restarts the count
            row["slowed"], row["slowed_s"] = gained > 0, round(gained / 1e6, 1)
        out.append(row)
    return out


STUCK_MINUTES = 10      # a job held back by the machine this long is an alert, not a wait
STUCK_HOURS = 12        # a failure for lack of memory older than this is history
RESOURCE_WAIT = re.compile(r"^(RAM:|GPU:|.* held by another run$|.* not mounted$)")
RESOURCE_FAIL = re.compile(r"resource preflight failed[^\n]*|CUDA out of memory[^\n]{0,80}|killed by memory cap")


def gpu_holders(proc: Path = Path("/proc")) -> list[dict]:
    """Who holds GPU memory now: pid, a short command, GB, and the jobq job it belongs to ("" outside jobq)."""
    out = []
    for line in run("nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits").splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        pid, cmd, unit = parts[0], "", ""
        try:
            argv = (proc / pid / "cmdline").read_bytes().split(b"\0")
            cmd = " ".join(Path(a.decode(errors="replace")).name if i == 0 else a.decode(errors="replace")
                           for i, a in enumerate(argv[:5]) if a)[:70]
            env = (proc / pid / "environ").read_bytes().split(b"\0")
            unit = next((e.decode().split("=", 1)[1] for e in env if e.startswith(b"JOBQ_UNIT=")), "")
        except OSError:
            pass
        m = re.match(r"jobq-(\d+)-", unit)
        out.append({"pid": int(pid), "cmd": cmd, "gb": round(int(parts[1]) / 1024, 1), "job": m.group(1) if m else ""})
    return sorted(out, key=lambda h: -h["gb"])


def failure_cause(qdir: Path, job: dict) -> str:
    """The resource line in a failed job's log (the training's preflight, CUDA out of memory), or ""."""
    if "memory cap" in (job.get("reason") or ""):
        return job["reason"]
    try:
        with open(qdir / "logs" / f"{job['id']}.log", "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 65536))
            tail = f.read().decode(errors="replace")
    except OSError:
        return ""
    hits = RESOURCE_FAIL.findall(tail)
    return hits[-1].strip() if hits else ""


def stuck_rows(jobs: list[dict], qdir: Path, now: float, holders=None) -> list[dict]:
    """Jobs the machine holds back (owner, 2026-12-10: a training sat 74 min behind the GPU gate, then failed its own
    preflight and blocked its evaluations until morning):
    - wait: the next job of an idle lane has waited STUCK_MINUTES or more on RAM, GPU, the GPU lock or the mount;
    - failed: a job failed for lack of memory in the last STUCK_HOURS and jobs after it are blocked by it.
    Each says why, for how long, what it blocks, and who holds the GPU when the GPU is the reason."""
    busy = {j["lane"] for j in jobs if j["state"] == "running"}
    # a blocked job counts until it is cancelled, retried, or queued again under its name (owner, 2026-12-16: a session
    # re-ran the blocked step as a new job, it finished, and the alert stayed)
    redone = {}
    for j in jobs:
        if j["state"] in ("queued", "running", "done") and str(j["id"]).isdigit():
            redone[j["name"]] = max(redone.get(j["name"], 0), int(j["id"]))
    blocked = {}
    for j in jobs:
        if (j["state"] == "blocked" and j.get("blocked_by")
                and not (str(j["id"]).isdigit() and redone.get(j["name"], 0) > int(j["id"]))):
            blocked.setdefault(j["blocked_by"], []).append(j["id"])
    out = []
    for j in jobs:
        why = j.get("wait_reason") or ""
        if (j["state"] == "queued" and j["lane"] not in busy and RESOURCE_WAIT.match(why)
                and j.get("waiting_since") and now - j["waiting_since"] >= STUCK_MINUTES * 60):
            out.append({"id": j["id"], "name": j["name"], "kind": "wait", "why": why,
                        "minutes": round((now - j["waiting_since"]) / 60), "blocks": [], "session": j.get("session", "")})
        elif (j["state"] == "failed" and j["id"] in blocked and j.get("ended")
              and now - j["ended"] < STUCK_HOURS * 3600):
            cause = failure_cause(qdir, j)
            if cause:
                out.append({"id": j["id"], "name": j["name"], "kind": "failed", "why": cause,
                            "minutes": round((now - j["ended"]) / 60), "blocks": blocked[j["id"]],
                            "session": j.get("session", "")})
    if any(r["why"].startswith("GPU") or "GPU" in r["why"] or "held by" in r["why"] for r in out):
        hold = gpu_holders() if holders is None else holders
        for r in out:
            r["holders"] = hold
    return out


def ram_free_gb() -> float | None:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return round(int(line.split()[1]) / 2**20, 1)
    return None


# ---------------------------------------------------------------- agent sessions

_facts_cache: dict[str, tuple[int, dict]] = {}
_bg_cache: dict[str, dict] = {}
BACKGROUND_HOURS = 12   # a background task with no end notice after this long is taken as gone (killed, CLI closed)
TASK_ID = re.compile(r"<task-id>([A-Za-z0-9_-]+)</task-id>")


def background_tasks(path: str | Path, now: float) -> list[str]:
    """Ids of background tasks (a Bash command run in the background, an agent launched to run on its own) that the
    session started and that have not sent their end notice yet. Read from the transcript as it grows: a launch is a
    tool result with backgroundTaskId or an async_launched agentId; an end is a <task-notification> naming the id."""
    if not path:
        return []
    path = str(path)
    try:
        size = os.path.getsize(path)
    except OSError:
        return []
    c = _bg_cache.get(path)
    if c is None or size < c["offset"]:
        c = _bg_cache[path] = {"offset": 0, "launched": {}, "ended": set()}
    if size > c["offset"]:
        with open(path, "rb") as f:
            f.seek(c["offset"])
            chunk = f.read()
        cut = chunk.rfind(b"\n") + 1            # only whole lines; the rest is read next time
        for raw in chunk[:cut].splitlines():
            if b"backgroundTaskId" not in raw and b"async_launched" not in raw and b"task-notification" not in raw:
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            r = d.get("toolUseResult")
            if isinstance(r, dict):
                tid = r.get("backgroundTaskId") or (r.get("agentId") if r.get("status") == "async_launched" else None)
                if tid:
                    c["launched"][tid] = _ts(d.get("timestamp")) or now
            if b"<task-notification>" in raw:      # a queue record, an attachment or a user message carries it
                c["ended"].update(TASK_ID.findall(raw.decode("utf-8", "replace")))
        c["offset"] += cut
    return [t for t, at in c["launched"].items()
            if t not in c["ended"] and now - at < BACKGROUND_HOURS * 3600]


def _ts(value) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def transcript_facts(path: str | Path) -> dict:
    """The session's title and its latest git branch and cwd, from the end of its transcript (cached by size)."""
    path = Path(path)
    if not path or not path.is_file():      # no transcript found: Path("") would be the current directory
        return {}
    try:
        size = path.stat().st_size
    except OSError:
        return {}
    hit = _facts_cache.get(str(path))
    if hit and hit[0] == size:
        return hit[1]
    facts: dict = {}
    with open(path, "rb") as fh:
        fh.seek(max(0, size - 512 * 1024))
        for raw in fh.read().splitlines():
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            kind = d.get("type")
            if kind == "custom-title" and d.get("customTitle"):
                facts["title"] = d["customTitle"]
            elif kind == "last-prompt" and d.get("lastPrompt"):
                facts["prompt"] = d["lastPrompt"]
            if d.get("gitBranch"):
                facts["branch"] = d["gitBranch"]
            if d.get("cwd"):
                facts["cwd"] = d["cwd"]
    _facts_cache[str(path)] = (size, facts)
    return facts


DESKTOP_SESSIONS = Path.home() / ".config" / "Claude" / "claude-code-sessions"
_desktop_cache: dict[str, tuple[float, list[str]]] = {}


def desktop_ids(root: Path = DESKTOP_SESSIONS) -> dict[str, str]:
    """CLI session id -> the Claude desktop app's own id (local_...), from the app's session records. The app opens a
    session from claude://code/continue?session=<local id>; it does not accept the CLI id. A session not started in
    the desktop app has no record and no link."""
    out: dict[str, str] = {}
    for path in root.glob("*/*/local_*.json") if root.is_dir() else []:
        try:
            mtime = path.stat().st_mtime
            hit = _desktop_cache.get(str(path))
            if not hit or hit[0] != mtime:
                d = json.loads(path.read_text(encoding="utf-8"))
                ids = [d.get("cliSessionId"), d.get("lastAssistantCliSessionId")] if not d.get("isArchived") else []
                hit = (mtime, [path.stem] + [i for i in ids if i])
                _desktop_cache[str(path)] = hit
        except (OSError, ValueError):
            continue
        for cli in hit[1][1:]:
            out[cli] = hit[1][0]
    return out


def open_url(desktop_id: str) -> str:
    return f"claude://code/continue?session={desktop_id}&source=argus" if desktop_id else ""


def find_transcript(sid: str) -> str:
    hits = list(TRANSCRIPTS.glob(f"*/{sid}.jsonl")) if TRANSCRIPTS.is_dir() else []
    return str(hits[0]) if hits else ""


def load_sessions(state_dir: Path) -> dict[str, dict]:
    out = {}
    for path in (state_dir / "sessions").glob("*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if row.get("session_id"):
            out[row["session_id"]] = row
    return out


def load_dismissed(state_dir: Path) -> dict[str, float]:
    try:
        return {k: float(v) for k, v in json.loads((state_dir / "dismissed.json").read_text()).items()}
    except (OSError, ValueError, AttributeError):
        return {}


def dismiss(state_dir: Path, sid: str, now: float) -> None:
    """The owner stops following a session until something new happens in it (a later event shows it again)."""
    marks = load_dismissed(state_dir)
    marks = {k: v for k, v in marks.items() if now - v < 30 * 86400} | {sid: now}
    state_dir.mkdir(parents=True, exist_ok=True)
    tmp = state_dir / "dismissed.json.tmp"
    tmp.write_text(json.dumps(marks))
    os.replace(tmp, state_dir / "dismissed.json")


def project_of(cwd: str, projects: list[dict]) -> str:
    """The configured project whose folder holds cwd (worktrees under .claude/worktrees count), longest match."""
    best = ""
    for p in projects:
        root = str(p["path"]).rstrip("/")
        if (cwd == root or cwd.startswith(root + "/")) and len(root) > len(best.split("\0")[0]):
            best = root + "\0" + p["name"]
    return best.split("\0")[1] if best else (Path(cwd).name if cwd else "")


LEVEL_ORDER = {"attention": 0, "done": 1, "waiting": 2, "running": 3, "idle": 4}


def session_rows(sessions: dict[str, dict], jobs: list[dict], branches: list[dict], projects: list[dict],
                 dismissed: dict[str, float], now: float, links: dict[str, str] | None = None) -> list[dict]:
    """One row per session worth showing: what state it is in (level: attention; done, only once nothing it started
    still runs; waiting, its turn ended but its jobq jobs or background tasks still run; running; idle), the jobs it
    queued that run, wait or failed, a link that opens it in the desktop app (links: CLI id -> app id), and its branch when that branch is not pushed. A failed job does not change the
    level or bring a dismissed session back (owner, 2026-12-09: the agent usually fixes it on its own); it is listed
    in the session's details. Sessions known only from jobq show while they have jobs running or queued."""
    by_session: dict[str, list[dict]] = {}
    for j in jobs:
        if j.get("session"):
            by_session.setdefault(j["session"], []).append(j)
    links = links or {}
    rows = []
    for sid in set(sessions) | set(by_session):
        st = sessions.get(sid, {})
        mine = by_session.get(sid, [])
        active = [j for j in mine if j["state"] in ("running", "queued")]
        failed = [j for j in mine if j["state"] == "failed" and now - (j.get("ended") or 0) < 86400]
        transcript = st.get("transcript") or find_transcript(sid)
        facts = transcript_facts(transcript)
        background = background_tasks(transcript, now) if st.get("state") in ("done", "running", "needs_you") else []
        cwd = st.get("cwd") or facts.get("cwd") or next((j.get("cwd") for j in mine if j.get("cwd")), "")
        project = project_of(cwd, projects)
        branch = facts.get("branch", "")
        unpushed = [b["branch"] for b in branches
                    if b["flag"] == "push" and b["branch"] == branch and b.get("project", "") == project]
        state = st.get("state", "")
        last = st.get("at") or 0
        seen = dismissed.get(sid, 0)
        if state == "needs_you":
            level = "attention"
        elif state == "done" and (active or background):
            level = "waiting"           # the turn has an answer, but jobs or background tasks still run
        elif state == "done":
            level = "done"
        elif state == "running" or active:
            level = "running"
        else:
            level = "idle"
        recent = now - last < SESSION_HOURS * 3600
        if level == "idle" and not active:
            continue
        if state == "ended" and not active:
            continue
        if not (recent or active) or (last <= seen and not active):
            continue
        rows.append({"id": sid, "title": facts.get("title") or facts.get("prompt") or sid[:8], "project": project,
                     "state": state, "level": level, "since": st.get("since") or last, "at": last,
                     "asks": st.get("asks", ""), "turn_started": st.get("turn_started"),
                     "jobs": [{"id": j["id"], "name": j["name"], "state": j["state"]} for j in active],
                     "failed": [{"id": j["id"], "name": j["name"], "reason": j.get("reason") or ""} for j in failed],
                     "branches": unpushed, "branch": branch, "cwd": cwd, "background": len(background), "open": open_url(links.get(sid, ""))})
    rows.sort(key=lambda r: (LEVEL_ORDER[r["level"]], -r["at"]))
    return rows


# ---------------------------------------------------------------- what needs the owner

def attention_rows(jobs: list[dict], prs: list[dict], branches: list[dict], decisions: list[dict],
                   now: float, claimed_branches: frozenset = frozenset()) -> list[dict]:
    """What needs the owner and belongs to no session: a failed job queued by a session, and a branch a session
    works on, are shown in that session's card (session_rows) instead."""
    rows = []
    for j in reversed(jobs):
        if j["state"] == "failed" and now - (j.get("ended") or 0) < 86400 and not j.get("session"):
            rows.append({"kind": "failed_job", "what": f"jobq {j['id']} {j['name']}", "detail": j.get("reason") or "",
                         "url": ""})
    for p in prs:
        if p["age_days"] > 2 and not p["draft"]:
            rows.append({"kind": "stale_pr", "what": f"#{p['number']} {p['title']}",
                         "detail": f"{p['age_days']:.0f} d", "url": p["url"], "project": p.get("project", "")})
    for b in branches:
        if b["flag"] == "push" and (b.get("project", ""), b["branch"]) not in claimed_branches:
            rows.append({"kind": "unpushed", "what": b["branch"], "detail": f"{b['ahead']} commits", "url": "",
                         "project": b.get("project", "")})
    for d in decisions:
        rows.append({"kind": "decision", "what": d["text"], "detail": "", "url": "", "project": d.get("project", "")})
    return rows


def snapshot(projects: list[dict] | Path, qdir: Path, mount: str, now: float, slow: dict | None = None,
             state_dir: Path = AGENT_STATE, prev_temps: list[dict] | None = None) -> dict:
    """`projects` as load_config gives them (a bare path means one project that keeps a STATUS). `slow` carries the
    branch and PR rows of an earlier snapshot, for a caller that refreshes every minute and asks git and GitHub less
    often. `prev_temps` is the last snapshot's "temps", for a caller that reads again and again: without it no part
    is hot yet (that takes two reads)."""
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
    sessions = session_rows(load_sessions(state_dir), jobs, branches, projects, load_dismissed(state_dir), now,
                           desktop_ids())
    claimed = frozenset((r["project"], b) for r in sessions for b in r["branches"])
    summary.update({f"sessions_{lv}": sum(r["level"] == lv for r in sessions) for lv in LEVEL_ORDER})
    stuck = stuck_rows(jobs, qdir, now)
    temps = confirm_temps(prev_temps, temperatures(), now)
    summary["gpu_c"] = next((t["c"] for t in temps if t["name"] == "GPU"), None)
    summary["hot"] = sum(t["hot"] or t.get("slowed", False) for t in temps)
    summary["stuck"] = len(stuck)
    return {"summary": [summary], "temps": temps, "stuck": stuck, "schedule": plan, "jobs": job_rows(jobs, now), "usage": usage, "branches": branches, "prs": prs,
            "lines": lines, "sessions": sessions,
            "attention": attention_rows(jobs, prs, branches, decisions, now, claimed)}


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
