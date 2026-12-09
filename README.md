# Workbench board (工作站看板)

A desktop app (PyQt5) that shows, for this workstation: what jobq runs now and when it ends, what comes next, and
what needs the owner, across the projects listed in the config. It only reads: no job is started, stopped or changed
from it. It came out of the lab repo (`scripts/board/`, history kept) on 2026-12-09 so it can serve every project.

## Run and install

```bash
/usr/bin/python3 app.py                          # run it
/usr/bin/python3 app.py --install --autostart    # launcher in the app menu, on the desktop, and at login
/usr/bin/python3 app.py --uninstall
```

`--install` also removes the old lab board's launchers (`lab-board.desktop`). On its first start the app copies the
old board's settings (text size, last page, window place). It needs the system Python (PyQt5 comes with it); no
package is installed.

## Config

`~/.config/workbench-board/config.json` (or `$WORKBENCH_BOARD_CONFIG`); `config.example.json` is the template.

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
