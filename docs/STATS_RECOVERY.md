# Stats publishing and recovery

This is a publishing change only. Validation and stats queries keep their existing behavior. The same local publisher entry point builds the aggregate from MySQL, saves it locally, and uses a disposable clone of SwerveSite. It never edits or uses the index of the existing Windows checkout. Nothing in these commands starts a stream or reruns Ending.

## Operator commands

From the approved SwerveSite checkout on SWERVE:

```powershell
py tools/publish_stats.py --status
py tools/publish_stats.py --retry
```

- **Status** returns the pending stream ID and generation time, the last attempt stage/error, and the last GitHub publication confirmed by this publisher. It does not include usernames, raw Git output, or secrets. A Git confirmation is not confirmation of GitHub Pages serving the new file; check the site after a push.
- **Retry** sends only the saved pending snapshot. It does not rebuild stats or connect to MySQL. If the remote already contains the same stats, it records that outcome without another commit. A newer or ambiguous remote snapshot is never overwritten.
- With no options, the existing validation helper calls the same entry point. It builds the latest cumulative validated release and queues it before cloning/committing/pushing. Only a newer snapshot can supersede a different pending snapshot in this normal flow. If a build fails before queuing, use the publisher without options to rebuild validated stats; no revalidation is required.
- The state file and lock are under the operator's local application data, scoped by target branch. Keep this state outside Git. Do not delete pending state simply because an operation was interrupted. Do not run two publisher versions at once.
- The production destination is the existing GitHub repository, `main` by default. The publisher reads the operator checkout’s configured Git name and email for the disposable clone without changing global settings. A configured signing requirement still applies. Confirm noninteractive Git Credential Manager push access in the approved runtime before enabling. A normal non-force push protects concurrent changes.

## Recover an already generated snapshot

1. Stop before any production change unless the owner has authorized this exact recovery. Confirm stream ID, coverage, current public stats, and that the saved source is still the intended candidate. A correctly computed snapshot can still be incomplete if the source session closed early.
2. Read the staged Git blob from the old checkout into a separate local file, preserving its bytes. Never reset, stash, commit, or pull the old checkout just to recover this file. Verify the export SHA-256 equals the reviewed staged blob. Keep the original staged entry.
3. Queue the reviewed file without pushing: `py tools/publish_stats.py --queue-verified <file> --stream-id <id> --sha256 <verified-hex>`. Check `--status` for the intended stream.
4. After publication approval, use `--retry`. Confirm the remote commit changed only `data/stats.json` and the public Pages JSON has caught up. If the remote has advanced with newer stats, stop rather than forcing an old export.
5. Update any local checkout used by the validation helper only with a guarded procedure that preserves staging and unrelated edits. An approved rollback can point the helper at its previously installed publisher; do not roll back the website or rewrite MySQL as part of a retry.

## Testing

`py -B -m unittest discover -s tests -v` uses synthetic stats and a disposable bare Git remote. It exercises failure, interruption, duplicate publication, stale recovery protection, contention, and preservation of staged and unrelated files. No live GitHub push is part of the tests.
