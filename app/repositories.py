import json
import uuid
from pathlib import Path

from .database import connect, now_iso


class WorkspaceQuotaExceeded(RuntimeError):
    """Raised when an owner exceeds a configured workspace resource quota."""


class ActiveJobLimitReached(RuntimeError):
    """Raised when an atomic job reservation would exceed the configured cap."""

    def __init__(self, limit: int, active_count: int):
        self.limit = int(limit)
        self.active_count = int(active_count)
        super().__init__(
            f"At most {self.limit} analyses can be queued or running at once."
        )


class Repository:
    """Persistence boundary.

    When owner_id is supplied every user-facing read/write is scoped to that
    principal. Passing no owner_id is reserved for trusted internal workers,
    migrations and tests; request routes must use the scoped repository factory.
    """

    def __init__(self, database_path, owner_id=None):
        self.database_path = database_path
        self.owner_id = owner_id

    def _owner_params(self):
        return (self.owner_id,) if self.owner_id is not None else ()

    def create_dataset(self, record, *, max_datasets=None, max_storage_bytes=None, max_total_storage_bytes=None):
        owner_id = self.owner_id or record.get("owner_id")
        if self.owner_id and record.get("owner_id") not in (None, self.owner_id):
            raise PermissionError("Dataset owner does not match the authenticated user.")
        with connect(self.database_path) as conn:
            if (
                max_datasets is not None
                or max_storage_bytes is not None
                or max_total_storage_bytes is not None
            ):
                if owner_id is None and (max_datasets is not None or max_storage_bytes is not None):
                    raise ValueError("Workspace quotas require an authenticated owner ID.")
                conn.execute("BEGIN IMMEDIATE")
                usage = None
                if owner_id is not None:
                    usage = conn.execute(
                        "SELECT COUNT(*) AS dataset_count, COALESCE(SUM(file_size),0) AS storage_bytes "
                        "FROM datasets WHERE owner_id=?",
                        (owner_id,),
                    ).fetchone()
                if max_datasets is not None:
                    dataset_limit = int(max_datasets)
                    if dataset_limit < 1:
                        raise ValueError("max_datasets must be a positive integer.")
                    if int(usage["dataset_count"]) >= dataset_limit:
                        raise WorkspaceQuotaExceeded(
                            f"This workspace is limited to {dataset_limit} datasets."
                        )
                if max_storage_bytes is not None:
                    storage_limit = int(max_storage_bytes)
                    if storage_limit < 1:
                        raise ValueError("max_storage_bytes must be a positive integer.")
                    if int(usage["storage_bytes"]) + int(record["file_size"]) > storage_limit:
                        raise WorkspaceQuotaExceeded(
                            f"This workspace has reached its {storage_limit:,}-byte upload storage limit."
                        )
                if max_total_storage_bytes is not None:
                    total_storage_limit = int(max_total_storage_bytes)
                    if total_storage_limit < 1:
                        raise ValueError("max_total_storage_bytes must be a positive integer.")
                    total_usage = conn.execute(
                        "SELECT COALESCE(SUM(file_size),0) FROM datasets"
                    ).fetchone()[0]
                    if int(total_usage) + int(record["file_size"]) > total_storage_limit:
                        raise WorkspaceQuotaExceeded(
                            f"DataForge has reached its service-wide {total_storage_limit:,}-byte upload storage limit."
                        )
            conn.execute(
                """INSERT INTO datasets
                (id,owner_id,filename,stored_name,extension,file_size,sha256,
                 row_count,column_count,created_at,profile_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    record["id"], owner_id, record["filename"], record["stored_name"],
                    record["extension"], record["file_size"], record["sha256"],
                    record["row_count"], record["column_count"], record["created_at"],
                    json.dumps(record["profile"], ensure_ascii=False),
                ),
            )

    def get_dataset(self, dataset_id):
        sql = "SELECT * FROM datasets WHERE id=?"
        params = [dataset_id]
        if self.owner_id is not None:
            sql += " AND owner_id=?"
            params.append(self.owner_id)
        with connect(self.database_path) as conn:
            row = conn.execute(sql, params).fetchone()
        return self._dataset(row) if row else None

    def list_datasets(self, limit=50, offset=0):
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("Dataset page limit must be an integer between 1 and 100.")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("Dataset offset must be a non-negative integer.")
        sql = "SELECT * FROM datasets"
        params = []
        if self.owner_id is not None:
            sql += " WHERE owner_id=?"
            params.append(self.owner_id)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
        params.extend((limit, offset))
        with connect(self.database_path) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._dataset(row) for row in rows]

    def list_datasets_page(self, page=1, per_page=25):
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            raise ValueError("Dataset page must be a positive integer.")
        if isinstance(per_page, bool) or not isinstance(per_page, int) or not 1 <= per_page <= 100:
            raise ValueError("Datasets per page must be an integer between 1 and 100.")
        where = " WHERE owner_id=?" if self.owner_id is not None else ""
        scope = self._owner_params()
        with connect(self.database_path) as conn:
            conn.execute("BEGIN")
            total = int(conn.execute("SELECT COUNT(*) FROM datasets" + where, scope).fetchone()[0])
            total_pages = max(1, (total + per_page - 1) // per_page)
            actual_page = min(page, total_pages)
            offset = (actual_page - 1) * per_page
            rows = conn.execute(
                "SELECT * FROM datasets" + where +
                " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (*scope, per_page, offset),
            ).fetchall()
        return {
            "items": [self._dataset(row) for row in rows],
            "page": actual_page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
            "has_previous": actual_page > 1,
            "has_next": actual_page < total_pages,
        }

    def delete_dataset(self, dataset_id):
        sql = "DELETE FROM datasets WHERE id=?"
        params = [dataset_id]
        if self.owner_id is not None:
            sql += " AND owner_id=?"
            params.append(self.owner_id)
        with connect(self.database_path) as conn:
            cur = conn.execute(sql, params)
            return cur.rowcount > 0

    def delete_dataset_and_enqueue_cleanup(self, dataset_id):
        """Delete dataset metadata and journal every file path in one SQLite transaction."""
        with connect(self.database_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            sql = "SELECT stored_name FROM datasets WHERE id=?"
            params = [dataset_id]
            if self.owner_id is not None:
                sql += " AND owner_id=?"
                params.append(self.owner_id)
            dataset = conn.execute(sql, params).fetchone()
            if not dataset:
                return None

            stored_name = str(dataset["stored_name"])
            if not stored_name or Path(stored_name).name != stored_name:
                raise ValueError("Dataset storage name is invalid.")
            run_sql = "SELECT id FROM analysis_runs WHERE dataset_id=?"
            run_params = [dataset_id]
            if self.owner_id is not None:
                run_sql += " AND owner_id=?"
                run_params.append(self.owner_id)
            run_ids = [
                str(row["id"])
                for row in conn.execute(run_sql, run_params).fetchall()
            ]

            now = now_iso()
            cleanup_items = [("uploads", stored_name)]
            for run_id in run_ids:
                if len(run_id) != 32 or any(ch not in "0123456789abcdef" for ch in run_id):
                    raise ValueError("Analysis run storage identifier is invalid.")
                cleanup_items.extend((("reports", run_id), ("runs", f"{run_id}.json")))
            for path_key, relative_path in cleanup_items:
                conn.execute(
                    """INSERT INTO pending_file_cleanup
                       (id,path_key,relative_path,created_at)
                       VALUES(?,?,?,?)""",
                    (uuid.uuid4().hex, path_key, relative_path, now),
                )

            delete_sql = "DELETE FROM datasets WHERE id=?"
            delete_params = [dataset_id]
            if self.owner_id is not None:
                delete_sql += " AND owner_id=?"
                delete_params.append(self.owner_id)
            cursor = conn.execute(delete_sql, delete_params)
            if cursor.rowcount != 1:
                return None
            return {"deleted_analysis_runs": len(run_ids), "cleanup_items": len(cleanup_items)}

    def create_job(self, job, *, max_active_jobs=None, max_analysis_runs=None, max_total_analysis_runs=None):
        with connect(self.database_path) as conn:
            dataset = conn.execute(
                "SELECT owner_id FROM datasets WHERE id=?",
                (job["dataset_id"],),
            ).fetchone()
            if not dataset:
                raise ValueError("Dataset does not exist.")
            dataset_owner = dataset["owner_id"]
            if self.owner_id is not None and dataset_owner != self.owner_id:
                raise PermissionError("Dataset is not owned by the authenticated user.")

            if (
                max_active_jobs is not None
                or max_analysis_runs is not None
                or max_total_analysis_runs is not None
            ):
                conn.execute("BEGIN IMMEDIATE")

            if max_active_jobs is not None:
                try:
                    limit = int(max_active_jobs)
                except (TypeError, ValueError) as exc:
                    raise ValueError("max_active_jobs must be a positive integer.") from exc
                if isinstance(max_active_jobs, bool) or limit < 1 or str(limit) != str(max_active_jobs).strip():
                    raise ValueError("max_active_jobs must be a positive integer.")
                active_count = conn.execute(
                    "SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')"
                ).fetchone()[0]
                if active_count >= limit:
                    raise ActiveJobLimitReached(limit, active_count)

            if max_analysis_runs is not None and dataset_owner is not None:
                run_limit = int(max_analysis_runs)
                if run_limit < 1:
                    raise ValueError("max_analysis_runs must be a positive integer.")
                run_count = conn.execute(
                    "SELECT COUNT(*) FROM analysis_runs WHERE owner_id=?",
                    (dataset_owner,),
                ).fetchone()[0]
                reserved_count = conn.execute(
                    """SELECT COUNT(*) FROM jobs
                       WHERE owner_id=? AND status IN ('queued','running')""",
                    (dataset_owner,),
                ).fetchone()[0]
                if int(run_count) + int(reserved_count) >= run_limit:
                    raise WorkspaceQuotaExceeded(
                        f"This workspace is limited to {run_limit} saved or queued analysis reports."
                    )
            
            if max_total_analysis_runs is not None:
                total_run_limit = int(max_total_analysis_runs)
                if total_run_limit < 1:
                    raise ValueError("max_total_analysis_runs must be a positive integer.")
                total_run_count = conn.execute(
                    "SELECT COUNT(*) FROM analysis_runs"
                ).fetchone()[0]
                total_reserved_count = conn.execute(
                    "SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')"
                ).fetchone()[0]
                if int(total_run_count) + int(total_reserved_count) >= total_run_limit:
                    raise WorkspaceQuotaExceeded(
                        f"DataForge has reached its service-wide limit of {total_run_limit} saved or queued analysis reports."
                    )

            conn.execute(
                """INSERT INTO jobs
                (id,dataset_id,owner_id,status,progress,stage,config_json,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    job["id"], job["dataset_id"], dataset_owner, job["status"],
                    job.get("progress", 0), job.get("stage", "queued"),
                    json.dumps(job["config"]), job["created_at"], job["updated_at"],
                ),
            )

    def list_queued_jobs(self):
        """Return durable queued work for the single-instance startup dispatcher."""
        with connect(self.database_path) as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE status='queued' ORDER BY created_at ASC, id ASC"
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["config"] = json.loads(item.pop("config_json"))
            result.append(item)
        return result

    def count_active_jobs(self):
        with connect(self.database_path) as conn:
            return int(conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')"
            ).fetchone()[0])

    def update_job(self, job_id, **fields):
        allowed = {"status", "progress", "stage", "error", "cancel_requested", "started_at", "finished_at"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return False
        updates["updated_at"] = now_iso()
        sql = ",".join(f"{key}=?" for key in updates)
        where = " WHERE id=?"
        params = [*updates.values(), job_id]
        if self.owner_id is not None:
            where += " AND owner_id=?"
            params.append(self.owner_id)
        with connect(self.database_path) as conn:
            cur = conn.execute(f"UPDATE jobs SET {sql}{where}", params)
            return cur.rowcount == 1

    def cancel_active_jobs_for_dataset(self, dataset_id):
        """Signal cancellation for every active job linked to an owned dataset."""
        with connect(self.database_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            sql = "SELECT id,status FROM jobs WHERE dataset_id=? AND status IN ('queued','running')"
            params = [dataset_id]
            if self.owner_id is not None:
                sql += " AND owner_id=?"
                params.append(self.owner_id)
            rows = conn.execute(sql, params).fetchall()
            now = now_iso()
            queued_cancelled = []
            running_cancelling = []
            for row in rows:
                job_id = row["id"]
                if row["status"] == "queued":
                    conn.execute(
                        """UPDATE jobs SET status='cancelled',progress=100,
                           stage='cancelled',cancel_requested=1,
                           error='Cancelled because its dataset is being deleted.',
                           finished_at=?,updated_at=? WHERE id=?""",
                        (now, now, job_id),
                    )
                    queued_cancelled.append(job_id)
                else:
                    conn.execute(
                        """UPDATE jobs SET cancel_requested=1,
                           error='Cancellation requested because its dataset is being deleted.',
                           updated_at=? WHERE id=?""",
                        (now, job_id),
                    )
                    running_cancelling.append(job_id)
        return {
            "queued_cancelled": queued_cancelled,
            "running_cancelling": running_cancelling,
        }

    def request_job_cancel(self, job_id):
        """Request cooperative cancellation for a queued or running owned job."""
        with connect(self.database_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            sql = "SELECT status FROM jobs WHERE id=?"
            params = [job_id]
            if self.owner_id is not None:
                sql += " AND owner_id=?"
                params.append(self.owner_id)
            row = conn.execute(sql, params).fetchone()
            if not row:
                return None
            status = row["status"]
            now = now_iso()
            if status == "queued":
                conn.execute(
                    """UPDATE jobs SET status='cancelled',progress=100,
                       stage='cancelled',cancel_requested=1,
                       error='Cancelled by user before execution.',
                       finished_at=?,updated_at=? WHERE id=?""",
                    (now, now, job_id),
                )
                return "cancelled"
            if status == "running":
                conn.execute(
                    """UPDATE jobs SET cancel_requested=1,
                       error='Cancellation requested by user.',
                       updated_at=? WHERE id=?""",
                    (now, job_id),
                )
                return "cancelling"
            return status

    def get_job(self, job_id):
        sql = "SELECT * FROM jobs WHERE id=?"
        params = [job_id]
        if self.owner_id is not None:
            sql += " AND owner_id=?"
            params.append(self.owner_id)
        with connect(self.database_path) as conn:
            row = conn.execute(sql, params).fetchone()
        if not row:
            return None
        item = dict(row)
        item["config"] = json.loads(item.pop("config_json"))
        return item

    def list_jobs(self, limit=50):
        sql = "SELECT * FROM jobs"
        params = []
        if self.owner_id is not None:
            sql += " WHERE owner_id=?"
            params.append(self.owner_id)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with connect(self.database_path) as conn:
            rows = conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["config"] = json.loads(item.pop("config_json"))
            result.append(item)
        return result

    def save_run(self, run):
        with connect(self.database_path) as conn:
            dataset = conn.execute(
                "SELECT owner_id FROM datasets WHERE id=?", (run["dataset_id"],)
            ).fetchone()
            if not dataset:
                raise ValueError("Dataset does not exist.")
            owner_id = dataset["owner_id"]
            if self.owner_id is not None and owner_id != self.owner_id:
                raise PermissionError("Dataset is not owned by the authenticated user.")
            conn.execute(
                """INSERT INTO analysis_runs
                (id,dataset_id,job_id,owner_id,analysis_mode,config_json,result_json,created_at)
                VALUES(?,?,?,?,?,?,?,?)""",
                (
                    run["id"], run["dataset_id"], run.get("job_id"), owner_id,
                    run["analysis_mode"], json.dumps(run["config"], ensure_ascii=False),
                    json.dumps(run["result"], ensure_ascii=False, default=str), run["created_at"],
                ),
            )

    def complete_analysis(self, job_id, run, report):
        if run.get("id") != report.get("run_id") or run.get("id") != report.get("id"):
            raise ValueError("Run and report identifiers must match.")
        with connect(self.database_path) as conn:
            dataset = conn.execute(
                "SELECT owner_id FROM datasets WHERE id=?", (run["dataset_id"],)
            ).fetchone()
            if not dataset:
                raise ValueError("Dataset does not exist.")
            owner_id = dataset["owner_id"]
            job = conn.execute("SELECT dataset_id,owner_id FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not job or job["dataset_id"] != run["dataset_id"] or job["owner_id"] != owner_id:
                raise RuntimeError("The analysis job does not belong to this dataset.")
            conn.execute(
                """INSERT INTO analysis_runs
                (id,dataset_id,job_id,owner_id,analysis_mode,config_json,result_json,created_at)
                VALUES(?,?,?,?,?,?,?,?)""",
                (
                    run["id"], run["dataset_id"], job_id, owner_id, run["analysis_mode"],
                    json.dumps(run["config"], ensure_ascii=False),
                    json.dumps(run["result"], ensure_ascii=False, default=str), run["created_at"],
                ),
            )
            conn.execute(
                """INSERT INTO reports
                (id,run_id,dataset_id,owner_id,title,html_path,pdf_path,xlsx_path,created_at)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    report["id"], report["run_id"], report["dataset_id"], owner_id,
                    report["title"], report.get("html_path"), report.get("pdf_path"),
                    report.get("xlsx_path"), report["created_at"],
                ),
            )
            cursor = conn.execute(
                """UPDATE jobs
                SET status='completed',progress=100,stage='completed',
                    error=NULL,finished_at=?,updated_at=?
                WHERE id=? AND dataset_id=? AND status='running'
                  AND cancel_requested=0""",
                (now_iso(), now_iso(), job_id, run["dataset_id"]),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("The analysis job disappeared before completion.")

    def get_run(self, run_id):
        sql = "SELECT * FROM analysis_runs WHERE id=?"
        params = [run_id]
        if self.owner_id is not None:
            sql += " AND owner_id=?"
            params.append(self.owner_id)
        with connect(self.database_path) as conn:
            row = conn.execute(sql, params).fetchone()
        if not row:
            return None
        item = dict(row)
        item["config"] = json.loads(item.pop("config_json"))
        item["result"] = json.loads(item.pop("result_json"))
        return item

    def list_runs(self, dataset_id=None, limit=100):
        clauses, params = [], []
        if dataset_id:
            clauses.append("dataset_id=?")
            params.append(dataset_id)
        if self.owner_id is not None:
            clauses.append("owner_id=?")
            params.append(self.owner_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with connect(self.database_path) as conn:
            rows = conn.execute(
                "SELECT * FROM analysis_runs" + where +
                " ORDER BY created_at DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            item["config"] = json.loads(item.pop("config_json"))
            item["result"] = json.loads(item.pop("result_json"))
            output.append(item)
        return output

    def delete_run(self, run_id):
        sql = "DELETE FROM analysis_runs WHERE id=?"
        params = [run_id]
        if self.owner_id is not None:
            sql += " AND owner_id=?"
            params.append(self.owner_id)
        with connect(self.database_path) as conn:
            cur = conn.execute(sql, params)
            return cur.rowcount > 0

    def delete_run_and_enqueue_cleanup(self, run_id):
        """Delete one run and journal its filesystem artifacts atomically."""
        if len(str(run_id)) != 32 or any(ch not in "0123456789abcdef" for ch in str(run_id)):
            return False
        with connect(self.database_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            sql = "SELECT id FROM analysis_runs WHERE id=?"
            params = [run_id]
            if self.owner_id is not None:
                sql += " AND owner_id=?"
                params.append(self.owner_id)
            row = conn.execute(sql, params).fetchone()
            if not row:
                return False
            now = now_iso()
            for path_key, relative_path in (
                ("reports", run_id),
                ("runs", f"{run_id}.json"),
            ):
                conn.execute(
                    """INSERT INTO pending_file_cleanup
                       (id,path_key,relative_path,created_at)
                       VALUES(?,?,?,?)""",
                    (uuid.uuid4().hex, path_key, relative_path, now),
                )
            cursor = conn.execute("DELETE FROM analysis_runs WHERE id=?", (run_id,))
            return cursor.rowcount == 1

    def save_report(self, report):
        with connect(self.database_path) as conn:
            dataset = conn.execute(
                "SELECT owner_id FROM datasets WHERE id=?", (report["dataset_id"],)
            ).fetchone()
            if not dataset:
                raise ValueError("Dataset does not exist.")
            owner_id = dataset["owner_id"]
            if self.owner_id is not None and owner_id != self.owner_id:
                raise PermissionError("Dataset is not owned by the authenticated user.")
            conn.execute(
                """INSERT OR REPLACE INTO reports
                (id,run_id,dataset_id,owner_id,title,html_path,pdf_path,xlsx_path,created_at)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    report["id"], report["run_id"], report["dataset_id"], owner_id,
                    report["title"], report.get("html_path"), report.get("pdf_path"),
                    report.get("xlsx_path"), report["created_at"],
                ),
            )

    def get_report_by_run(self, run_id):
        sql = "SELECT * FROM reports WHERE run_id=?"
        params = [run_id]
        if self.owner_id is not None:
            sql += " AND owner_id=?"
            params.append(self.owner_id)
        with connect(self.database_path) as conn:
            row = conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def list_reports(self, limit=100):
        where = " WHERE r.owner_id=?" if self.owner_id is not None else ""
        params = (self.owner_id, limit) if self.owner_id is not None else (limit,)
        with connect(self.database_path) as conn:
            rows = conn.execute(
                "SELECT r.*,d.filename FROM reports r JOIN datasets d ON d.id=r.dataset_id" +
                where + " ORDER BY r.created_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def count_reports(self):
        where = " WHERE owner_id=?" if self.owner_id is not None else ""
        with connect(self.database_path) as conn:
            return int(conn.execute(
                "SELECT COUNT(*) FROM reports" + where,
                self._owner_params(),
            ).fetchone()[0])

    @staticmethod
    def _dataset(row):
        item = dict(row)
        item["profile"] = json.loads(item.pop("profile_json"))
        return item
