#!/usr/bin/env python3
"""Add (or remove) the board's session hook in ~/.claude/settings.json, next to the hooks already there.

    python3 hooks/install.py            # show what would change, change nothing
    python3 hooks/install.py --apply    # back up settings.json, then add the entries
    python3 hooks/install.py --remove   # back up, then take the board's entries out again

Each entry is its own matcher group, so the owner's existing hooks are left exactly as they are. Running it twice
adds nothing the second time.
"""
from __future__ import annotations

import argparse
import difflib
import json
import shutil
import sys
import time
from pathlib import Path

SETTINGS = Path.home() / ".claude" / "settings.json"
COMMAND = f"python3 {Path(__file__).resolve().parent / 'agent_event.py'}"
EVENTS = {                       # event -> matcher (None: the event takes no matcher)
    "SessionStart": None, "UserPromptSubmit": None, "PermissionRequest": "*", "Notification": None,
    "Stop": None, "SessionEnd": None, "PreToolUse": "AskUserQuestion|ExitPlanMode", "PostToolUse": "*",
}


def ours(group: dict) -> bool:
    """This hook, at this path or at a path the repo had before (it moved from workbench-board to argus)."""
    return any(str(h.get("command", "")).startswith("python3 ") and str(h.get("command", "")).endswith("/hooks/agent_event.py")
               for h in group.get("hooks", []))


def updated(settings: dict, remove: bool) -> dict:
    out = json.loads(json.dumps(settings))
    hooks = out.setdefault("hooks", {})
    for event, matcher in EVENTS.items():
        groups = [g for g in hooks.get(event, []) if not ours(g)]
        if not remove:
            group = {"hooks": [{"type": "command", "command": COMMAND, "timeout": 5}]}
            if matcher is not None:
                group = {"matcher": matcher, **group}
            groups.append(group)
        if groups:
            hooks[event] = groups
        else:
            hooks.pop(event, None)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--settings", type=Path, default=SETTINGS)
    a = ap.parse_args(argv)
    before_text = a.settings.read_text(encoding="utf-8") if a.settings.exists() else "{}"
    before = json.loads(before_text)
    after = updated(before, a.remove)
    old = json.dumps(before, ensure_ascii=False, indent=2).splitlines()
    new = json.dumps(after, ensure_ascii=False, indent=2).splitlines()
    diff = list(difflib.unified_diff(old, new, str(a.settings), str(a.settings), lineterm="", n=2))
    if not diff:
        print("nothing to change")
        return 0
    print("\n".join(diff))
    if not (a.apply or a.remove):
        print("\n(preview only; run with --apply to write it)")
        return 0
    backup = a.settings.with_name(f"settings.json.bak-argus-{time.strftime('%Y%m%d-%H%M%S')}")
    if a.settings.exists():
        shutil.copy2(a.settings, backup)
        print(f"\nbacked up to {backup}")
    a.settings.parent.mkdir(parents=True, exist_ok=True)          # a machine where Claude Code has no settings yet
    a.settings.write_text(json.dumps(after, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {a.settings}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
