# Box RX1/RX2 pulls

## On-demand Box IQ downloads

When asked to **pull the next Box RX1/RX2 batch** for IE 421 ADS-B, follow
[the pull procedure](#run-a-pull) only on an explicit download request.
For status or a preview, do not start any downloads. Run only
`python3 core/scripts/box-rx-pull.py status` to check progress offline.
`plan` reserves a batch and `next` claims a transfer.

Downloads go to Chrome's local download folder. The persistent ledger is
`data/box-rx-pull/ledger.json`. Keep it when moving the recordings elsewhere
to free space.

Use Python 3.11+ on macOS or Linux. The planner works offline. It needs a
catalog supplied by someone with course Box access. Keep the catalog, ledger
and recordings private. Use the same checkout for each batch so the ledger
follows the recordings. To inspect another checkout's ledger, pass
`--state-dir /path/to/data/box-rx-pull` before the subcommand.

## Run a pull

The default storage budget is 10,000,000,000 bytes. For an explicitly approved
larger batch, append e.g. `--limit-bytes 50000000000` to `plan`. The ledger
keeps that limit through verification and resume. The next new plan uses the
default unless another limit is specified. Previously retained files count
toward either limit.

To study a particular interval, keep the full catalog and pass a filtered
copy to `plan` with both receivers for each selected timestamp. The middle
timestamp is the window start. Excluding previously studied windows this way
does not mark them as locally verified.

1. Check `status`. If there are pending streams, resume the reserved batch with `next` and stop when it finishes. Otherwise, use the Box connector to list the children of the course's private `adsb` folder. Paginate every matching child folder (`*rx1_rx2*`) and request `size` and `sha1`. Save a JSON array of file entries with `folder_id`, `id`, `name`, `size`, and `sha1` to `data/box-rx-pull/catalog.json`. Verify all pages were retrieved. The script pairs raw `_rx1.dat` and `_rx2.dat` files by folder and all three timestamps and ignores other file types.
2. Use the local Chrome download destination, normally `~/Downloads`. If Chrome prompts for a destination, choose the reserved directory. The original already-downloaded streams were seeded with `seed-zip` using the local `20261209T082030.830621876_video_three_hours_rx1_rx2_and_midway_cam-selected.zip`. If the ledger is new and you have this ZIP, run `python3 core/scripts/box-rx-pull.py seed-zip data/box-rx-pull/catalog.json <existing-zip>` before planning. This matches member names and sizes in the ZIP directory without verifying member hashes. Skip this step if you have no prior archive. Use `python3 core/scripts/box-rx-pull.py plan data/box-rx-pull/catalog.json <chrome-download-directory>` to reserve one batch. The planner also caps new transfers at the destination’s free space. Finish interrupted pairs first, then take new complete pairs in capture-time order. A window with a prior stream in the ZIP can be completed by pulling only its missing counterpart once space permits after the fresh pairs.
3. Run `python3 core/scripts/box-rx-pull.py next` before every download. For a new claim, verify the Box file details still match the planned name, parent, size, and SHA-1. Open the returned Box URL in signed-in local Chrome, verify the Box heading exactly matches `item.name`, and click its individual **Download** button. Never use a folder download, multi-selection ZIP, or the video download. Wait for that file to finish before fetching another. If the browser reports a completed path, run `python3 core/scripts/box-rx-pull.py record <id> <path>`. If Chrome saves to the expected name in the reserved directory, `next` can verify and record it directly. An in-flight claim prevents another session from starting the same transfer. If resuming and `next` reports an existing claim, verify the actual browser download state. Record a completed download or wait for an active one. Clear an abandoned claim with `python3 core/scripts/box-rx-pull.py release <id>` only after verifying the transfer never started or was canceled and the earlier agent is no longer handling it. Honor any storage block.
4. Continue until `next` returns no item. Report the verified local files, total bytes, and any pending receiver in an interrupted pair. End the request after this one reserved batch. `record` and `next` check the Box size and SHA-1 before counting a file as downloaded. Leave old files in the user's control.
