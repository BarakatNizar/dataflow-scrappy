from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from dataflow.config import Settings
from dataflow.main import create_app

PASSWORD = "a-very-long-test-password-value"


def make_settings(tmp_path, **overrides):
    values = {
        "_env_file": None,
        "database_path": str(tmp_path / "api.sqlite3"),
        "allowed_hosts": ["example.com"],
        "dashboard_username": "operator",
        "dashboard_password": PASSWORD,
        "queue_encryption_key": Fernet.generate_key().decode("ascii"),
        "secure_cookies": False,
        "trusted_origins": ["http://localhost:3000"],
    }
    values.update(overrides)
    return Settings(**values)


def make_client(settings):
    return TestClient(create_app(settings))


def sign_in(client, username="operator", password=PASSWORD):
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )


def test_authentication_bootstraps_owner_and_protects_workspace_routes(tmp_path):
    with make_client(make_settings(tmp_path)) as client:
        assert client.get("/api/v1/overview").status_code == 401
        assert client.post(
            "/api/v1/auth/login",
            json={"username": "operator", "password": "wrong"},
        ).status_code == 401

        response = sign_in(client)
        assert response.status_code == 200
        assert response.json() == {"username": "operator"}
        assert "httponly" in response.headers["set-cookie"].lower()
        assert "samesite=lax" in response.headers["set-cookie"].lower()

        identity = client.get("/api/v1/auth/me").json()
        assert identity["username"] == "operator"
        assert identity["role"] == "owner"
        assert identity["workspace_id"]
        assert len(identity["workspaces"]) == 1
        assert client.get("/api/v1/overview").status_code == 200

        client.post("/api/v1/auth/logout")
        assert client.get("/api/v1/auth/me").status_code == 401


def test_password_change_keeps_current_session_and_revokes_other_sessions(tmp_path):
    settings = make_settings(tmp_path)
    with make_client(settings) as first, make_client(settings) as second:
        assert sign_in(first).status_code == 200
        assert sign_in(second).status_code == 200

        changed = first.post(
            "/api/v1/auth/change-password",
            json={
                "current_password": PASSWORD,
                "new_password": "updated-password-long-enough",
            },
        )
        assert changed.status_code == 200
        assert first.get("/api/v1/auth/me").status_code == 200
        assert second.get("/api/v1/auth/me").status_code == 401

    with make_client(settings) as next_login:
        assert sign_in(next_login, password="updated-password-long-enough").status_code == 200
        assert sign_in(next_login, password=PASSWORD).status_code == 401


def test_login_rate_limit_is_persisted_per_account_and_client(tmp_path):
    with make_client(make_settings(tmp_path)) as client:
        for _ in range(5):
            response = sign_in(client, password="wrong-password")
            assert response.status_code == 401
        blocked = sign_in(client)
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) > 0


def test_sources_are_workspace_scoped_and_can_be_disabled(tmp_path):
    with make_client(make_settings(tmp_path)) as client:
        sign_in(client)
        sources = client.get("/api/v1/sources").json()
        assert len(sources) == 1
        source_id = sources[0]["id"]
        disabled = client.patch(f"/api/v1/sources/{source_id}?enabled=false")
        assert disabled.status_code == 200
        assert client.get("/api/v1/sources").json()[0]["enabled"] is False


def test_extraction_is_saved_and_readable_from_workspace_history(tmp_path, monkeypatch):
    async def fake_collect(url, allowed_hostname, settings):
        return {
            "content_type": "application/json",
            "upstream_status": 200,
            "data": {"items": [{"id": "p-1", "name": "Sample"}]},
        }

    monkeypatch.setattr("dataflow.main.collect", fake_collect)
    with make_client(make_settings(tmp_path)) as client:
        sign_in(client)
        response = client.post(
            "/api/v1/extractions",
            json={"url": "https://example.com/catalog?api_key=private"},
        )
        assert response.status_code == 201
        created = response.json()
        assert created["status"] == "succeeded"
        assert created["source_url"].endswith("api_key=%5BREDACTED%5D")

        history = client.get("/api/v1/extractions").json()
        assert history["total"] == 1
        assert history["items"][0]["id"] == created["id"]

        detail = client.get("/api/v1/extractions/" + created["id"])
        assert detail.json()["data"]["items"][0]["name"] == "Sample"


def test_extraction_endpoint_enforces_workspace_quota(tmp_path, monkeypatch):
    async def fake_collect(url, allowed_hostname, settings):
        return {
            "content_type": "application/json",
            "upstream_status": 200,
            "data": {"ok": True},
        }

    monkeypatch.setattr("dataflow.main.collect", fake_collect)
    settings = make_settings(tmp_path, max_extractions_per_minute=1)

    with make_client(settings) as client:
        assert sign_in(client).status_code == 200
        first = client.post(
            "/api/v1/extractions",
            json={"url": "https://example.com/catalog"},
        )
        assert first.status_code == 201

        limited = client.post(
            "/api/v1/extractions",
            json={"url": "https://example.com/catalog"},
        )
        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) >= 1
        assert client.get("/api/v1/extractions").json()["total"] == 1


def test_extraction_requires_an_enabled_source(tmp_path):
    with make_client(make_settings(tmp_path)) as client:
        sign_in(client)
        response = client.post(
            "/api/v1/extractions",
            json={"url": "https://not-allowlisted.example/data"},
        )
        assert response.status_code == 403


def test_workspace_creation_switching_and_isolation(tmp_path):
    with make_client(make_settings(tmp_path)) as client:
        sign_in(client)
        first_workspace = client.get("/api/v1/auth/me").json()["workspace_id"]
        assert len(client.get("/api/v1/sources").json()) == 1

        created = client.post("/api/v1/workspaces", json={"name": "Research"})
        assert created.status_code == 201
        second_workspace = created.json()["id"]
        assert second_workspace != first_workspace
        assert client.get("/api/v1/sources").json() == []
        assert client.get("/api/v1/extractions").json()["total"] == 0

        switched = client.post(f"/api/v1/workspaces/{first_workspace}/switch")
        assert switched.status_code == 200
        assert len(client.get("/api/v1/sources").json()) == 1

        unavailable = client.post("/api/v1/workspaces/not-a-member/switch")
        assert unavailable.status_code == 404


def test_workspace_admin_can_manage_members_and_audit(tmp_path):
    with make_client(make_settings(tmp_path)) as client:
        sign_in(client)
        created = client.post(
            "/api/v1/members",
            json={
                "username": "jane",
                "display_name": "Jane Doe",
                "password": "another-long-password",
                "role": "member",
            },
        )
        assert created.status_code == 201
        assert created.json()["role"] == "member"
        membership_id = created.json()["membership_id"]

        members = client.get("/api/v1/members").json()
        assert {member["username"] for member in members} == {"operator", "jane"}
        owner_membership_id = next(
            member["membership_id"] for member in members if member["role"] == "owner"
        )

        promoted = client.patch(
            f"/api/v1/members/{membership_id}",
            json={"role": "admin"},
        )
        assert promoted.status_code == 200

        with make_client(make_settings(tmp_path)) as admin_client:
            assert sign_in(admin_client, "jane", "another-long-password").status_code == 200
            cannot_demote_owner = admin_client.patch(
                f"/api/v1/members/{owner_membership_id}",
                json={"role": "member"},
            )
            assert cannot_demote_owner.status_code == 403
            cannot_remove_owner = admin_client.delete(
                f"/api/v1/members/{owner_membership_id}"
            )
            assert cannot_remove_owner.status_code == 403

        events = client.get("/api/v1/audit").json()
        assert events["total"] >= 2
        assert any(event["action"] == "member.added" for event in events["items"])

        removed = client.delete(f"/api/v1/members/{membership_id}")
        assert removed.status_code == 200


def test_api_keys_are_scoped_and_revocable(tmp_path):
    with make_client(make_settings(tmp_path)) as client:
        sign_in(client)
        created = client.post(
            "/api/v1/api-keys",
            json={
                "name": "Read integration",
                "scopes": ["extractions:read"],
                "expires_in_days": 30,
            },
        )
        assert created.status_code == 201
        raw_key = created.json()["key"]
        assert raw_key.startswith("df_live_")

        response = client.get(
            "/api/v1/overview",
            headers={"Authorization": f"Bearer {raw_key}"},
        )
        assert response.status_code == 200

        denied = client.post(
            "/api/v1/extractions",
            headers={"Authorization": f"Bearer {raw_key}"},
            json={"url": "https://example.com/catalog"},
        )
        assert denied.status_code == 403

        key_id = created.json()["id"]
        revoked = client.delete(f"/api/v1/api-keys/{key_id}")
        assert revoked.status_code == 200
        assert client.get(
            "/api/v1/overview",
            headers={"Authorization": f"Bearer {raw_key}"},
        ).status_code == 401


def test_member_cannot_access_administrative_routes(tmp_path):
    settings = make_settings(tmp_path)
    with make_client(settings) as owner:
        sign_in(owner)
        created = owner.post(
            "/api/v1/members",
            json={
                "username": "member",
                "display_name": "Regular Member",
                "password": "another-long-password",
                "role": "member",
            },
        )
        assert created.status_code == 201

    with make_client(settings) as member:
        assert sign_in(member, "member", "another-long-password").status_code == 200
        assert member.get("/api/v1/members").status_code == 403
        assert member.get("/api/v1/audit").status_code == 403
        assert member.get("/api/v1/api-keys").status_code == 403


def test_state_changing_requests_reject_untrusted_origins(tmp_path):
    with make_client(make_settings(tmp_path)) as client:
        response = client.post(
            "/api/v1/auth/login",
            headers={"Origin": "https://attacker.example", "Host": "localhost"},
            json={"username": "operator", "password": PASSWORD},
        )
        assert response.status_code == 403


def test_queue_backend_returns_accepted_and_persists_queued_run(tmp_path, monkeypatch):
    class FakeDurableQueue:
        name = "fake-celery"
        durable = True

        def enqueue(self, **_kwargs):
            return "task-123"

    monkeypatch.setattr("dataflow.main.create_queue", lambda _settings: FakeDurableQueue())
    with make_client(make_settings(tmp_path)) as client:
        sign_in(client)
        response = client.post(
            "/api/v1/extractions",
            json={"url": "https://example.com/catalog"},
        )
        assert response.status_code == 202
        assert response.json()["status"] == "queued"
        assert client.get("/api/v1/extractions").json()["items"][0]["status"] == "queued"
        cannot_delete = client.delete("/api/v1/extractions/" + response.json()["id"])
        assert cannot_delete.status_code == 409
