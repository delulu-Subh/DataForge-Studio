from app.web import (
    _login_bucket,
    _login_ip_bucket,
    _login_locked,
    _record_login_failure,
)


def test_login_throttle_aggregates_failures_across_email_addresses(isolated_app_factory):
    app = isolated_app_factory()
    with app.test_request_context(
        "/login",
        environ_base={"REMOTE_ADDR": "203.0.113.88"},
    ):
        ip_bucket = _login_ip_bucket()
        # Distinct email strings do not bypass the per-IP aggregate threshold.
        for index in range(30):
            bucket = _login_bucket(f"unknown-{index}@example.invalid")
            assert not _login_locked(bucket, ip_bucket)
            _record_login_failure(bucket, ip_bucket)

        assert _login_locked(
            _login_bucket("a-different-address@example.invalid"),
            ip_bucket,
        )


def test_login_throttle_still_applies_per_email(isolated_app_factory):
    app = isolated_app_factory()
    with app.test_request_context(
        "/login",
        environ_base={"REMOTE_ADDR": "203.0.113.89"},
    ):
        ip_bucket = _login_ip_bucket()
        bucket = _login_bucket("victim@example.invalid")
        for _ in range(8):
            _record_login_failure(bucket, ip_bucket)
        assert _login_locked(bucket, ip_bucket)
