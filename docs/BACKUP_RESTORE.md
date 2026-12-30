# DataForge Studio backup and restore

These scripts protect the local SQLite/filesystem deployment. They are an operator workflow, not an automatic off-site backup service. The application must be stopped while taking a backup or restoring it.

**Render Free limitation:** these Windows scripts do not access or back up the running Render service. Render Free uses an ephemeral filesystem, so local SQLite state, uploads and reports may be lost on idle spin-down, restart or redeploy before an operator can export them. Do not treat local backup scripts or downloaded exports as a production disaster-recovery system for the Free demo.

## What is included

The archive contains:

- **instance/**: SQLite database, uploaded datasets and other application state stored under the configured instance directory.
- **reports/**: filesystem-backed reports, when the project has a root-level reports directory.
- **backup-manifest.json**: application identifier, format version, creation time and included roots.

The scripts do not include source code, environment files, credentials, external Redis/PostgreSQL data, or other files outside **instance/** and **reports/**. For a deployment that redirects **DATAFORGE_INSTANCE_DIR** to a persistent mount, set **-ProjectRoot** to the actual project root and ensure the stopped service's configured instance directory is the **instance/** folder beneath that root; this Windows script does not discover arbitrary environment-specific paths.

## Create a verified backup

Stop DataForge first. Run PowerShell from the project root:

~~~powershell
.\ops\backup_dataforge.ps1 -ProjectRoot (Get-Location).Path -DestinationDirectory "E:\DataForgeBackups" -RetentionDays 30 -ConfirmApplicationStopped
~~~

The script:

1. Checks for matching DataForge Python processes as a second guard. This process scan is best-effort; the operator must stop the actual service first.
2. Copies **instance/** and **reports/** into a staging directory.
3. Runs SQLite `PRAGMA quick_check` in read-only mode against every staged `.sqlite`, `.sqlite3`, or `.db` file. Any database error blocks publication.
4. Creates the manifest and compresses the staged copy.
5. Rejects unsafe ZIP paths, symbolic links, duplicate/case-colliding entries, excessive archive expansion, extreme compression ratios, and oversized manifests.
6. Decompresses each member incrementally, counting actual emitted bytes rather than trusting central-directory lengths; checks actual compression ratios, CRCs and declared-size mismatches before publishing the archive.
7. Publishes the ZIP and writes a sibling **DataForge-....zip.sha256** sidecar.
8. Recomputes and verifies the checksum, then removes archives older than the configured retention window.

The archive is removed if verification or sidecar publication fails. Retention runs only after the new backup has passed verification.

## Restore a verified backup

Stop DataForge and review the archive path and checksum sidecar. Then run:

~~~powershell
.\ops\restore_dataforge.ps1 -ArchivePath "E:\DataForgeBackups\DataForge-20261230-120000.zip" -ProjectRoot (Get-Location).Path -SafetyBackupDirectory "E:\DataForgeBackups" -RequireChecksum -ConfirmApplicationStopped -ConfirmRestore
~~~

Restore verifies the source ZIP's SHA-256 sidecar and the exact staged snapshot, validates every entry and incrementally counts actual decompressed bytes and compression ratios for every member before extraction; member-stream length and CRC mismatches are rejected. **-RequireChecksum** rejects older archives without a sidecar. Without that switch, legacy archives can still be restored, but a warning is emitted and ZIP structure/manifest/path validation still applies.

Before modifying live data, restore makes a separate safety ZIP containing the current **instance/** and **reports/**, verifies every member, and writes its own checksum sidecar. It then swaps the incoming directories using same-volume renames. If either installation move fails, it attempts to put both previous directories back. Previous directories are retained under **instance.pre-restore-*** and **reports.pre-restore-*** after a successful restore.

## Integrity and security boundaries

SHA-256 detects accidental corruption and verifies that the staged snapshot matches the checksum sidecar. It is not an authenticity mechanism: an attacker who can replace both the ZIP and the sidecar can replace the expected digest. For tamper resistance, store backups and checksums in a separate access-controlled location and add a separately managed signature or HMAC process.

The ZIP is not encrypted by these scripts. Use an encrypted volume or encrypt the archive before moving it to cloud/object storage. Do not place backups in the public source repository or a web-served directory.

The scripts are PowerShell/Windows operator tools. They do not upload to off-site storage, create a Task Scheduler job, or verify remote retention. Copy the verified ZIP and its **.sha256** sidecar to a separate host or approved encrypted object-storage destination. Retain independent copies according to the organisation's recovery policy.


## Copy a verified backup off-site

Install rclone on the backup operator's machine and configure a named remote before running this step. The destination should use a provider-encrypted storage target or an rclone crypt remote. Keep the rclone configuration and its credentials outside the repository; do not commit them or expose them in logs.

After creating a local backup, run:

~~~powershell
.\ops\copy_backup_offsite.ps1 -ArchivePath "E:\DataForgeBackups\DataForge-20261230-120000.zip" -RemotePath "encrypted-remote:dataforge/backups" -ConfirmRemoteEncryptionAtRest
~~~

The transfer script requires the matching local .sha256 sidecar, validates the local archive and checksum, uploads the ZIP and sidecar using rclone's immutable transfer option, then downloads both remote objects to a temporary verification directory. It verifies the downloaded sidecar against the downloaded ZIP and revalidates the ZIP manifest and members before reporting success. The temporary read-back files are removed afterwards.

The immutable transfer option prevents this script from silently replacing an existing remote object with different content. The script does not issue remote delete, sync, purge or retention commands. A failed transfer can leave an orphan archive on the remote; inspect it before retrying. Remote lifecycle retention, versioning, object lock, access control and recovery credentials remain provider/operator responsibilities. Configure and test them independently.

-ConfirmRemoteEncryptionAtRest is an operator assertion, not automatic detection. Use it only after confirming that the configured remote encrypts stored objects or is an rclone crypt remote. The script does not encrypt the local ZIP itself. Its read-back check proves that the remote bytes match the local checksum; it does not prove provider-side durability, immutability against privileged administrators, or a completed application restore.

This is an operator-triggered transfer, not a scheduler. Run it after each verified local backup or invoke it from a separately managed backup schedule. Keep at least one independent copy outside the source host and test restores against a disposable deployment.

## Recovery acceptance

Run a restore drill against a disposable copy of the project before relying on these backups. Confirm that the restored application starts, the SQLite database passes its integrity check, representative uploads and reports can be opened, and the operator can sign in. Record the achieved recovery time and data-loss window.

No automatic schedule, off-site copy, or completed restore drill is implied by the presence of these scripts. Define an explicit RPO/RTO and automate invocation/remote copying in the deployment environment that owns the persistent data.
