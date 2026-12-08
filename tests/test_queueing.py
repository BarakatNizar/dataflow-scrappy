import pytest
from cryptography.fernet import Fernet

from dataflow.config import Settings
from dataflow.queueing import (
    CeleryQueue,
    InlineQueue,
    create_queue,
    decrypt_queue_payload,
    encrypt_queue_payload,
)


def test_encrypted_queue_payload_round_trips_without_exposing_source_url():
    settings = Settings(
        _env_file=None,
        queue_encryption_key=Fernet.generate_key().decode("ascii"),
    )
    source_url = "https://example.com/private?token=secret"
    encrypted = encrypt_queue_payload(settings, source_url)
    assert source_url not in encrypted
    assert decrypt_queue_payload(settings, encrypted) == source_url


def test_queue_payload_cannot_be_decrypted_with_a_different_key():
    encrypted_settings = Settings(
        _env_file=None,
        queue_encryption_key=Fernet.generate_key().decode("ascii"),
    )
    wrong_settings = Settings(
        _env_file=None,
        queue_encryption_key=Fernet.generate_key().decode("ascii"),
    )
    encrypted = encrypt_queue_payload(encrypted_settings, "sensitive")
    with pytest.raises(ValueError, match="could not be decrypted"):
        decrypt_queue_payload(wrong_settings, encrypted)


def test_inline_provider_does_not_require_redis_or_encryption_key():
    provider = create_queue(Settings(_env_file=None))
    assert isinstance(provider, InlineQueue)
    assert provider.durable is False


def test_celery_provider_requires_redis_and_encryption_key():
    with pytest.raises(RuntimeError, match="DATAFLOW_QUEUE_REDIS_URL"):
        create_queue(Settings(_env_file=None, queue_backend="celery"))

    with pytest.raises(RuntimeError, match="DATAFLOW_QUEUE_ENCRYPTION_KEY"):
        create_queue(
            Settings(
                _env_file=None,
                queue_backend="celery",
                queue_redis_url="redis://localhost:6379/0",
            )
        )


def test_celery_provider_can_be_constructed_without_connecting_to_redis():
    provider = create_queue(
        Settings(
            _env_file=None,
            queue_backend="celery",
            queue_redis_url="redis://localhost:6379/0",
            queue_encryption_key=Fernet.generate_key().decode("ascii"),
        )
    )
    assert isinstance(provider, CeleryQueue)
    assert provider.durable is True
