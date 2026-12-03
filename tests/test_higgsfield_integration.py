"""Exercise Director HTTP, a real loopback callback, and protected MCP wire fixtures."""
import io
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from director.higgsfield_oauth import HiggsfieldOAuth
from director.server import LocalServer
from director.studio import RemoteMCP


RESOURCE = "https://mcp.higgsfield.ai/mcp"
ISSUER = "https://higgsfield.ai/_clerk"
CLIENT_ID = "https://director.example.test/auth/client-metadata.json"
ROUTE = "/api/studio/higgsfield"


class FixtureResponse(io.BytesIO):
    def __init__(self, data, headers=None):
        super().__init__(json.dumps(data).encode("utf-8"))
        self.headers = headers or {"Content-Type": "application/json"}


class ProtectedHiggsfieldHTTP(unittest.TestCase):
    def test_oauth_callback_refresh_and_mcp_workspace_read_over_director_http(self):
        with socket.socket() as port:
            port.bind(("127.0.0.1", 0))
            redirect = f"http://127.0.0.1:{port.getsockname()[1]}/oauth/higgsfield/callback"
        clock = [100.0]
        token_calls, mcp_calls = [], []
        first_access, second_access = "fixture-access-token-a", "fixture-access-token-b"
        first_refresh, second_refresh = "fixture-refresh-token-a", "fixture-refresh-token-b"

        class TokenFixture:
            def open(self, request, timeout):
                assert request.full_url == ISSUER + "/oauth/token"
                assert request.method == "POST"
                form = parse_qs(request.data.decode())
                token_calls.append(form)
                rotating = form["grant_type"] == ["refresh_token"]
                return FixtureResponse({
                    "access_token": second_access if rotating else first_access,
                    "refresh_token": second_refresh if rotating else first_refresh,
                    "token_type": "Bearer",
                    "expires_in": 300,
                })

        class MCPFixture:
            def open(self, request, timeout):
                assert request.full_url == RESOURCE
                command = json.loads(request.data)
                bearer = request.get_header("Authorization")
                session = request.get_header("Mcp-session-id")
                mcp_calls.append((command["method"], command["params"], bearer, session))
                suffix = "a" if bearer.endswith("-a") else "b"
                method = command["method"]
                if method == "initialize":
                    assert session is None
                    result = {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}}
                    headers = {"Content-Type": "application/json", "Mcp-Session-Id": "fixture-session-" + suffix}
                else:
                    assert session == "fixture-session-" + suffix
                    headers = None
                    if method == "notifications/initialized":
                        return FixtureResponse({})
                    if method == "tools/list":
                        result = {"tools": [{"name": "list_workspaces", "inputSchema": {"type": "object"}}]}
                    elif method == "tools/call" and command["params"]["name"] == "list_workspaces":
                        result = {"structuredContent": {"workspaces": [{"id": "workspace-fixture"}]}}
                    else:
                        raise AssertionError("The fixture accepts only a workspace read")
                return FixtureResponse({"jsonrpc": "2.0", "id": command["id"], "result": result}, headers)

        def transport(*args, **kwargs):
            client = RemoteMCP(*args, **kwargs)
            client._opener = MCPFixture()
            return client

        config = {"DIRECTOR_HIGGSFIELD_CLIENT_ID": CLIENT_ID, "DIRECTOR_HIGGSFIELD_REDIRECT_URI": redirect,
                  "HIGGSFIELD_MCP_ACCESS_TOKEN": "fixture-legacy-token"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, config), \
                patch("director.studio.HiggsfieldOAuth", side_effect=lambda: HiggsfieldOAuth(
                    opener=TokenFixture(), clock=lambda: clock[0])), \
                patch("director.studio.RemoteMCP", side_effect=transport):
            server = LocalServer(0, Path(folder), schedule=False)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def api(path, data=None):
                headers = {"X-Director-Token": server.token, "Origin": server.origin}
                body = None if data is None else json.dumps(data).encode()
                if body is not None:
                    headers["Content-Type"] = "application/json"
                with urlopen(Request(server.origin + path, body, headers), timeout=5) as response:
                    return json.load(response)

            try:
                status = api("/api/studio/production/status")["higgsfield"]
                self.assertFalse(status["remote_token_configured"])
                self.assertEqual(status["oauth"]["state"], "idle")
                with self.assertRaises(HTTPError):
                    api(ROUTE + "/discover", {})
                self.assertEqual(mcp_calls, [])
                sign_in = api(ROUTE + "/oauth/start", {})
                authorize = urlsplit(sign_in["authorization_url"])
                self.assertEqual(authorize.netloc, "higgsfield.ai")
                request = parse_qs(authorize.query)
                self.assertEqual(request["client_id"], [CLIENT_ID])
                self.assertEqual(request["redirect_uri"], [redirect])
                self.assertEqual(request["resource"], [RESOURCE])
                self.assertEqual(request["code_challenge_method"], ["S256"])
                callback = redirect + "?" + urlencode({"state": request["state"][0], "iss": ISSUER,
                                                       "code": "fixture-code"})
                with urlopen(callback, timeout=5) as response:
                    self.assertEqual(response.status, 200)
                self.assertEqual(api(ROUTE + "/oauth/status")["status"]["state"], "connected")
                call = {"name": "list_workspaces", "arguments": {}}
                first = api(ROUTE + "/call", call)
                clock[0] += 301
                refreshed = api(ROUTE + "/call", call)
                self.assertEqual(first, refreshed)
                self.assertEqual(token_calls[0]["code"], ["fixture-code"])
                self.assertEqual(token_calls[0]["redirect_uri"], [redirect])
                self.assertEqual(token_calls[1]["refresh_token"], [first_refresh])
                self.assertEqual([leg["resource"] for leg in token_calls], [[RESOURCE], [RESOURCE]])
                self.assertEqual([call[2] for call in mcp_calls if call[0] == "tools/call"],
                                 ["Bearer " + first_access, "Bearer " + second_access])
                self.assertEqual([call[3] for call in mcp_calls if call[0] == "tools/call"],
                                 ["fixture-session-a", "fixture-session-b"])
                status = api(ROUTE + "/oauth/disconnect", {})["status"]
                self.assertEqual(status["state"], "idle")
                with self.assertRaises(HTTPError):
                    api(ROUTE + "/call", call)
                receipts = json.dumps([first, refreshed, status, server.studio.state])
                self.assertNotIn(first_access, receipts)
                self.assertNotIn(second_refresh, receipts)
                self.assertNotIn("fixture-legacy-token", receipts)
            finally:
                server.shutdown()
                thread.join(5)
                server.server_close()
