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
- **Access:** no username/password prompt. `DATAFORGE_ACCESS_MODE=public` creates a separate owner-scoped guest workspace for each browser's signed session; HTTPS, CSRF protection and security headers remain enabled.
- **Storage:** `/var/data/instance` on a 1 GB persistent disk.
- **Scaling:** one instance. Do not scale this service horizontally while SQLite and
  the local persistent disk are the active storage backend.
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

A persistent disk is required. Do not deploy this configuration on an ephemeral
free service: uploads, SQLite state and reports would not be durable across
restarts/deploys. Attaching a disk also changes Render's deployment/zero-downtime
behavior. Keep at least one independent backup outside the service disk.

## First deployment

1. In Render, choose **New → Blueprint** and select the GitHub repository.
2. Review the service region, `0.5c-512mb` plan, disk mount and generated secrets.
3. Apply the Blueprint. `autoDeployTrigger: 'off'` prevents every later Git push
   from deploying automatically. Render uses `/ready` as the service health check.
4. Wait for the service to finish its first deployment and open its generated
   `onrender.com` HTTPS URL.
5. Open the generated `onrender.com` URL. No Basic Auth username or password
   is required. Each new browser session receives an isolated guest workspace.
6. Confirm `/ready` returns `200` when storage and SQLite are ready, and `503`
   when readiness checks fail. Then complete the upload -> profile -> analysis
   -> report -> export workflow with a non-sensitive sample dataset. Do not
   upload sensitive or irreplaceable data to the anonymous free demo.

## Operational limits

This is a single-instance demo configuration, not a production architecture.
The current application uses SQLite and a local filesystem. Do not increase the
instance count or enable horizontal autoscaling with this disk/database design.
The anonymous guest workspace is scoped to the signed browser session and
expires from the visitor's perspective when that cookie is lost or expires.
Before handling real customer or regulated data, switch to recoverable named
accounts and design managed database/object storage, backup retention,
monitoring, abuse controls, dependency scanning and a documented
incident/recovery process.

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
