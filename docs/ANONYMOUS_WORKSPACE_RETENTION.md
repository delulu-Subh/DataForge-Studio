# Anonymous workspace retention

DataForge Studio's public mode creates a separate anonymous workspace for each
browser session. New workspaces are rate-limited, and each workspace has
configured dataset-count, storage, and saved-analysis limits.

Anonymous workspaces are eligible for deletion after **30 days without
activity** by default. The activity timestamp is updated at most once every
15 minutes so normal API traffic does not cause a database write on every
request. Existing account users are not affected.

## Run the retention sweep

Run the following command from the application checkout on the **same host and
persistent storage mount used by the web service**:

```powershell
python scripts/expire_guest_workspaces.py --days 30
```

The command can also run on Linux or macOS with the same Python environment:

```bash
python scripts/expire_guest_workspaces.py --days 30
```

### Render: in-process daily maintenance

The Render Blueprint enables the opt-in maintenance worker in the existing
single Gunicorn web worker. It waits five minutes after startup, then runs a
bounded guest-retention sweep every 24 hours. The thread uses the same configured
SQLite database and persistent disk as guest requests; it does not create a
second Render service or rely on cross-service disk sharing.

The worker expires at most 100 inactive guest workspaces per pass and retries
up to 1,000 pending filesystem-cleanup entries. If a workspace still has a
running job, it requests cancellation and defers deletion until a later pass.
The first pass is delayed so web startup and readiness are not blocked.

The in-process worker is fail-closed and can only be enabled in production
public mode with persistent storage required and DEBUG disabled. It is intended
for the single-worker Render topology in the Blueprint. Keep the web process
at one Gunicorn worker when enabling it; multiple web processes would start
multiple independent timers.

### Other deployments: operator scheduler

For deployments where the in-process worker is not enabled, schedule the CLI
command daily on the **same host and persistent storage mount used by the web
service**. Do not run it from a separate ephemeral machine or a service with
a different local disk.

## Safety and retry behavior

- Only principals with `auth_provider='anonymous'` are eligible.
- A workspace with a running job is not deleted in that sweep. The job receives
  a cooperative cancellation request; the workspace is reconsidered on a
  later sweep after the job reaches a terminal state.
- Dataset, report, and run-file deletion is first recorded in SQLite in the
  same transaction as metadata deletion.
- Filesystem cleanup is then attempted. Failed removals remain in
  `pending_file_cleanup` and are retried on application startup or by the next
  cleanup run.
- The command exits non-zero if cleanup failures remain; inspect application
  logs and the cleanup queue before treating a sweep as complete.

The Render Blueprint sets `DATAFORGE_GUEST_RETENTION_DAYS=30` and enables
`DATAFORGE_MAINTENANCE_WORKER_ENABLED=1` with a 24-hour interval. The worker
can be disabled by setting that flag to `0`; when disabled, use the operator
scheduler described above.


## Read-only maintenance report

Before or after a retention sweep, inspect the cleanup backlog and storage pressure:

~~~powershell
python scripts/dataforge_maintenance_report.py --json --check
~~~

This report does not mutate the database or filesystem. It reports inactive guest candidates, pending cleanup age/failures, queued/running/failed jobs, SQLite quick-check, storage footprint and disk capacity. Threshold overrides and exit-code behavior are documented in [Maintenance Monitoring](MAINTENANCE_MONITORING.md).

The report and expiry command must execute against the same mounted instance path as the web service. They do not establish a schedule; the deployment operator remains responsible for scheduling and alert delivery in the persistent-storage context.
