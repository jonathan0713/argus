# Project board

Two views of the same snapshot (`snapshot.py`):

- **The desktop app** (owner, 2026-11-21: an app of its own, not a browser window and not inside the Claude app):
  `app.py`, PyQt5, which this machine's system Python already has. It reads the snapshot itself in a background
  thread every 30 seconds (branches and pull requests every 5 minutes), so nothing else has to run. It only reads:
  no job is started or stopped from it.
  - **Look** (owner: less utilitarian, after award-winning UI): airport conventions, the way Flighty (Apple Design
    Award 2023, Interaction) treats a flight. The running job is a route from its start time to its expected end
    with a marker as far along as the job is, and a status word (準時, 已超時, 沒有估計); the queue is a departures
    list; one accent colour for times, green and red for status only.
  - **Pages:** 總覽 (the route card, what comes next, what needs the owner, the day's numbers, GPU hours), 工作,
    分支與 PR, 工作線 (sortable tables).
  - **For a person, not an operator** (owner, 2026-11-21: bigger type, more humane): large type by default and a
    text size the owner sets (Ctrl +, Ctrl -, Ctrl 0, remembered); one plain sentence at the top that says the whole
    board; lengths as people say them (2 小時 13 分), 明天 before a time on the next day; a tooltip on every queued
    job and number; a click opens a job's log or a pull request; the idle card names the last job that finished.
    Ctrl+1 to Ctrl+4 switch pages, and the last page is remembered.
  - **Tray icon:** grey idle, amber running, red after a failure in the last day; its tooltip says what runs.
  - **Ctrl+M:** one always-on-top line; drag it, double-click to come back.
  - **Closing the window ends the app** (so does Ctrl+Q and Ctrl+C in its terminal); "關閉視窗時留在系統列" in the
    ⋯ menu keeps it in the tray instead.
  - `/usr/bin/python3 scripts/board/app.py --install [--autostart]` adds the launcher "專案看板" (app menu,
    desktop, and login with `--autostart`); `--uninstall` removes it. Install from the main checkout: the launcher
    runs the script where it was installed from.
  - Changing the layout: edit `app.py`, then draw it without a display to look at it:
    `QT_QPA_PLATFORM=offscreen /usr/bin/python3 scripts/board/app.py --snapshot-png /path/board.png`.
- **The claude.ai artifact**, for the phone: below. It only changes when a session uploads a snapshot.

## The artifact

The owner's dashboard is a claude.ai artifact (private to the owner's account), so it opens on the workstation and on a
phone: <https://claude.ai/artifact/9UKAXEjjPPSnis3xUTQ9qx>. It shows the job queue, what needs the owner (failed
jobs, PRs open over two days, branches not pushed after a day, the decisions STATUS lists), the GPU lane's busy hours
per day, the branches and PRs outside `main`, and STATUS's lines of work.

The artifact cannot read this workstation. Its numbers come from one JSON file that `snapshot.py` writes here and a
Claude session uploads, so the page is as fresh as its last upload; it prints the snapshot's time at the top.

## Refreshing it ("更新看板")

Only a Claude session can upload to the artifact. Three steps:

1. `python3 scripts/board/snapshot.py --out <scratch>/snapshot.json` (read-only, a few seconds, no GPU).
2. Upload the file as an asset of the artifact (Artifact tool: `url` above, `asset: true`, `file_path`). The result
   gives a new `/_blob/<id>`.
3. With ArtifactData `batch`, `update` the eight documents `datasets/{summary,schedule,jobs,usage,branches,prs,lines,attention}`:
   `source.url` to the new `/_blob/<id>` and `updated.at` to now (each needs its current `version` as `if_version`;
   `list` the `datasets` collection first). Then delete the previous asset (Artifact tool `delete` with the old id as
   `path`).

The page itself (`files/index.html` in the artifact's store) only changes when the layout does.

## What the snapshot holds

`summary` (one row of totals), `schedule` (running and queued jobs with jobq's expected start and end; the times are
clock times, so they stay right between uploads while the queue does not change), `jobs` (the newest 40 jobq jobs), `usage` (14 days of the heavy lane), `branches`
(local branches not merged, with kb's push and merge flags), `prs` (open PRs), `lines` and the decisions in `attention`
(from `docs/STATUS.zh-TW.md`). Everything is read from where it already lives; the board adds no registry of its own.
