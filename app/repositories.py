import json
from .database import connect, now_iso


class ActiveJobLimitReached(RuntimeError):
    """Raised when an atomic job reservation would exceed the configured cap."""

    def __init__(self, limit: int, active_count: int):
        self.limit = int(limit)
        self.active_count = int(active_count)
        super().__init__(
            f"At most {self.limit} analyses can be queued or running at once."
        )


class Repository:
    def __init__(self, database_path):
        self.database_path = database_path

    def create_dataset(self, record):
        with connect(self.database_path) as conn:
            conn.execute("""INSERT INTO datasets(id,filename,stored_name,extension,file_size,sha256,row_count,column_count,created_at,profile_json)
            VALUES(?,?,?,?,?,?,?,?,?,?)""", (record["id"], record["filename"], record["stored_name"], record["extension"], record["file_size"], record["sha256"], record["row_count"], record["column_count"], record["created_at"], json.dumps(record["profile"], ensure_ascii=False)))

    def get_dataset(self, dataset_id):
        with connect(self.database_path) as conn:
            row = conn.execute("SELECT * FROM datasets WHERE id=?", (dataset_id,)).fetchone()
        return self._dataset(row) if row else None

    def list_datasets(self, limit=50, offset=0):
        """Return a bounded dataset slice; never deserialize the entire library."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("Dataset page limit must be an integer between 1 and 100.")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("Dataset offset must be a non-negative integer.")
        with connect(self.database_path) as conn:
            rows = conn.execute(
                "SELECT * FROM datasets ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [self._dataset(row) for row in rows]

    def list_datasets_page(self, page=1, per_page=25):
        """Return one bounded, consistently counted dataset-library page."""
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            raise ValueError("Dataset page must be a positive integer.")
        if isinstance(per_page, bool) or not isinstance(per_page, int) or not 1 <= per_page <= 100:
            raise ValueError("Datasets per page must be an integer between 1 and 100.")

        with connect(self.database_path) as conn:
            # Keep the total and page rows on one SQLite read snapshot.
            conn.execute("BEGIN")
            total = int(conn.execute("SELECT COUNT(*) FROM datasets").fetchone()[0])
            total_pages = max(1, (total + per_page - 1) // per_page)
            actual_page = min(page, total_pages)
            offset = (actual_page - 1) * per_page
            rows = conn.execute(
                "SELECT * FROM datasets ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (per_page, offset),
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
        with connect(self.database_path) as conn:
            cur = conn.execute("DELETE FROM datasets WHERE id=?", (dataset_id,))
            return cur.rowcount > 0

    def create_job(self, job, *, max_active_jobs=None):
        """Insert a job, optionally reserving one active slot atomically.

        ``BEGIN IMMEDIATE`` obtains SQLite's reserved write lock before the
        active-job count is read. Every process using this database therefore
        serializes the count-and-insert sequence; concurrent requests cannot
        all observe the same free slot and overbook the queue.
        """
        with connect(self.database_path) as conn:
            if max_active_jobs is not None:
                try:
                    limit = int(max_active_jobs)
                except (TypeError, ValueError) as exc:
                    raise ValueError("max_active_jobs must be a positive integer.") from exc
                if isinstance(max_active_jobs, bool) or limit < 1 or str(limit) != str(max_active_jobs).strip():
                    raise ValueError("max_active_jobs must be a positive integer.")

                # This must happen before the SELECT, not immediately before
                # INSERT, otherwise two workers can both reserve the final slot.
                conn.execute("BEGIN IMMEDIATE")
                active_count = conn.execute(
                    "SELECT COUNT(*) FROM jobs WHERE status IN ('queued', 'running')"
                ).fetchone()[0]
                if active_count >= limit:
                    raise ActiveJobLimitReached(limit, active_count)

            conn.execute(
                "INSERT INTO jobs(id,dataset_id,status,progress,stage,config_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    job["id"],
                    job["dataset_id"],
                    job["status"],
                    job.get("progress", 0),
                    job.get("stage", "queued"),
                    json.dumps(job["config"]),
                    job["created_at"],
                    job["updated_at"],
                ),
            )

    def count_active_jobs(self):
        """Return the current number of queued or running analysis jobs."""
        with connect(self.database_path) as conn:
            return int(
                conn.execute(
                    "SELECT COUNT(*) FROM jobs WHERE status IN ('queued', 'running')"
                ).fetchone()[0]
            )

    def update_job(self, job_id, **fields):
        allowed = {"status", "progress", "stage", "error"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        updates["updated_at"] = now_iso()
        sql = ",".join(f"{key}=?" for key in updates)
        with connect(self.database_path) as conn:
            conn.execute(f"UPDATE jobs SET {sql} WHERE id=?", (*updates.values(), job_id))

    def get_job(self, job_id):
        with connect(self.database_path) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["config"] = json.loads(item.pop("config_json"))
        return item

    def list_jobs(self, limit=50):
        with connect(self.database_path) as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["config"] = json.loads(item.pop("config_json"))
            result.append(item)
        return result

    def save_run(self, run):
        with connect(self.database_path) as conn:
            conn.execute("INSERT INTO analysis_runs(id,dataset_id,job_id,analysis_mode,config_json,result_json,created_at) VALUES(?,?,?,?,?,?,?)", (run["id"], run["dataset_id"], run.get("job_id"), run["analysis_mode"], json.dumps(run["config"], ensure_ascii=False), json.dumps(run["result"], ensure_ascii=False, default=str), run["created_at"]))

    def complete_analysis(self, job_id, run, report):
        """Atomically persist a completed run, report and job status.

        The report files must already have been fully generated and promoted
        from their staging locations before this transaction is committed.
        If any insert or the job-state update fails, the entire transaction is
        rolled back and the caller removes the promoted filesystem artifacts.
        """
        if run.get("id") != report.get("run_id") or run.get("id") != report.get("id"):
            raise ValueError("Run and report identifiers must match.")
        with connect(self.database_path) as conn:
            conn.execute(
                """INSERT INTO analysis_runs
                (id,dataset_id,job_id,analysis_mode,config_json,result_json,created_at)
                VALUES(?,?,?,?,?,?,?)""",
                (
                    run["id"],
                    run["dataset_id"],
                    job_id,
                    run["analysis_mode"],
                    json.dumps(run["config"], ensure_ascii=False),
                    json.dumps(run["result"], ensure_ascii=False, default=str),
                    run["created_at"],
                ),
            )
            conn.execute(
                """INSERT INTO reports
                (id,run_id,dataset_id,title,html_path,pdf_path,xlsx_path,created_at)
                VALUES(?,?,?,?,?,?,?,?)""",
                (
                    report["id"],
                    report["run_id"],
                    report["dataset_id"],
                    report["title"],
                    report.get("html_path"),
                    report.get("pdf_path"),
                    report.get("xlsx_path"),
                    report["created_at"],
                ),
            )
            cursor = conn.execute(
                """UPDATE jobs
                SET status='completed', progress=100, stage='completed',
                    error=NULL, updated_at=?
                WHERE id=?""",
                (now_iso(), job_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("The analysis job disappeared before completion.")

    def get_run(self, run_id):
        with connect(self.database_path) as conn:
            row = conn.execute("SELECT * FROM analysis_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["config"] = json.loads(item.pop("config_json"))
        item["result"] = json.loads(item.pop("result_json"))
        return item

    def list_runs(self, dataset_id=None, limit=100):
        with connect(self.database_path) as conn:
            if dataset_id:
                rows = conn.execute("SELECT * FROM analysis_runs WHERE dataset_id=? ORDER BY created_at DESC LIMIT ?", (dataset_id, limit)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM analysis_runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            item["config"] = json.loads(item.pop("config_json"))
            item["result"] = json.loads(item.pop("result_json"))
            output.append(item)
        return output

    def delete_run(self, run_id):
        with connect(self.database_path) as conn:
            cur = conn.execute("DELETE FROM analysis_runs WHERE id=?", (run_id,))
            return cur.rowcount > 0

    def save_report(self, report):
        with connect(self.database_path) as conn:
            conn.execute("INSERT OR REPLACE INTO reports(id,run_id,dataset_id,title,html_path,pdf_path,xlsx_path,created_at) VALUES(?,?,?,?,?,?,?,?)", (report["id"], report["run_id"], report["dataset_id"], report["title"], report.get("html_path"), report.get("pdf_path"), report.get("xlsx_path"), report["created_at"]))

    def get_report_by_run(self, run_id):
        with connect(self.database_path) as conn:
            row = conn.execute("SELECT * FROM reports WHERE run_id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def list_reports(self, limit=100):
        with connect(self.database_path) as conn:
            rows = conn.execute("SELECT r.*, d.filename FROM reports r JOIN datasets d ON d.id=r.dataset_id ORDER BY r.created_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def count_reports(self):
        with connect(self.database_path) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0])

    @staticmethod
    def _dataset(row):
        item = dict(row)
        item["profile"] = json.loads(item.pop("profile_json"))
        return item
