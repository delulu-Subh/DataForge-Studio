# Maintenance monitoring

DataForge includes a read-only operational report for the single-instance SQLite/filesystem deployment. Run it from the same checkout and storage context used by the web service:

~~~powershell
python scripts/dataforge_maintenance_report.py
~~~

For a machine-readable report and threshold evaluation:

~~~powershell
python scripts/dataforge_maintenance_report.py --json --check
~~~

The report opens SQLite in read-only mode and does not initialize the schema, delete files, expire guests, cancel jobs or update job state. It records:

- SQLite file size and the result of PRAGMA quick_check.
- Queued and running job counts, oldest queued/running ages, and failures during the last 24 hours.
- Pending filesystem cleanup count, items with prior failures, maximum attempts, oldest queue age and counts by cleanup root.
- Anonymous workspaces older than the configured guest-retention period.
- File counts and byte totals for the storage root and configured uploads/reports/runs/logs directories.
- Disk total, available bytes and percentage used.

## Default check thresholds

With --check, the command returns exit code 1 when any threshold is exceeded. The defaults are intentionally configurable at invocation time:

| Metric | Default threshold |
|---|---:|
| Pending filesystem cleanup items | 100 |
| Cleanup items with previous failures | 0 |
| Oldest pending cleanup age | 24 hours |
| Queued jobs | 25 |
| Oldest queued job age | 1 hour |
| Oldest running job age | 2 hours |
| Failed/timed-out jobs in the last 24 hours | 10 |
| Disk usage | 90% |

Example with a stricter cleanup backlog threshold:

~~~powershell
python scripts/dataforge_maintenance_report.py --json --check --max-pending-cleanups 20 --max-oldest-cleanup-hours 4 --max-disk-used-percent 85
~~~

Exit codes: 0 means the report completed and, when --check is enabled, no threshold was exceeded; 1 means one or more configured thresholds were exceeded; 2 means the report could not be collected (for example, the database or storage root was unavailable).

## Operating model

This report is suitable for an operator-run check or an external monitoring process that can execute in the same persistent-volume context as the application. It does not schedule itself, contact an alerting service, or run a cleanup sweep. Use the existing guest retention command separately when a sweep is due:

~~~powershell
python scripts/expire_guest_workspaces.py --days 30
~~~

For Render, the report must run in the web service's persistent storage context. Do not provision a separate ephemeral cron service and assume it can see the web service's local SQLite database or mounted disk. The Blueprint deliberately remains single-instance because SQLite and local filesystem storage are not a multi-instance architecture.

Storage-size scans traverse configured persistent directories; run at a cadence appropriate to the data volume. Do not expose the report output publicly because it includes deployment paths and operational state. The report contains no dataset rows, user emails, request bodies or client IP addresses.
