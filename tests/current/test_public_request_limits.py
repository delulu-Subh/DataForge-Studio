def test_public_rate_limit_covers_non_api_mutations(isolated_app_factory):
    app = isolated_app_factory({
        "ACCESS_MODE": "public",
        "PUBLIC_API_REQUESTS_PER_MINUTE": 1,
        "CSRF_ENABLED": False,
        "ENVIRONMENT": "development",
    })
    client = app.test_client()

    first = client.post("/not-an-api-route")
    second = client.post("/not-an-api-route")

    assert first.status_code == 404
    assert second.status_code == 429
    assert second.get_json()["error"] == "public_request_rate_limited"
