from __future__ import annotations

from types import SimpleNamespace

import pytest
from aiohttp import web

from rifted.api import AUTH_MAX_FAILURES, ApiServer


def make_server() -> ApiServer:
    bot = SimpleNamespace(config=SimpleNamespace(api_key="test-key"))
    return ApiServer(bot)  # type: ignore[arg-type]


async def ok_handler(_request):
    return web.Response(status=200, text="ok")


def make_request(*, headers: dict[str, str] | None = None, remote: str = "1.2.3.4"):
    return SimpleNamespace(
        path="/api/plugin/test",
        headers=headers or {},
        remote=remote,
    )


@pytest.mark.asyncio
async def test_missing_key_is_rejected():
    server = make_server()
    response = await server._auth_middleware(make_request(), ok_handler)

    assert response.status == 401


@pytest.mark.asyncio
async def test_wrong_key_is_rejected():
    server = make_server()
    response = await server._auth_middleware(
        make_request(headers={"X-API-Key": "wrong"}), ok_handler
    )

    assert response.status == 401


@pytest.mark.asyncio
async def test_x_api_key_header_is_accepted():
    server = make_server()
    response = await server._auth_middleware(
        make_request(headers={"X-API-Key": "test-key"}), ok_handler
    )

    assert response.status == 200


@pytest.mark.asyncio
async def test_authorization_bearer_is_accepted():
    server = make_server()
    response = await server._auth_middleware(
        make_request(headers={"Authorization": "Bearer test-key"}), ok_handler
    )

    assert response.status == 200


@pytest.mark.asyncio
async def test_authorization_bearer_is_case_insensitive():
    server = make_server()
    response = await server._auth_middleware(
        make_request(headers={"Authorization": "bearer test-key"}), ok_handler
    )

    assert response.status == 200


@pytest.mark.asyncio
async def test_repeated_bad_keys_are_blocked_with_429():
    server = make_server()

    for _ in range(AUTH_MAX_FAILURES):
        response = await server._auth_middleware(
            make_request(headers={"X-API-Key": "wrong"}), ok_handler
        )
        assert response.status == 401

    blocked = await server._auth_middleware(
        make_request(headers={"X-API-Key": "wrong"}), ok_handler
    )
    assert blocked.status == 429


@pytest.mark.asyncio
async def test_valid_key_clears_the_failure_counter():
    server = make_server()

    for _ in range(5):
        response = await server._auth_middleware(
            make_request(headers={"X-API-Key": "wrong"}), ok_handler
        )
        assert response.status == 401

    valid = await server._auth_middleware(
        make_request(headers={"X-API-Key": "test-key"}), ok_handler
    )
    assert valid.status == 200

    # The counter was reset, so a fresh run of failures still gets 401 first.
    for _ in range(AUTH_MAX_FAILURES):
        response = await server._auth_middleware(
            make_request(headers={"X-API-Key": "wrong"}), ok_handler
        )
        assert response.status == 401


@pytest.mark.asyncio
async def test_valid_key_works_even_while_the_ip_is_blocked():
    server = make_server()

    for _ in range(AUTH_MAX_FAILURES + 1):
        await server._auth_middleware(
            make_request(headers={"X-API-Key": "wrong"}), ok_handler
        )
    assert server._auth_blocked

    valid = await server._auth_middleware(
        make_request(headers={"X-API-Key": "test-key"}), ok_handler
    )
    assert valid.status == 200
    assert not server._auth_blocked
