"""Draw the README's screenshots from made-up data, so no real session, job or path ever reaches a picture.

    python3 docs/screenshots/make.py

Builds a throwaway home (sessions, a queue, a news cache, a config) in a temporary folder, draws the board with
app.py --snapshot-png, and the phone page with headless Chrome if it is installed. Writes into docs/screenshots/.
Temperatures and GPU memory are this machine's own numbers; nothing else is.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NOW = time.time()

SESSIONS = [  # id, title, state, minutes ago, what it asks
    ("a1", "Fix the flaky login test", "needs_you", 2, "Bash"),
    ("b2", "Train the grasp policy, round 3", "done", 6, ""),
    ("c3", "Benchmark the new tokenizer", "done", 14, ""),
    ("d4", "Refactor the data loader", "running", 1, ""),
    ("e5", "Write the release notes", "running", 4, ""),
]
JOBS = [  # id, name, state, lane, started (min ago), ended (min ago), expected minutes, session
    ("101", "eval-baseline", "done", "heavy", 190, 150, 40, "b2"),
    ("102", "train-policy-r3", "done", "heavy", 150, 70, 80, "b2"),
    ("103", "eval-policy-r3", "running", "heavy", 38, None, 60, "c3"),
    ("104", "tokenizer-bench-large", "queued", "heavy", None, None, 35, "c3"),
    ("105", "tokenizer-bench-xl", "queued", "heavy", None, None, 50, "c3"),
    ("106", "render-video", "done", "fast", 30, 22, 8, "e5"),
]
NEWS = [("A new open humanoid foundation model is released", "Lab blog"),
        ("World models reach real-time on a single GPU", "Robotics weekly"),
        ("An open VLA tops a manipulation benchmark", "Hacker News 812")]
PAPERS = [("Diffusion policies with test-time search", "arxiv"), ("Tactile pretraining for bimanual insertion", "CoRL"),
          ("Scaling teleoperation data with simulation", "arxiv")]


def build(home: Path) -> dict:
    state = home / ".local/state/argus/sessions"
    state.mkdir(parents=True)
    work = home / "code/demo"
    work.mkdir(parents=True)
    for sid, title, st, ago, asks in SESSIONS:
        transcript = home / f"{sid}.jsonl"
        transcript.write_text(json.dumps({"type": "custom-title", "customTitle": title}) + "\n"
                              + json.dumps({"type": "user", "cwd": str(work)}) + "\n")
        at = NOW - ago * 60
        (state / f"{sid}.json").write_text(json.dumps({"session_id": sid, "state": st, "since": at, "at": at,
                                                       "cwd": str(work), "transcript": str(transcript),
                                                       "asks": asks, "turn_started": at - 600}))
    q = home / "jobq"
    (q / "jobs").mkdir(parents=True)
    (q / "logs").mkdir()
    for jid, name, st, lane, started, ended, expect, sid in JOBS:
        job = {"id": jid, "name": name, "kind": "shell", "lane": lane, "prio": 0, "state": st, "expect_min": expect,
               "session": sid, "cwd": str(work), "after": [],
               "started": NOW - started * 60 if started else None, "ended": NOW - ended * 60 if ended else None}
        (q / "jobs" / f"{jid}.json").write_text(json.dumps(job))
    cache = home / ".cache/argus"
    cache.mkdir(parents=True)
    (cache / "feeds.json").write_text(json.dumps({
        "fetched": NOW, "errors": [], "scholar": True, "papers_ok": True,
        "news": [{"title": t, "url": "https://example.com", "source": s, "at": NOW} for t, s in NEWS],
        "papers": [{"title": t, "url": "https://example.com", "venue": v, "date": "", "relevance": 80}
                   for t, v in PAPERS]}))
    cfg = home / ".config/argus/config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"title": "Argus", "jobq_dir": str(q), "mount": "/",
                               "projects": [{"name": "demo", "path": str(work)}]}))
    return {**os.environ, "HOME": str(home), "ARGUS_STATE": str(home / ".local/state/argus"),
            "ARGUS_CACHE": str(cache), "ARGUS_CONFIG": str(cfg), "BOARD_OFFLINE": "1",
            "QT_QPA_PLATFORM": "offscreen"}


def phone(env: dict, out: Path) -> None:
    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    if not chrome:
        print("no Chrome: the phone picture is skipped")
        return
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    code = f"""
import sys, time, pathlib
sys.path.insert(0, {str(ROOT)!r})
import snapshot as sn, feeds, web, app
cfg = sn.load_config(None)
d = sn.snapshot(cfg["projects"], pathlib.Path(cfg["jobq_dir"]), cfg["mount"], time.time())
d["feeds"] = feeds.cached()
b = web.Board(); b.set(app.phone_view(d, time.time())); web.serve(b, "127.0.0.1", {port})
time.sleep(40)
"""
    server = subprocess.Popen([sys.executable, "-c", code], env=env)
    try:
        time.sleep(4)
        subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--window-size=390,1370",
                        "--virtual-time-budget=4000", f"--user-data-dir={env['HOME']}/chrome",
                        f"--screenshot={out}", f"http://127.0.0.1:{port}/"], env=env, capture_output=True, timeout=60)
    finally:
        server.terminate()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="argus-demo-") as tmp:
        env = build(Path(tmp))
        board = Path(tmp) / "board.png"
        subprocess.run([sys.executable, str(ROOT / "app.py"), "--snapshot-png", str(board)], env=env, check=True,
                       capture_output=True)
        for src, dst in (("board.png", "board.png"), ("board-lit.png", "board-session-open.png"),
                         ("board-popup.png", "floating-card.png")):
            if (Path(tmp) / src).exists():
                shutil.copy(Path(tmp) / src, HERE / dst)
        phone(env, HERE / "phone.png")
    print("written:", ", ".join(sorted(p.name for p in HERE.glob("*.png"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
