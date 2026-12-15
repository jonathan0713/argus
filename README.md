# Argus

Named after Argus Panoptes, the hundred-eyed watchman of Greek myth: it watches every session and job and calls
the owner when one needs them.

A desktop app (PyQt5) that shows, for this workstation: what jobq runs now and when it ends, what comes next, and
what needs the owner, across the projects listed in the config. It only reads: no job is started, stopped or changed
from it. It came out of the lab repo (`scripts/board/`, history kept) on 2026-12-09 so it can serve every project.

## Run and install

```bash
/usr/bin/python3 app.py                          # run it
/usr/bin/python3 app.py --install --autostart    # launcher in the app menu, on the desktop, and at login
/usr/bin/python3 app.py --uninstall
```

A shortcut brings the board to the front or hides it: `app.py --toggle` tells the running board (through a local
socket; starting the app again from the menu brings it forward the same way). On GNOME the owner's is Ctrl+Alt+A:

```
P=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/argus/
S=org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:$P
gsettings set $S name Argus
gsettings set $S command "/usr/bin/python3 $PWD/app.py --toggle"
gsettings set $S binding '<Primary><Alt>a'
gsettings set org.gnome.settings-daemon.plugins.media-keys custom-keybindings "['$P']"   # adds to an empty list
```

`--install` also removes the old lab board's launchers (`lab-board.desktop`, `workbench-board.desktop`). On its first start the app copies the
old board's settings (text size, last page, window place). It needs the system Python (PyQt5 comes with it); no
package is installed.

## Config

`~/.config/argus/config.json` (or `$ARGUS_CONFIG`; `~/.config/workbench-board/config.json` is still read if the new one is missing); `config.example.json` is the template.

| Key | What |
|---|---|
| `title` | The name in the window, the tray and the launcher. |
| `tools_dir` | Where `jobq/` and `kb/` live (today the lab checkout's `scripts/`; jobq is machine-wide). |
| `jobq_dir` | jobq's queue directory. |
| `mount` | The data drive whose use the board shows. |
| `projects` | `[{"name", "path", "status"}]`: each project's branches and open PRs are shown; `"status": true` also reads its `docs/STATUS.md` and `docs/STATUS.zh-TW.md` (lines of work, decisions waiting for the owner). |

Add or remove a project by editing the config; the app picks it up at its next start.

## What it reads

Every 30 seconds in a background thread (branches and PRs every 5 minutes): jobq's job files, git and `gh` for each
project, STATUS for projects that keep one, `df`, `nvidia-smi`, `/proc/meminfo`. The board keeps no registry of its
own. `snapshot.py --out <file>` writes the same data as JSON.

## On the phone

With `"web": {"host": "<this machine's Tailscale address>", "port": 8780}` in the config, the running board also
serves a read-only page (`web.py`, `web/index.html`) at `http://<host>:8780/`: the headline, alerts, sessions, the
running and next jobs, today's numbers, papers and news, refreshed every 15 seconds. It binds that one address only
(every-interface hosts are refused), so it is reached from the owner's devices on the same tailnet and not from the
LAN or the internet; it has no actions and carries no paths or conversation links. On the phone: install Tailscale,
sign in to the same account, open the address, and add it to the home screen.

## Agent sessions

`hooks/agent_event.py` is a Claude Code hook that writes where each session stands to
`~/.local/state/argus/sessions/<id>.json` (running, needs_you, done, idle, ended). It prints nothing, so nothing
reaches the model's context, always exits 0, and takes about 20 ms. `python3 hooks/install.py` shows the entries it
would add to `~/.claude/settings.json`; `--apply` backs the file up and adds them as separate matcher groups beside the
owner's hooks; `--remove` takes them out again.

In 需要你處理 each recent session is one line, waiting ones first, like a sidebar entry: its title and a dot, yellow
when it waits for the owner (a permission, a question, a plan), blue when its turn is done and nothing it started still runs (time to reply), a hollow blue ring when
its turn has an answer but its jobq jobs or background tasks still run (read from the transcript: a launch, then a
`<task-notification>` naming it; none after 12 hours counts as gone), a hollow grey ring while it runs. A failed job does not colour the line or bring a dismissed session back (owner, 2026-12-09: the agent usually
fixes it itself). A click on the line opens that conversation in the Claude desktop app (`claude://code/continue?session=local_…`;
the app's own id comes from its records in `~/.config/Claude/claude-code-sessions`; a terminal session has no link
and the click opens its details instead). ▸ opens a few lines below it with its running and queued jobs (jobq's `session` field says
who queued what), its failures (a click opens the log) and its branch when the branch is over a day unpushed.
Hovering a line outlines its jobs on the left, and hovering a job outlines its session. × stops following a session (`dismissed.json` in the same folder, the one thing the board
writes); the next event in that session brings it back. Reading (`feeds.py`, under 接下來): the latest Scholar Inbox digest through its documented user API (the key from
Settings → API & MCP Access goes in `~/.config/argus/scholar_inbox_key`, one line, chmod 600, or
`$SCHOLAR_INBOX_API_KEY`; it is sent to api.scholar-inbox.com only), and the week's big AI and robotics news: lab
blogs (NVIDIA, DeepMind, OpenAI, Hugging Face) and robotics outlets (The Robot Report, IEEE Spectrum) when a title
names something big (GR00T, world models, humanoids, model releases...), and Hacker News stories over 300 points that
announce a release. Fetched at most hourly into `~/.cache/argus/feeds.json`; a source that fails keeps its last items.

Stuck jobs: the next job of an idle jobq lane that has waited 10 minutes or more on RAM, GPU memory, the GPU lock or
the mount, or a job that failed for lack of memory (the training's resource preflight, CUDA out of memory, the memory
cap) in the last 12 hours while jobs after it are blocked, is a red line at the top of 需要你處理 that says why, for
how long, what it blocks and which processes hold the GPU; the headline opens with 排程卡住 and one critical desktop
notice (it stays on screen) is sent per job.

Temperatures (nvidia-smi and /sys/class/hwmon): the GPU at or past 83 °C, the CPU package within 5 °C of its
critical temperature, or an SSD past its own warning temperature, at every read for 25 seconds (two reads, so one
blip never counts), puts a red line at the top of 需要你處理, opens the headline with 溫度警報 and sends one
critical desktop notice. So does a GPU that slowed itself down for heat since the read before (the driver's
thermal-slowdown counters). The GPU is not held to nvidia-smi's tlimit margin: on the RTX 5070 Ti it swings
12-21 °C at one steady temperature. When a session starts waiting for the owner or finishes while the board is not the active window, a card also
floats at the top right of the screen over every window, without taking the keyboard: a click opens the conversation
(or the board), × closes it, and it leaves by itself once the session moves on or the board comes to the front. A yellow or blue line blinks its outline until the owner hovers it; the session's next event makes it blink
again. Failed jobs and branches that belong to no session are not listed here (owner, 2026-12-09: 其他 went
unread); the 工作 and 分支與 PR pages and the tiles still show them.

The app reads again within a second when a hook writes, and sends a desktop notice when a session starts waiting for
the owner, or finishes a turn that ran at least 3 minutes (`BOARD_NOTIFY=` turns notices off). Failed jobs are not
announced here: jobq already does.

## The look

Airport conventions, the way Flighty treats a flight: the running job is a route from its start to its expected end
with a marker as far along as the job is, and a status word (準時, 已超時, 沒有估計); the queue is a departures list; one
accent colour for times, green and red for status only. Large type by default, a text size the owner sets (Ctrl +,
Ctrl -, Ctrl 0, remembered); Ctrl+1 to Ctrl+4 switch pages; Ctrl+M gives one always-on-top line. The tray icon is grey
when idle, amber while a job runs, red after a failure in the last day. Closing the window ends the app unless
"關閉視窗時留在系統列" is on in the ⋯ menu.

To check a layout change without a display:
`QT_QPA_PLATFORM=offscreen /usr/bin/python3 app.py --snapshot-png /path/board.png`.

## Tests

`python3 -m pytest -q` (no GPU, no network: the app test sets `BOARD_OFFLINE=1`).

The claude.ai phone artifact the lab board once fed is retired (owner, 2026-11-30); nothing here uploads anything.
