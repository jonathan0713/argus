# Argus

[繁體中文](README.zh-TW.md)

Argus is a small desktop dashboard for one Linux workstation where several AI coding agents (Claude Code sessions) and
a job queue share the GPU. In one window it shows:

- which agent sessions need you, and which have finished;
- what the queue is running now, when that job should end, and what runs next;
- jobs the machine is holding back (waiting too long on GPU or RAM, or failing for lack of memory);
- hot hardware (GPU, CPU, SSD);
- a short reading list: your Scholar Inbox paper digest and the week's big AI and robotics news.

Argus only reads. It never starts, stops or changes a job or a session.

The name comes from Argus Panoptes, the hundred-eyed watchman of Greek myth.

> **Status: a personal tool, opened as is.** The interface is in Traditional Chinese. It was built around one job
> queue, jobq (not published), and works without it: see [Without jobq](#without-jobq).

## What you see

**Sessions.** Each recent Claude Code session gets one line with a coloured dot, like a sidebar entry:

| Dot | Meaning |
|---|---|
| solid yellow | waiting for you: a permission, a question or a plan to approve |
| solid blue | its turn is done and nothing it started still runs: time to reply |
| hollow blue ring | it has replied, but jobs or background tasks it started still run |
| hollow grey ring | working |

- Click a line to open that conversation in the Claude desktop app.
- ▸ shows the session's jobs, failures and unpushed branch.
- × hides the session until its next event.
- Hovering a session outlines its jobs, and hovering a job outlines its session.
- Yellow and blue lines blink until you hover them.
- When Argus is not the active window, a small card floats at the top right over other windows. It does not take
  the keyboard.

**Queue.** The running job is drawn like a flight: start time, expected end, a marker for progress, and on time or
late. The queue below it is a departures list.

**Alerts.** Red lines at the top, plus a desktop notice that stays on screen:

- **Stuck job.** The next job of an idle lane has waited 10 minutes or more on RAM, GPU memory, the GPU lock or the
  data drive. Or a job failed for lack of memory (a resource preflight, CUDA out of memory, the memory cap) and
  blocks the jobs after it. The line says why, for how long, what it blocks and which processes hold the GPU. It
  clears when the job starts, is cancelled or retried, or when the blocked step is queued again.
- **Temperature.** Any of these, seen on two reads in a row:
  - the GPU at or above 83 °C, or slowing itself down for heat;
  - the CPU within 5 °C of its critical temperature;
  - an SSD past its warning temperature.

**Reading.** The latest Scholar Inbox digest, through its user API, and big AI and robotics news. The news comes
from lab blogs, robotics outlets and Hacker News stories with 300 or more points that announce a release. It is
fetched at most once an hour.

**On the phone.** An optional read-only web page with the same content. See [Phone page](#phone-page).

## Requirements

- Linux with a desktop. It is tested on Ubuntu 22.04 with GNOME on X11.
- The system Python 3 with PyQt5 (`python3-pyqt5` on Debian and Ubuntu).
- [Claude Code](https://claude.com/claude-code), for the session panel. The Claude desktop app is needed for the
  click-to-open links.
- Optional:
  - `nvidia-smi`, for GPU memory and temperature;
  - `git` and `gh`, for branches and pull requests;
  - [Tailscale](https://tailscale.com), for the phone page.
- Nothing else: no package is installed, and no account is needed apart from the optional Scholar Inbox key.

## Install

```bash
git clone https://github.com/jonathan0713/argus.git
cd argus
mkdir -p ~/.config/argus
cp config.example.json ~/.config/argus/config.json   # then edit it
python3 hooks/install.py            # shows the Claude Code hooks it would add
python3 hooks/install.py --apply    # backs up ~/.claude/settings.json and adds them
/usr/bin/python3 app.py             # run
/usr/bin/python3 app.py --install --autostart   # app-menu entry, desktop icon, start at login
```

The hook (`hooks/agent_event.py`) writes each session's state to `~/.local/state/argus/sessions/`. It prints nothing,
so it adds nothing to the model's context and costs no tokens. It always exits 0 and takes about 20 ms.
`python3 hooks/install.py --remove` takes the hooks out again, and `app.py --uninstall` removes the launchers.

### A keyboard shortcut

`app.py --toggle` brings the running board to the front, or hides it if it is already in front. On GNOME, this binds
it to Ctrl+Alt+A:

```bash
P=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/argus/
S=org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:$P
gsettings set $S name Argus
gsettings set $S command "/usr/bin/python3 $PWD/app.py --toggle"
gsettings set $S binding '<Primary><Alt>a'
gsettings set org.gnome.settings-daemon.plugins.media-keys custom-keybindings "['$P']"   # replaces the list
```

The last line replaces your list of custom shortcuts. If you already have some, add `$P` to the existing list
instead.

## Without jobq

Argus was written next to two helper modules of its author's, `jobq.py` (a job queue) and `kb.py` (git and STATUS
helpers). When `tools_dir` points at them, Argus uses them; otherwise it uses its own smaller versions in
`fallback.py`:

| Panel | With jobq and kb | Without them |
|---|---|---|
| Sessions, alerts for temperature, reading, phone page | full | full |
| Branches and pull requests | full | full; squash-merged branches may show as unmerged |
| Queue | jobq's schedule, with estimates from past runs | empty without a queue directory; a directory in jobq's format gets a simpler schedule from declared minutes |
| Stuck-job alerts | full | only with a queue directory in jobq's format |
| STATUS pages | read | not read |

A queue directory in jobq's format holds `jobs/<id>.json` (fields such as `id`, `name`, `state`, `lane`,
`started`, `ended`, `expect_min`, `after`, `wait_reason`) and `logs/<id>.log`.

## Config

The config lives at `~/.config/argus/config.json`; set `$ARGUS_CONFIG` to use another path.
`config.example.json` is the template.

| Key | What |
|---|---|
| `title` | The name shown in the window, the tray and the launcher. |
| `jobq_dir` | Optional: jobq's queue directory. |
| `tools_dir` | Optional: the directory that holds `jobq/jobq.py` and `kb/kb.py`. |
| `mount` | The drive whose use is shown (default `/`). |
| `projects` | A list of `{"name", "path", "status"}`. Each project's branches and open pull requests are shown. With `"status": true`, its `docs/STATUS.md` is also read. |
| `web` | Optional: `{"host", "port"}` for the phone page. |

The Scholar Inbox key goes in `~/.config/argus/scholar_inbox_key` (one line, `chmod 600`) or in
`$SCHOLAR_INBOX_API_KEY`. It is sent to `api.scholar-inbox.com` only. Without a key, the paper list stays empty.

## Phone page

With `"web": {"host": "<this machine's Tailscale address>", "port": 8780}` in the config, the running board serves a
read-only page at `http://<host>:8780/` that refreshes every 15 seconds.

- It listens on that one address only. A host meaning every interface (`0.0.0.0`, `::` or empty) is refused, so the
  page is reached only from your own devices on the same tailnet, not from the LAN or the internet.
- It has no actions, no file paths and no conversation links.
- If the address is not there yet at start (for example, Argus started before Tailscale at login), it retries every
  30 seconds.

On the phone, install Tailscale, sign in to the same account, open the address and add it to the home screen.

## Keys and options

| Key or option | What it does |
|---|---|
| Ctrl + / Ctrl − / Ctrl 0 | text size (remembered) |
| Ctrl+1 … Ctrl+4 | switch pages |
| Ctrl+M | a one-line always-on-top bar |
| F5 / Ctrl+Q | read again now / quit |
| `--small` | start as the one-line bar |
| `--snapshot-png <file>` | draw the window once into a PNG and exit (use with `QT_QPA_PLATFORM=offscreen`) |
| `BOARD_NOTIFY=` | turn desktop notices off |
| `snapshot.py --out <file>` | write the board's data as JSON |

## How it works

```
Claude Code hooks ──> ~/.local/state/argus/sessions/*.json ──┐
session transcripts (background tasks) ──────────────────────┤
jobq job files ──────────────────────────────────────────────┼─> snapshot.py ─> app.py (window, tray, notices)
git / gh, docs/STATUS.md ────────────────────────────────────┤                    └─> web.py (phone page)
nvidia-smi, /sys/class/hwmon, /proc, df ─────────────────────┤
Scholar Inbox API, RSS feeds, Hacker News (hourly) ──────────┘   feeds.py, cached in ~/.cache/argus/
```

- Argus reads everything every 30 seconds in a background thread, and within a second of a hook writing. Branches
  and pull requests are read every 5 minutes.
- It keeps no database. Apart from its window settings and the news cache, the only file it writes is
  `dismissed.json`, the list of hidden sessions.
- Clicking a session opens `claude://code/continue?session=local_…`. Argus finds the desktop app's id for the session
  in `~/.config/Claude/claude-code-sessions`. A terminal session has no such link, so a click opens its details
  instead.

## Tests

```bash
python3 -m pytest -q
```

The tests need no GPU, no network and no jobq.

## To do

- An English interface.
- Other desktops than GNOME on X11 (the floating card and the tray are untested elsewhere).

## License

No license has been chosen yet.
