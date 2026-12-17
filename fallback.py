"""What Argus uses from jobq and kb, for a machine without them.

Argus reads its job queue (jobq) and git/STATUS helpers (kb) from the config's tools_dir when they are there. Without
them it uses these smaller versions: branches and pull requests still show; a queue directory in jobq's format still
shows with a simpler schedule (declared minutes only, one job at a time per lane); STATUS pages are not read.
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

STATUS_PATH = "docs/STATUS.md"
DEAD = {"failed", "cancelled", "blocked"}


# ---------------------------------------------------------------- text

def strip_md(text: str) -> str:
    """Markdown inline text as it renders: links to their text, no emphasis, code or tags."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"`([^`]*)`", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def short(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def day(ts: int | float | None) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else "????-??-??"


def md_tables(text: str) -> list[dict]:
    """Pipe tables with the heading path above each ("A > B"), header cells and (line, cells) rows."""
    lines, tables, stack, fence = text.split("\n"), [], [], False
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("```"):
            fence = not fence
        m = None if fence else re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if m:
            while stack and stack[-1][0] >= len(m.group(1)):
                stack.pop()
            stack.append((len(m.group(1)), strip_md(m.group(2))))
        if (not fence and line.lstrip().startswith("|") and i + 1 < len(lines)
                and re.match(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$", lines[i + 1])):
            table = {"line": i + 1, "section": " > ".join(t for _, t in stack), "header": cells(line), "rows": []}
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                table["rows"].append((i + 1, cells(lines[i])))
                i += 1
            tables.append(table)
            continue
        i += 1
    return tables


def cells(line: str) -> list[str]:
    body = line.strip().removeprefix("|").removesuffix("|")
    return [c.strip().replace("\0", "|") for c in body.replace("\\|", "\0").split("|")]


def status_pending(root: Path) -> tuple[str, list[dict], list[dict]]:
    """kb compares STATUS against its reports; without kb there is nothing to compare."""
    return "", [], []


# ---------------------------------------------------------------- git

def git(root: Path, *args: str) -> str:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def base_ref(root: Path) -> str:
    head = git(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD").strip()
    if head:
        return head
    for name in ("main", "master"):
        if git(root, "rev-parse", "--verify", "--quiet", name).strip():
            return name
    return "HEAD"


def branch_rows(root: Path) -> tuple[str, list[dict]]:
    """Local branches against the base: commits ahead and behind, on the remote or not, unpushed, worktree."""
    base = base_ref(root)
    worktrees, cur, main_wt = {}, {}, ""
    for line in git(root, "worktree", "list", "--porcelain").split("\n") + [""]:
        if not line:
            if cur.get("branch"):
                worktrees[cur["branch"]] = cur.get("worktree", "")
            cur = {}
        elif line.startswith("worktree "):
            cur["worktree"] = line[9:]
            main_wt = main_wt or line[9:]
        elif line.startswith("branch "):
            cur["branch"] = line[7:].replace("refs/heads/", "", 1)
    remotes = set(git(root, "for-each-ref", "--format=%(refname:short)", "refs/remotes").split())
    rows = []
    for line in git(root, "for-each-ref", "--format=%(refname:short)%1f%(committerdate:unix)", "refs/heads").split("\n"):
        if not line:
            continue
        name, ts = line.split("\x1f", 1)
        lr = git(root, "rev-list", "--left-right", "--count", f"{base}...{name}").split()
        behind, ahead = (int(lr[0]), int(lr[1])) if len(lr) == 2 else (0, 0)
        remote = f"origin/{name}" in remotes
        unpushed = int(git(root, "rev-list", "--count", f"origin/{name}..{name}").strip() or 0) if remote else None
        in_base = ahead == 0 or (ahead <= 40 and not any(
            c.startswith("+") for c in git(root, "cherry", base, name).split("\n")))
        wt = worktrees.get(name, "")
        label = "(main checkout)" if wt and wt == main_wt else (Path(wt).name if wt else "")
        rows.append({"branch": name, "ts": int(ts or 0), "ahead": ahead, "behind": behind, "remote": remote,
                     "unpushed": unpushed, "worktree": wt, "wt_label": label, "dirty": None, "in_base": in_base})
    rows.sort(key=lambda r: -r["ts"])
    return base, rows


def branch_state(r: dict) -> str:
    if r["in_base"]:
        return "merged"
    if not r["remote"]:
        return "local only"
    return f"{r['unpushed']} unpushed" if r["unpushed"] else "pushed"


def unintegrated(root: Path, base: str, rows: list[dict], push_hours: float = 24,
                 merge_hours: float = 48) -> tuple[list[str], list[str]]:
    """Branches outside the base too long: (not pushed after `push_hours`, pushed but not merged after `merge_hours`).
    Ages run from the branch's oldest commit not in the base."""
    to_push, to_merge = [], []
    for r in rows:
        if r["in_base"]:
            continue
        oldest = git(root, "log", "--reverse", "--format=%ct", f"{base}..{r['branch']}").split()
        age = (time.time() - int(oldest[0])) / 3600 if oldest else 0
        label = f"{r['branch']}  ({r['ahead']} commits)"
        if (not r["remote"] or r["unpushed"]) and age > push_hours:
            to_push.append(label)
        elif r["remote"] and not r["unpushed"] and age > merge_hours:
            to_merge.append(label)
    return to_push, to_merge


# ---------------------------------------------------------------- the queue

def schedule(jobs: list[dict], t: float) -> dict[str, dict]:
    """Expected start and end of every running or queued job, from its declared minutes (expect_min) only: lanes run
    one job at a time, in priority then id order; a job whose dependency failed waits for good."""
    by_id = {j["id"]: j for j in jobs}
    out, free = {}, {}
    for j in jobs:
        if j["state"] == "running":
            minutes = float(j["expect_min"]) if j.get("expect_min") else None
            end = j["started"] + minutes * 60 if minutes and j.get("started") else None
            if end is not None and end < t:
                end = None                                   # past its estimate: no honest end time
            out[j["id"]] = {"start": j.get("started"), "end": end, "minutes": minutes,
                            "basis": "declared" if minutes else "unknown", "progress": None}
            free[j["lane"]] = end
    queued = sorted((j for j in jobs if j["state"] == "queued"), key=lambda j: (-j.get("prio", 0), int(j["id"])))
    for j in queued:
        if any(by_id.get(d, {}).get("state") in DEAD for d in j.get("after") or []):
            out[j["id"]] = {"start": None, "end": None, "minutes": None, "basis": "waits on a failed job",
                            "progress": None}
            continue
        minutes = float(j["expect_min"]) if j.get("expect_min") else None
        lane_free = free.get(j["lane"], t)
        start = max(lane_free, t) if lane_free is not None else None
        end = start + minutes * 60 if start is not None and minutes else None
        out[j["id"]] = {"start": start, "end": end, "minutes": minutes,
                        "basis": "declared" if minutes else "unknown", "progress": None}
        free[j["lane"]] = end
    return out


if __name__ == "__main__":
    print(branch_rows(Path(os.getcwd()))[1][:3])
