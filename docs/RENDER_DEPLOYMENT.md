# DataForge Studio — Render deployment

This deployment target is intended for a small, single-instance hosted demo.
It keeps the reporting application, uploaded datasets, SQLite database, generated
reports and logs on a Render persistent disk. It uses Gunicorn behind Render's
managed HTTPS load balancer.

## Deployment design

- **Web service:** Render Python web service in Singapore.
- **WSGI server:** Gunicorn, bound to `0.0.0.0:$PORT` as required by Render.
- **Health check:** Render polls `/ready`, which verifies writable persistent storage and SQLite readiness.
- **TLS:** terminated by Render; the application trusts one forwarded proxy hop.
- **Access:** Public visitors do not enter a username or password. Each browser receives a signed anonymous guest session and an owner-scoped workspace. This is a temporary browser identity, not a verified person.
- **Storage:** `/var/data/instance` on a 1 GB persistent disk.
- **Scaling:** one instance and one Gunicorn worker. Do not scale this service horizontally or increase the worker count while SQLite and the local persistent disk are the active storage backend.
- **Guest retention:** the Blueprint enables a bounded in-process worker in that one web worker. It waits five minutes after startup and runs a guest-retention/cleanup sweep every 24 hours using the same mounted disk and SQLite database.
- **Auto deploy:** disabled in the Blueprint so deployment is a deliberate action.

Render requires web services to bind to `0.0.0.0` and recommends the `PORT`
environment variable. The Render load balancer terminates HTTPS and forwards
requests to the service over HTTP. DataForge sets secure cookies and uses the
single trusted `X-Forwarded-Proto` hop for HTTPS detection. The service must
remain behind Render's managed ingress; do not expose its internal listener
through another network path that bypasses the trusted proxy.

## GitHub preparation

1. Create a private or public GitHub repository named `DataForge-Studio` (public
   is required only if you intentionally want unauthenticated public source access).
2. Push the source tree from the P3-003 remediation branch. Do not commit `.env`,
   virtual environments, `instance/`, uploads, SQLite files, or generated report data.
3. Confirm the GitHub Actions workflow at `.github/workflows/ci.yml` is green.
4. In Render, connect the same GitHub repository and create a Blueprint from
   `render.yaml`.

## Billing and persistence

The Blueprint uses Render's current `0.5c-512mb` web-service plan (formerly called Starter) and a persistent disk. These are paid resources. Review current compute and disk pricing in the
Render Dashboard before approving creation. The 1 GB disk is a starting allocation,
not a data-retention guarantee; increase it before uploading larger datasets.

A persistent disk is required for durable uploads, SQLite state and reports.
The currently running Free Render service has no persistent disk, so its data
can be lost on restart, redeploy or instance replacement. Treat it as a public
demo only and do not upload confidential or irreplaceable files until a
persistent disk and independent backup are configured. Attaching a disk also
changes Render's deployment/zero-downtime behavior.

## First deployment

1. In Render, choose **New → Blueprint** and select the GitHub repository.
2. Review the service region, `0.5c-512mb` plan, disk mount and generated secrets.
3. Apply the Blueprint. `autoDeployTrigger: 'off'` prevents every later Git push
   from deploying automatically. Render uses `/ready` as the service health check.
4. Wait for the service to finish its first deployment and open its generated
   `onrender.com` HTTPS URL.
5. Open the generated HTTPS URL. The landing page and workspace should load
   without a login prompt. Confirm `/ready` returns `200` when storage and
   SQLite are ready, and `503` when readiness checks fail. Then complete the
   upload -> profile -> analysis -> report -> export workflow with a
   non-sensitive sample dataset.

## Public guest-workspace behaviour

Each visitor's browser gets a distinct random guest principal stored in a signed
session cookie. Repository operations are scoped to that principal, so one
visitor cannot list, open, export or delete another visitor's datasets or
reports. There is no login or registration form in public mode. The cookie
uses the configured eight-hour session lifetime; clearing it or allowing it to
expire means the visitor cannot recover that anonymous workspace. Use
`accounts` mode when users need named, persistent identities.

The Render Blueprint now selects `DATAFORGE_ACCESS_MODE=public` and does not
generate Basic-auth credentials.

## Guest-retention maintenance worker

The Blueprint sets `DATAFORGE_MAINTENANCE_WORKER_ENABLED=1`,
`DATAFORGE_MAINTENANCE_INITIAL_DELAY_SECONDS=300`,
`DATAFORGE_MAINTENANCE_INTERVAL_SECONDS=86400` and
`DATAFORGE_MAINTENANCE_BATCH_LIMIT=100`. The worker starts inside the single
Gunicorn web worker, waits five minutes after startup, then runs every 24 hours.
Each pass examines up to 100 inactive guest workspaces and retries up to 1,000
pending file-cleanup entries. It never needs a separate Render cron service or
cross-service disk sharing.

The worker is disabled by default for local development and other deployments.
Application startup rejects enabling it outside production public mode, without
required persistent storage, or while DEBUG is enabled. Preserve the one-worker
Gunicorn topology while the timer is enabled. For other deployment topologies,
keep it disabled and schedule `scripts/expire_guest_workspaces.py` on the same
host and storage volume as the application.

## Operational limits

This is a single-instance demo configuration, not a production architecture.
The current application uses SQLite and a local filesystem. Do not increase the
instance count or enable horizontal autoscaling with this disk/database design.
Before handling real customer or regulated data, design managed database/object
storage, backup retention, monitoring, resource limits, dependency scanning and
a documented incident/recovery process.

## Local pre-deployment checks

From a clean project extraction:

```powershell
python -m pip install -r requirements-render.txt
python -m compileall -q app run.py wsgi.py
python -m pytest -q
python scripts/build_release.py --output .\dist\DataForge-Studio-P3-003.zip
```

The GitHub Actions workflow performs the active test suite and builds/audits the
source-only archive. A green CI run is necessary but does not replace a live
deployment smoke test.
