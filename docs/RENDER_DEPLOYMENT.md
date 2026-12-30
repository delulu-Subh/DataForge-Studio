# DataForge Studio — Render Free demo deployment

This configuration is for a **temporary public demo only**. It deliberately stays within Render's Free web-service tier and does not attach a persistent disk or create a paid database.

**Do not use this deployment for production customer data, confidential data, or work that must survive a restart.** The application stores SQLite state, uploaded datasets, generated reports and temporary files on the service's local filesystem. On Render Free that filesystem is ephemeral.

## Free-tier behavior

Render's current [Free instance documentation](https://render.com/docs/free) states that:

- A Free web service spins down after 15 minutes without inbound traffic. The next request starts it again; startup typically takes about a minute.
- Local filesystem changes are lost when the service redeploys, restarts or spins down.
- Render may restart a Free service at any time.
- Free web services cannot attach persistent disks, run one-off jobs, or use background workers.
- Each workspace receives 750 Free instance hours per calendar month. A Free service is suspended if those hours are exhausted.

This means **uploaded datasets, anonymous workspace records, SQLite metadata, analysis runs, reports, and generated files can disappear without a user deleting them**. DataForge displays a warning on every application page when DATAFORGE_VOLATILE_STORAGE_WARNING=1. Download exports immediately and keep a separate local copy. The warning does not make data recoverable.

The Free service is intended for evaluation and portfolio demonstration, not a dependable hosted workspace.

## Why this configuration does not use Free Postgres

Render offers a Free Postgres option, but its current documentation limits it to 1 GB, expires it 30 days after creation, and provides no managed backups. It therefore does not solve the long-term durability requirement. This Blueprint intentionally does not create a Free Postgres database or Free Key Value instance.

## Deployment design

- **Web service:** Render Python web service in Singapore on the free compute plan (512 MB RAM).
- **WSGI server:** Gunicorn bound to 0.0.0.0:$PORT.
- **Health check:** Render polls /ready, which verifies writable temporary storage and SQLite readiness. It does not assert persistence.
- **TLS:** terminated by Render; the application trusts one forwarded proxy hop and sets secure cookies.
- **Access:** public guest mode, with a signed anonymous browser session and owner-scoped workspace.
- **Storage:** SQLite and files under the service's ephemeral filesystem; no disk is attached.
- **Topology:** one Render instance, one Gunicorn worker and one DataForge job worker.
- **Maintenance:** the persistent-storage guest-retention timer is disabled. Free service spin-down can remove its local data independently of the configured guest-retention period.
- **Deploy behavior:** autoDeployTrigger is off in the Blueprint, keeping deployments deliberate after the first sync.

The configured limits are intentionally lower than the general application defaults to reduce memory, temporary-disk and concurrency pressure on a 512 MB service. They are protective ceilings, not a guarantee that a particular dataset will fit in memory.

## GitHub preparation

1. Keep the remediation on the dedicated PR branch until its CI checks pass.
2. Do not commit .env, virtual environments, instance/, uploads, SQLite files, or generated report data.
3. Confirm GitHub Actions is green for the exact PR head.
4. Create or update the Render service from the render.yaml on the intended branch.
5. Review the service plan and environment settings before applying the Blueprint.

## First deployment

1. In Render, choose **New → Blueprint** and select the GitHub repository.
2. Select the branch containing the reviewed render.yaml.
3. Confirm the planned service is the Free dataforge-studio web service and that no disk, Postgres, Key Value, worker, or cron resource is being created.
4. Confirm that DATAFORGE_VOLATILE_STORAGE_WARNING=1 is present and DATAFORGE_REQUIRE_PERSISTENT_STORAGE is not enabled.
5. Apply the Blueprint only when you are ready for the service to deploy.
6. Open the generated HTTPS URL and verify /ready returns 200.
7. Confirm the temporary-storage warning is visible on the landing page and workspace pages.
8. Use only non-sensitive sample data. Test upload -> profile -> analysis -> report -> export, then download the outputs to a local device.

A green /ready response means the current process can write to its temporary directories and SQLite database. It does **not** mean the data will survive a restart or idle shutdown.

## Public guest-workspace behavior

Each visitor's browser gets a random guest principal stored in a signed session cookie. Repository operations are scoped to that principal, but this is a temporary browser identity, not a verified person. Clearing or expiring the cookie removes that visitor's access to the workspace. Even while the cookie remains valid, a Render restart, redeploy or idle spin-down can remove the underlying workspace and files.

Do not use anonymous public mode for sensitive customer data. Use an authenticated, durable deployment architecture when users need named identities and reliable retention.

## Backup and recovery boundary

The PowerShell backup and restore scripts are operator tools for a local Windows checkout. They do not run inside Render Free, schedule backups, or copy the service's ephemeral runtime filesystem to remote storage. They cannot guarantee recovery of data lost during a Free service restart or spin-down.

For this Free demo, download reports and exported datasets to a separate device as soon as they are generated. There is no production-grade RPO/RTO, remote backup schedule, or restore guarantee.

## Operational limits

This is a single-instance demo configuration, not a production architecture. Do not increase the instance count or Gunicorn worker count while using the SQLite/local-filesystem backend. Free services can sleep, restart, and lose all local state. External services may also trigger Render's free-service outbound-traffic safeguards.

Before handling real customer or regulated data, migrate to durable managed database and object storage, configure independent backups and restore tests, and select paid compute/storage when required. Those changes are outside this Free-only deployment.

## Local pre-deployment checks

~~~powershell
python -m pip install -r requirements-render.txt
python -m compileall -q app run.py wsgi.py
python -m pytest -q
~~~

A green CI run is necessary but does not replace a live deployment smoke test.
