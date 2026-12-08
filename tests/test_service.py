import pytest

from dataflow import service
from dataflow.config import Settings


@pytest.mark.asyncio
async def test_collect_passes_validated_addresses_to_the_http_connector(monkeypatch):
    observed = {}

    def resolve(hostname: str) -> list[str]:
        assert hostname == "example.com"
        return ["93.184.216.34"]

    async def extract(url, settings, hostname, addresses):
        observed.update(
            {
                "url": url,
                "hostname": hostname,
                "addresses": addresses,
            }
        )
        return {"content_type": "application/json", "data": {"ok": True}}

    monkeypatch.setattr(service, "resolve_public_addresses", resolve)
    monkeypatch.setattr(service, "extract_url", extract)
    result = await service.collect(
        "https://example.com/catalog",
        "example.com",
        Settings(_env_file=None),
    )

    assert result["data"] == {"ok": True}
    assert observed["addresses"] == ["93.184.216.34"]
    assert observed["hostname"] == "example.com"


@pytest.mark.asyncio
async def test_collect_rejects_mismatch_before_request(monkeypatch):
    async def should_not_extract(*_args, **_kwargs):
        raise AssertionError("The HTTP fetcher must not be called for a disallowed hostname.")

    monkeypatch.setattr(service, "resolve_public_addresses", lambda _host: ["93.184.216.34"])
    monkeypatch.setattr(service, "extract_url", should_not_extract)

    with pytest.raises(Exception) as error:
        await service.collect(
            "https://sub.example.com/catalog",
            "example.com",
            Settings(_env_file=None),
        )
    assert getattr(error.value, "status_code", None) == 403
