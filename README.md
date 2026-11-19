# Project board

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
