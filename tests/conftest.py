"""Starts the real server on a free port. Tests talk to it from outside, like AccioJob's tests will."""
import os
import socket
import tempfile
import threading
import time

os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tempfile.mkdtemp()}/test.db"

import anyio  # noqa: E402
import httpx  # noqa: E402
import pytest  # noqa: E402
import uvicorn  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402
from mcp.shared._httpx_utils import create_mcp_http_client  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def base_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        assert thread.is_alive(), "server failed to start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join()


class Shopper:
    """A test user that uses the shop only through the MCP server."""

    def __init__(self, base_url: str, token: str):
        self.base_url, self.token = base_url, token
        self.http = httpx.Client(base_url=base_url, headers={"Authorization": f"Bearer {token}"}, timeout=30)

    def session(self, action):
        async def run():
            async with create_mcp_http_client(headers={"Authorization": f"Bearer {self.token}"}) as http:
                async with Client(streamable_http_client(f"{self.base_url}/mcp", http_client=http)) as client:
                    return await action(client)
        return anyio.run(run)

    def raw(self, tool: str, **args):
        async def call(client):
            return await client.call_tool(tool, args)
        return self.session(call)

    def ok(self, tool: str, **args) -> dict:
        result = self.raw(tool, **args)
        assert not result.is_error, result.content[0].text
        return result.structured_content

    def refused(self, tool: str, **args) -> str:
        result = self.raw(tool, **args)
        assert result.is_error, f"should have been refused: {result.structured_content}"
        return result.content[0].text


@pytest.fixture
def shopper(base_url):
    def make(diet="nonveg", allergens=(), city="Bengaluru", budget=None) -> Shopper:
        body = {"diet": diet, "allergens": list(allergens), "city": city}
        if budget:
            body["budget"] = budget
        response = httpx.post(f"{base_url}/api/eval/token", json=body)
        assert response.status_code == 200, response.text
        return Shopper(base_url, response.json()["token"])
    return make
