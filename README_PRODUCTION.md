# DataForge Studio — production operations (Phase 2)

This deployment layer is designed for Windows-first, local-first operation. It
uses Waitress as the WSGI server and keeps that server bound to `127.0.0.1`.
Waitress does **not** terminate TLS. A separately managed HTTPS reverse proxy
must sit in front of it for production or network access.

## 1. Install the declared runtime

Use the same Python interpreter for installation and startup. On Windows:

```powershell
Set-Location "C:\Users\Subham Dey\DATAFORGE"
& "$env:LOCALAPPDATA\anaconda3\python.exe" -m pip install -r requirements-production.txt
```

The production requirements install the active reporting application's Flask,
Waitress, pandas, NumPy, SciPy, Matplotlib, openpyxl, ReportLab and dotenv
runtime. The reporting release does not require scikit-learn or joblib. Optional
Parquet/Feather/Arrow and legacy `.xls` readers are declared in
`requirements-optional.txt`.

`requirements-win-py313-pins.txt` records the direct dependency versions from
the audit's verified runtime. It is **not** a full transitive lockfile. A
platform-specific lock must still be generated and reviewed from the exact
Windows environment before claiming bit-for-bit reproducibility.

## 2. Production topology

```text
Browser
  | HTTPS (TLS termination, external access policy, request limits)
  v
Reverse proxy (same Windows host; overwrites X-Forwarded-* headers)
  | HTTP over loopback only
  v
Waitress 127.0.0.1:8080
  |
  v
Flask application + local instance/ storage
```

Do not expose port 8080 directly. Do not bind Waitress to `0.0.0.0`. The
application's Basic authentication is an additional access gate; it does not
replace TLS or a network firewall. The reverse proxy must overwrite, not blindly
append, forwarded protocol/client headers. Waitress trusts only the local proxy
peer (`127.0.0.1`) and the configured hop count; it processes the forwarded
headers itself so they are not interpreted twice by Flask middleware.

## 3. Configure production access

Generate a strong application signing secret and configure the access mode:

```powershell
$env:DATAFORGE_SECRET_KEY = (& "$env:LOCALAPPDATA\anaconda3\python.exe" -c "import secrets; print(secrets.token_urlsafe(48))")
$env:DATAFORGE_ENV = "production"
$env:DATAFORGE_COOKIE_SECURE = "1"
$env:DATAFORGE_ACCESS_MODE = "public"
$env:DATAFORGE_TRUSTED_PROXY_COUNT = "1"
$env:DATAFORGE_PORT = "8080"
$env:DATAFORGE_WAITRESS_THREADS = "8"
```

`public` makes the application reachable without a username or password.
Each browser receives a random guest principal in a signed, secure session
cookie. Dataset, job, analysis-run and report repositories still scope every
request to that principal. The default session lifetime is eight hours;
clearing the cookie starts a new workspace and cannot recover the previous
one. Do not treat anonymous sessions as durable customer accounts.

For a private shared workspace instead, set `DATAFORGE_ACCESS_MODE=basic` and
also configure a strong `DATAFORGE_ACCESS_USERNAME` and
`DATAFORGE_ACCESS_PASSWORD` (at least 24 characters). For named, recoverable
workspaces, provision an administrator and use `DATAFORGE_ACCESS_MODE=accounts`.

Keep `DATAFORGE_SECRET_KEY` in a protected service environment or secret store.
Do not commit it, put it in a shared `.env` file, or paste it into support logs.
With the variables set in the current PowerShell session, start the server:

```powershell
& "$env:LOCALAPPDATA\anaconda3\python.exe" run_waitress.py
```

The runner requires production mode, a configured trusted proxy count and
Waitress. It binds only to `127.0.0.1`. Production requires secure session
cookies; users must access the application through the HTTPS proxy.

For a reverse proxy that is not on the same host, do not reuse this topology
without redesigning the trust boundary and firewall rules. The current runner
is intentionally loopback-only.

## 4. Health and readiness

- `GET /health` is a liveness check: the Flask process can answer a request.
- `GET /ready` probes write access to the configured upload, export, dataset,
  model-registry, batch-inference and advanced-workspace directories.
- It also runs SQLite `quick_check(1)` and a short-lived create/insert/drop
  probe against the configured database.
- A readiness failure returns HTTP 503 without disclosing filesystem paths.

In `public` mode both endpoints are reachable without credentials; readiness
returns only generic status and check results. In `basic` and `accounts` modes,
the Render health-check exception may permit only unauthenticated `GET /ready`.
It does not exempt any application route. Non-Render deployments keep that
exception disabled unless explicitly configured.
Readiness does not prove that every optional file reader or a complete
upload/analysis/report workflow is healthy; those require workflow-specific checks.

## 5. Logs

Application logs are written to `instance/logs/dataforge.log` with size-based
rotation (10 MiB per file, 10 backups by default). The request log records a
server-generated request ID, HTTP method, path, status and duration. It does
not record query strings, form values, request bodies, cookies, authorization
headers or uploaded content. Protect and rotate the log directory like other
application data.

## 6. Backup and restore

Stop the DataForge process before backing up or restoring. The scripts refuse
to proceed unless `-ConfirmApplicationStopped` is supplied and will also check
for a Python command line running this project.

```powershell
.\ops\backup_dataforge.ps1 -ConfirmApplicationStopped
```

The backup contains the mutable `instance/` directory (datasets, uploads,
exports, SQLite job state, generated reports and application work files).
It excludes source code, virtual environments and caches. Backups are written outside the project by
default to `%USERPROFILE%\DataForgeBackups`.

Restore only a trusted archive created by this project:

```powershell
.\ops\restore_dataforge.ps1 -ArchivePath "C:\Users\<you>\DataForgeBackups\DataForge-<timestamp>.zip" -ConfirmApplicationStopped -ConfirmRestore
```

Restore automatically creates a pre-restore safety archive. Keep multiple
backups on a separate drive and periodically test restoration into a separate
copy of the project. These scripts are local filesystem utilities, not an
enterprise backup service; off-machine retention and recovery-point objectives
remain operator responsibilities.

## 7. Remaining deployment work

This phase provides a production WSGI entry point, a loopback topology, basic
operational logging, liveness/readiness endpoints and backup/restore scripts.
It does not configure IIS/nginx/Caddy TLS, Windows Service supervision,
firewall policy, central monitoring/alerting, off-site backup, rate limiting,
CVE scanning, load testing or browser E2E testing. Those remain release gates.



## Render hosted demo

For a managed single-instance hosted demo, use the separate `render.yaml`
Blueprint and `docs/RENDER_DEPLOYMENT.md`. That path uses Gunicorn bound to
`0.0.0.0:$PORT`, Render-managed HTTPS termination and a persistent disk mounted
at `/var/data`. It is intentionally separate from the Windows Waitress/Caddy
topology above. Review the paid `0.5c-512mb` plan and disk size before creating
resources. Keep the service at one instance while SQLite and filesystem storage
remain in use.


## 8. Individual-account mode and ownership

The `public` mode offers no-login access with a separate owner-scoped guest
workspace per browser session; it is not a recoverable identity. The `basic`
mode remains one shared authenticated workspace. For named, recoverable private
workspaces, provision the first admin from a trusted shell with access to the
persistent database:

```powershell
python ops/create_dataforge_user.py --email admin@example.com --name "Workspace Admin" --role admin --claim-legacy
python ops/create_dataforge_user.py --email analyst@example.com --name "Analyst" --role member
```

The tool prompts for passwords interactively. Do not supply passwords as
arguments, environment values, or logs. The first account must be an admin.
`--claim-legacy` assigns unowned and old Basic-auth records to that admin and
disables the shared Basic principals. Take a recoverable database/files backup
before doing this operation. After the admin is provisioned, change
`DATAFORGE_ACCESS_MODE=accounts` and redeploy. Account mode requires an active
admin; startup fails closed otherwise. Public registration is disabled.

In accounts mode, each request receives an active principal, and repository
operations for datasets, jobs, analysis runs and reports are owner-scoped.
Session versions permit revocation. Login attempts are throttled. The
compatibility Basic-auth mode creates one shared principal and must not be
represented as multiple isolated users.

## 9. Job lifecycle and execution limits

Jobs expose `queued`, `running`, `completed`, `failed`, `cancelled`,
`timed_out` and `interrupted` terminal outcomes. Queued jobs can be cancelled
immediately. Running cancellation and the configured
`DATAFORGE_JOB_TIMEOUT_SECONDS` are cooperative: a Python thread is checked
between processing/report stages and cannot be forcibly interrupted during a
single long-running calculation. After a restart, jobs that were still `queued` are redispatched from their
SQLite-persisted dataset/configuration records. Jobs that had entered
`running` are marked `failed/interrupted`, recorded with a finish time and
may be resubmitted from their saved configuration. A retry creates a new job;
it does not reuse the old job identifier. This recovery model relies on the
single-instance persistent SQLite database; it is not a distributed queue.

## 10. Render persistent storage requirement

The production Blueprint expects a paid single-instance Render service with
the persistent disk mounted at `/var/data`. The application sets its instance
root to `/var/data/instance`, and `/ready` checks that the mount is present
and writable. With `DATAFORGE_REQUIRE_PERSISTENT_STORAGE=1`, the service
refuses to start on Render if the volume is absent. Do not deploy that setting
on a Free service; first upgrade/attach the persistent disk and migrate any
existing files before switching over.
