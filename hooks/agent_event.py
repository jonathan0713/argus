#!/usr/bin/env python3
"""Claude Code hook: record where each session stands, for Argus.

Registered in ~/.claude/settings.json for SessionStart, UserPromptSubmit, PermissionRequest, Notification, Stop,
SessionEnd, PreToolUse (AskUserQuestion, ExitPlanMode) and PostToolUse (any tool). It writes one small file per
session under ~/.local/state/argus/sessions/ and nothing else: it prints nothing, so nothing reaches the
model's context, and it always exits 0, so it never blocks or changes a turn.

States: running (a turn is under way), needs_you (a permission prompt, a question, a plan to approve), done (the turn
ended and waits for the owner), idle (started, no prompt yet), ended (the session closed).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

STATE_DIR = Path(os.environ.get("ARGUS_STATE") or os.environ.get("AGENT_BOARD_STATE")
                 or Path.home() / ".local" / "state" / "argus")
ASKS = ("AskUserQuestion", "ExitPlanMode")


def new_state(ev: dict, current: str) -> str | None:
    """The state this event moves the session to, or None when it says nothing about it."""
    name = ev.get("hook_event_name", "")
    if name == "SessionStart":
        return current if current in ("running", "needs_you") else "idle"   # a resume or compaction keeps a turn
    if name == "UserPromptSubmit":
        return "running"
    if name == "PermissionRequest":
        return "needs_you"
    if name == "PreToolUse":
        return "needs_you" if ev.get("tool_name") in ASKS else None
    if name == "PostToolUse":
        # an answered prompt, or a session that was already open when the hook was installed: work goes on
        return "running" if current in ("needs_you", "done", "idle", "") else None
    if name == "Notification":
        kind = str(ev.get("notification_type") or "")
        msg = str(ev.get("message") or "").lower()
        if kind in ("permission_prompt", "elicitation_dialog") or "permission" in msg:
            return "needs_you"
        return None                                   # idle reminders and the like: Stop already said "done"
    if name == "Stop":
        return "done"
    if name == "SessionEnd":
        return "ended"
    return None


def record(ev: dict, state_dir: Path = STATE_DIR, now: float | None = None) -> dict | None:
    sid = str(ev.get("session_id") or "")
    if not sid or "/" in sid:
        return None
    now = time.time() if now is None else now
    path = state_dir / "sessions" / f"{sid}.json"
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    state = new_state(ev, old.get("state", ""))
    if state is None or (state == old.get("state") and ev.get("cwd", old.get("cwd")) == old.get("cwd")):
        return None                                   # nothing new: no write, so the board is not woken for nothing
    row = {"session_id": sid, "state": state, "since": now if state != old.get("state") else old.get("since", now),
           "at": now, "event": ev.get("hook_event_name", ""), "cwd": ev.get("cwd") or old.get("cwd", ""),
           "transcript": ev.get("transcript_path") or old.get("transcript", ""),
           "turn_started": now if state == "running" and old.get("state") != "running" else old.get("turn_started")}
    if state == "needs_you":
        row["asks"] = ev.get("tool_name") or ev.get("message") or ""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return row


def main() -> int:
    try:
        record(json.load(sys.stdin))
    except Exception:  # noqa: BLE001  a board must never break a session
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
