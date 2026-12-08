import json

import pytest
from cryptography.fernet import Fernet

from dataflow import tasks
from dataflow.config import Settings
from dataflow.queueing import encrypt_queue_payload


def test_worker_rechecks_source_enablement_before_network_request(monkeypatch):
    key = Fernet.generate_key().decode("ascii")
    settings = Settings(_env_file=None, queue_encryption_key=key)
    payload = encrypt_queue_payload(
        settings,
        json.dumps(
            {
                "source_url": "https://example.com/catalog",
                "hostname": "example.com",
            }
        ),
    )
    monkeypatch.setattr(tasks, "settings", settings)
    monkeypatch.setattr(tasks.store, "claim_run_for_worker", lambda *_args, **_kwargs: "claimed")
    monkeypatch.setattr(tasks.store, "get_enabled_source", lambda *_args: None)

    saved = {}

    def finish_run(_settings, _run_id, _workspace_id, **kwargs):
        saved.update(kwargs)

    monkeypatch.setattr(tasks.store, "finish_run", finish_run)
    monkeypatch.setattr(tasks.store, "record_audit", lambda *_args, **_kwargs: None)

    with pytest.raises(RuntimeError, match="disabled or removed"):
        tasks.execute_extraction.run("run-1", "workspace-1", payload)

    assert saved["status"] == "failed"
    assert "disabled or removed" in saved["error"]
