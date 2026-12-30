#!/usr/bin/env python3
"""End-to-end smoke test against the deployed DataForge public demo.

The test creates one isolated guest workspace, uploads a tiny synthetic CSV,
profiles it, runs the default analysis, verifies report exports, and deletes
the test dataset (including its analysis runs) before exiting.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import re
import sys
import time
import uuid
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener


BASE_URL = os.environ.get(
    "DATAFORGE_BASE_URL",
    "https://dataforge-studio-vr0x.onrender.com",
).rstrip("/")
CSV_CONTENT = (
    "record_id,age,annual_income,account_balance,transactions_30d,region,customer_segment,converted\n"
    "DF001,24,32000,850,12,East,New,0\n"
    "DF002,31,54000,2100,24,West,Regular,1\n"
    "DF003,45,78000,6400,31,South,Premium,1\n"
    "DF004,29,46000,1250,18,East,Regular,0\n"
    "DF005,52,92000,8800,42,North,Premium,1\n"
    "DF006,38,67000,3900,27,West,Regular,0\n"
    "DF007,26,35000,600,9,South,New,0\n"
    "DF008,41,81000,7200,35,East,Premium,1\n"
    "DF009,34,59000,2700,21,North,Regular,0\n"
    "DF010,57,105000,12400,48,West,Premium,1\n"
    "DF011,23,29000,400,7,North,New,0\n"
    "DF012,47,86000,7900,38,South,Premium,1\n"
).encode("utf-8")


class SmokeFailure(RuntimeError):
    pass


class CsrfParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.token = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "meta":
            return
        attributes = dict(attrs)
        if attributes.get("name") == "csrf-token":
            self.token = attributes.get("content") or ""


class Client:
    def __init__(self) -> None:
        self.cookies = http.cookiejar.CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.cookies))

    def request(
        self,
        path: str,
        *,
        method: str = "GET",
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: int = 60,
        expected: tuple[int, ...] = (200,),
    ) -> tuple[bytes, dict[str, str], int]:
        request = Request(
            BASE_URL + path,
            data=data,
            headers=headers or {},
            method=method,
        )
        try:
            with self.opener.open(request, timeout=timeout) as response:
                body = response.read()
                status = response.status
                response_headers = dict(response.headers.items())
        except HTTPError as exc:
            detail = exc.read(4096).decode("utf-8", "replace")
            raise SmokeFailure(
                f"{method} {path} returned HTTP {exc.code}: {detail}"
            ) from exc
        except (URLError, TimeoutError) as exc:
            raise SmokeFailure(f"{method} {path} failed: {exc}") from exc
        if status not in expected:
            preview = body[:4096].decode("utf-8", "replace")
            raise SmokeFailure(
                f"{method} {path} returned HTTP {status}, expected {expected}: {preview}"
            )
        return body, response_headers, status

    def json(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: dict | None = None,
        csrf: str = "",
        expected: tuple[int, ...] = (200,),
    ) -> dict:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if csrf:
            headers["X-CSRFToken"] = csrf
        body, response_headers, _ = self.request(
            path,
            method=method,
            data=data,
            headers=headers,
            expected=expected,
        )
        if "application/json" not in response_headers.get("Content-Type", ""):
            raise SmokeFailure(f"{path} did not return JSON")
        return json.loads(body.decode("utf-8"))


def main() -> int:
    client = Client()
    csrf = ""
    dataset_id = ""
    job_id = ""
    passed: list[str] = []
    try:
        # Render Free services can spin down. Probe readiness with bounded retries.
        last_error: Exception | None = None
        for attempt in range(8):
            try:
                body, headers, _ = client.request("/ready", timeout=75)
                ready = json.loads(body.decode("utf-8"))
                if ready.get("status") != "ready":
                    raise SmokeFailure(f"Readiness endpoint not ready: {ready}")
                passed.append("live readiness and writable database/storage")
                break
            except Exception as exc:
                last_error = exc
                if attempt == 7:
                    raise
                time.sleep(8)
        else:
            raise SmokeFailure(f"Readiness failed: {last_error}")

        home, _, _ = client.request("/", timeout=75)
        parser = CsrfParser()
        parser.feed(home.decode("utf-8", "replace"))
        csrf = parser.token
        if not csrf:
            raise SmokeFailure("Landing page did not provide a CSRF token")
        passed.append("public landing page and guest session")

        datasets_page, _, _ = client.request("/datasets")
        if b"Upload a dataset" not in datasets_page:
            raise SmokeFailure("Dataset upload page did not render")
        passed.append("dataset upload page")

        boundary = "----DataForgeSmoke" + uuid.uuid4().hex
        multipart = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="dataforge-smoke.csv"\r\n'
            "Content-Type: text/csv\r\n\r\n"
        ).encode("ascii") + CSV_CONTENT + f"\r\n--{boundary}--\r\n".encode("ascii")
        body, response_headers, status = client.request(
            "/api/v1/datasets/upload",
            method="POST",
            data=multipart,
            headers={
                "Accept": "application/json",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "X-CSRFToken": csrf,
            },
            expected=(201,),
        )
        upload = json.loads(body.decode("utf-8"))
        dataset = upload.get("dataset") or {}
        dataset_id = str(dataset.get("id") or "")
        if not re.fullmatch(r"[0-9a-f]{32}", dataset_id):
            raise SmokeFailure(f"Upload did not return a valid dataset ID: {upload}")
        if dataset.get("row_count") != 12 or dataset.get("column_count") != 8:
            raise SmokeFailure(f"Unexpected uploaded profile dimensions: {dataset}")
        next_url = upload.get("next_url", "")
        if not next_url.startswith(f"/datasets/{dataset_id}"):
            raise SmokeFailure(f"Unexpected upload redirect target: {next_url}")
        passed.append("CSV multipart upload and 12×8 data profiling")

        preview = client.json(f"/api/v1/datasets/{dataset_id}/preview?offset=0&limit=5")
        if "records" not in preview and "rows" not in preview:
            raise SmokeFailure(f"Dataset preview response lacks records: {preview}")
        passed.append("dataset preview API")

        default_config = client.json(f"/api/v1/datasets/{dataset_id}/default-config")
        config = default_config.get("config")
        if not isinstance(config, dict):
            raise SmokeFailure(f"Default analysis configuration missing: {default_config}")
        started = client.json(
            "/api/v1/analysis",
            method="POST",
            payload={"dataset_id": dataset_id, "config": config},
            csrf=csrf,
            expected=(202,),
        )
        job_id = str(started.get("job_id") or "")
        if not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise SmokeFailure(f"Analysis submission did not return a valid job ID: {started}")
        passed.append("analysis job accepted")

        run_id = ""
        deadline = time.monotonic() + 540
        while time.monotonic() < deadline:
            job_payload = client.json(f"/api/v1/jobs/{job_id}")
            job = job_payload.get("job") or {}
            state = job.get("status")
            if state in {"failed", "cancelled", "timed_out"}:
                raise SmokeFailure(
                    f"Analysis job ended as {state}: {job.get('error') or job}"
                )
            if state == "completed" and job.get("run_id"):
                run_id = str(job["run_id"])
                break
            time.sleep(2)
        if not run_id:
            raise SmokeFailure("Analysis job did not complete within 9 minutes")
        if not re.fullmatch(r"[0-9a-f]{32}", run_id):
            raise SmokeFailure(f"Analysis returned an invalid run ID: {run_id}")
        passed.append("analysis execution completed")

        report_response = client.json(f"/api/v1/reports/{run_id}")
        report = report_response.get("report")
        if not isinstance(report, dict) or not report.get("sections"):
            raise SmokeFailure(f"Generated report is missing content: {report_response}")
        passed.append("report retrieval and non-empty report sections")

        for kind, expected_type in (
            ("html", "text/html"),
            ("pdf", "application/pdf"),
            ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ("findings-csv", "text/csv"),
        ):
            output, output_headers, _ = client.request(
                f"/api/v1/reports/{run_id}/download/{kind}",
                timeout=60,
            )
            actual_type = output_headers.get("Content-Type", "")
            if expected_type not in actual_type:
                raise SmokeFailure(
                    f"{kind} export content type mismatch: {actual_type}"
                )
            if len(output) < 100:
                raise SmokeFailure(f"{kind} export is unexpectedly small ({len(output)} bytes)")
            if kind == "pdf" and not output.startswith(b"%PDF-"):
                raise SmokeFailure("PDF export does not have a PDF signature")
            if kind == "xlsx" and not output.startswith(b"PK"):
                raise SmokeFailure("Excel export is not a ZIP-based XLSX file")
            passed.append(f"{kind.upper()} export ({len(output)} bytes)")

    finally:
        # Remove the synthetic dataset; dataset deletion cascades through reports/runs.
        if dataset_id and csrf:
            cleanup_error = None
            # Stop an unfinished job before deleting its dataset.
            if job_id:
                try:
                    current_job = client.json(f"/api/v1/jobs/{job_id}").get("job", {})
                    if current_job.get("status") in {"queued", "running"}:
                        client.json(
                            f"/api/v1/jobs/{job_id}/cancel",
                            method="POST",
                            csrf=csrf,
                            expected=(202,),
                        )
                        for _ in range(20):
                            current_job = client.json(f"/api/v1/jobs/{job_id}").get("job", {})
                            if current_job.get("status") not in {"queued", "running"}:
                                break
                            time.sleep(2)
                except SmokeFailure as exc:
                    print(f"WARNING: job cancellation was not confirmed: {exc}", file=sys.stderr)
            for attempt in range(12):
                try:
                    result = client.json(
                        f"/api/v1/datasets/{dataset_id}",
                        method="DELETE",
                        csrf=csrf,
                    )
                    if result.get("deleted") is True:
                        passed.append("test dataset and generated artifacts cleaned up")
                        cleanup_error = None
                        break
                    cleanup_error = f"unexpected cleanup response: {result}"
                except SmokeFailure as exc:
                    cleanup_error = str(exc)
                    if "HTTP 409" in cleanup_error or "dataset_jobs_cancelling" in cleanup_error:
                        time.sleep(3)
                        continue
                    break
            if cleanup_error:
                print(f"WARNING: test cleanup was not confirmed: {cleanup_error}", file=sys.stderr)

    print("LIVE DATAFORGE SMOKE TEST")
    print(f"Target: {BASE_URL}")
    for item in passed:
        print(f"PASS: {item}")
    if dataset_id and "test dataset and generated artifacts cleaned up" not in passed:
        return 1
    if len(passed) < 8 or "analysis execution completed" not in passed:
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
