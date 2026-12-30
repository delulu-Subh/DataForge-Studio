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

The Render Blueprint enables an in-process guest-retention worker inside its existing single Gunicorn web worker. It waits 300 seconds after process startup and then runs one bounded sweep every 86,400 seconds. The sweep uses the configured web-service SQLite database and mounted persistent disk; it is not a separate service or cron job.

The worker is opt-in through `DATAFORGE_MAINTENANCE_WORKER_ENABLED`. It is only accepted for production public mode with persistent storage required and DEBUG disabled. The Blueprint keeps Gunicorn at one worker; preserve that topology while the in-process timer is enabled. The worker does not block readiness, and an exception is logged without terminating the web process. The next scheduled interval retries the sweep.

For other deployments, keep the worker disabled and schedule the guest-retention CLI command from the same persistent-volume context:

~~~powershell
python scripts/expire_guest_workspaces.py --days 30
~~~

Do not provision a separate ephemeral Render cron service and assume it can see the web service's local SQLite database or mounted disk. The Blueprint deliberately remains single-instance because SQLite and local filesystem storage are not a multi-instance architecture.

Storage-size scans traverse configured persistent directories; run them at a cadence appropriate to data volume. Do not expose report output publicly because it includes deployment paths and operational state. The report contains no dataset rows, user emails, request bodies or client IP addresses.
