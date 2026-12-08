from fastapi.testclient import TestClient

from dataflow.config import Settings
from dataflow.main import create_app


def make_client(tmp_path):
    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "api.sqlite3"),
        allowed_hosts=["example.com"],
        dashboard_username="operator",
        dashboard_password="test-password-that-is-long-enough",
        secure_cookies=False,
    )
    return TestClient(create_app(settings))


def sign_in(client):
    return client.post(
        "/api/v1/auth/login",
        json={
            "username": "operator",
            "password": "test-password-that-is-long-enough",
        },
    )


def test_dashboard_requires_login_and_sets_http_only_cookie(tmp_path):
    with make_client(tmp_path) as client:
        assert client.get("/api/v1/overview").status_code == 401
        invalid = client.post(
            "/api/v1/auth/login",
            json={"username": "operator", "password": "wrong"},
        )
        assert invalid.status_code == 401

        response = sign_in(client)
        assert response.status_code == 200
        assert response.json()["username"] == "operator"
        assert client.cookies.get("dataflow_session")
        assert "httponly" in response.headers["set-cookie"].lower()
        assert client.get("/api/v1/auth/me").json() == {"username": "operator"}
        assert client.get("/api/v1/overview").status_code == 200

        client.post("/api/v1/auth/logout")
        assert client.get("/api/v1/auth/me").status_code == 401


def test_login_rate_limit_is_persisted(tmp_path):
    with make_client(tmp_path) as client:
        for _ in range(5):
            response = client.post(
                "/api/v1/auth/login",
                json={"username": "operator", "password": "wrong"},
            )
            assert response.status_code == 401
        blocked = sign_in(client)
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) > 0


def test_sources_can_be_enabled_and_disabled(tmp_path):
    with make_client(tmp_path) as client:
        sign_in(client)
        sources = client.get("/api/v1/sources").json()
        source_id = sources[0]["id"]
        disabled = client.patch(f"/api/v1/sources/{source_id}?enabled=false")
        assert disabled.status_code == 200
        assert client.get("/api/v1/sources").json()[0]["enabled"] == 0


def test_extraction_is_saved_and_readable_from_history(tmp_path, monkeypatch):
    async def fake_collect(url, allowed_hostname, settings):
        return {
            "content_type": "application/json",
            "upstream_status": 200,
            "data": {"items": [{"id": "p-1", "name": "Sample"}]},
        }

    monkeypatch.setattr("dataflow.main.collect", fake_collect)
    with make_client(tmp_path) as client:
        sign_in(client)
        response = client.post(
            "/api/v1/extractions",
            json={"url": "https://example.com/catalog"},
        )
        assert response.status_code == 201
        created = response.json()
        assert created["status"] == "succeeded"
        assert created["data"]["items"][0]["id"] == "p-1"

        history = client.get("/api/v1/extractions")
        assert history.status_code == 200
        assert history.json()["total"] == 1
        assert history.json()["items"][0]["id"] == created["id"]

        detail = client.get("/api/v1/extractions/" + created["id"])
        assert detail.json()["data"]["items"][0]["name"] == "Sample"


def test_extraction_requires_an_enabled_source(tmp_path):
    with make_client(tmp_path) as client:
        sign_in(client)
        response = client.post(
            "/api/v1/extractions",
            json={"url": "https://not-allowlisted.example/data"},
        )
        assert response.status_code == 403


def test_login_rejects_cross_origin_state_changes(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post(
            "/api/v1/auth/login",
            headers={"Origin": "https://attacker.example", "Host": "localhost"},
            json={"username": "operator", "password": "test-password-that-is-long-enough"},
        )
        assert response.status_code == 403
