import base64
import hashlib
import http.client
import io
import json
import os
import socket
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import patch

from director import __version__
from director.higgsfield_oauth import HiggsfieldOAuth, OAuthError, RECONNECT_REQUIRED


CLIENT = "https://director.example/oauth/client-metadata.json"
ISSUER = "https://higgsfield.ai/_clerk"
RESOURCE = "https://mcp.higgsfield.ai/mcp"


class FakeTokenEndpoint:
    def __init__(self):
        self.requests = []
        self.responses = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, io.BytesIO):
            return result
        return io.BytesIO(json.dumps(result).encode())


class IncompleteTokenResponse(io.BytesIO):
    def read(self, limit):
        raise http.client.IncompleteRead(b"private-code in partial token response", 20)


def token(access="fixture-a", refresh="fixture-r", expires=300):
    response = {"access_token": access, "token_type": "Bearer", "expires_in": expires}
    if refresh is not None:
        response["refresh_token"] = refresh
    return response


def free_port():
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        return reservation.getsockname()[1]


class HiggsfieldOAuthTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.exchange = FakeTokenEndpoint()
        self.port = free_port()
        self.path = "/oauth/higgsfield/callback"
        self.redirect = f"http://127.0.0.1:{self.port}{self.path}"
        self.oauth = self.make_client()

    def make_client(self, client_id=CLIENT, redirect=None):
        options = {"DIRECTOR_HIGGSFIELD_CLIENT_ID": client_id,
                   "DIRECTOR_HIGGSFIELD_REDIRECT_URI": redirect if redirect is not None else self.redirect}
        with patch.dict(os.environ, options):
            client = HiggsfieldOAuth(opener=self.exchange, clock=lambda: self.now)
        self.addCleanup(client.close)
        return client

    def begin(self):
        pending = self.oauth.begin()
        self.assertEqual(pending["status"], {"configured": True, "state": "pending"})
        self.assertEqual(self.oauth.begin(), pending)
        url = urlsplit(pending["authorization_url"])
        self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}", ISSUER + "/oauth/authorize")
        fields = {key: values[0] for key, values in parse_qs(url.query).items()}
        self.assertEqual(fields, {"client_id": CLIENT, "response_type": "code",
                                  "redirect_uri": self.redirect, "scope": "openid email offline_access",
                                  "code_challenge_method": "S256", "resource": RESOURCE,
                                  "state": fields["state"], "code_challenge": fields["code_challenge"]})
        self.assertGreaterEqual(len(fields["state"]), 43)
        return fields

    def callback(self, query, path=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
        self.addCleanup(connection.close)
        connection.request("GET", (path or self.path) + "?" + query, headers=headers or {})
        with connection.getresponse() as response:
            body = response.read().decode()
            self.assertNotIn("private-code", body)
            self.assertNotIn("fixture-a", body)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return response.status

    def callback_query(self, fields, **changes):
        return urlencode({"state": fields["state"], "iss": ISSUER, "code": "private-code", **changes})

    def form(self, index):
        request, timeout = self.exchange.requests[index]
        self.assertEqual(request.full_url, ISSUER + "/oauth/token")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.headers["Content-type"], "application/x-www-form-urlencoded")
        self.assertEqual(request.get_header("User-agent"), f"Director/{__version__} (OAuth client)")
        self.assertNotIn("Authorization", request.headers)
        self.assertLessEqual(timeout, 15)
        return {key: values[0] for key, values in parse_qs(request.data.decode()).items()}

    def test_disabled_and_invalid_configuration_fail_closed(self):
        disabled = self.make_client(client_id="")
        self.assertEqual(disabled.status(), {"configured": False, "state": "unconfigured"})
        for client_id, redirect in (
            ("http://director.example/client.json", self.redirect),
            ("https://director.example/client.json#frag", self.redirect),
            (CLIENT, "http://localhost:17843/oauth/higgsfield/callback"),
            (CLIENT, "http://127.0.0.1:0/oauth/higgsfield/callback"),
            (CLIENT, "https://director.example/oauth/callback"),
        ):
            with self.subTest(client_id=client_id, redirect=redirect):
                client = self.make_client(client_id, redirect)
                self.assertTrue(client.status()["configured"])
                self.assertEqual(client.status()["state"], "configuration-error")
                with self.assertRaises(OAuthError) as failure:
                    client.begin()
                self.assertEqual(failure.exception.status, 409)
        self.assertFalse(self.exchange.requests)

    def test_standard_client_and_existing_bearer_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            client = HiggsfieldOAuth(opener=self.exchange)
            self.addCleanup(client.close)
            self.assertEqual(client.status(), {"configured": True, "state": "idle"})
            self.assertEqual(client._client_id, "https://thecrypdough.github.io/Director/oauth/client-metadata.json")
            self.assertEqual(client._redirect_uri, "http://127.0.0.1:17843/oauth/higgsfield/callback")
        with patch.dict(os.environ, {"HIGGSFIELD_MCP_ACCESS_TOKEN": "fixture-token"}, clear=True):
            client = HiggsfieldOAuth(opener=self.exchange)
            self.addCleanup(client.close)
            self.assertEqual(client.status(), {"configured": False, "state": "unconfigured"})
        with patch.dict(os.environ, {"HIGGSFIELD_MCP_ACCESS_TOKEN": "fixture-token",
                                    "DIRECTOR_HIGGSFIELD_CLIENT_ID": CLIENT}, clear=True):
            client = HiggsfieldOAuth(opener=self.exchange)
            self.addCleanup(client.close)
            self.assertEqual(client.status(), {"configured": True, "state": "idle"})
            self.assertEqual(client._client_id, CLIENT)
        self.assertFalse(self.exchange.requests)

    def test_real_callback_one_shot_and_refresh_rotation(self):
        fields = self.begin()
        self.exchange.responses.extend([token(), token("fixture-b", "fixture-s"), token("fixture-c", None)])
        query = self.callback_query(fields)
        self.assertEqual(self.callback(query, path="/other"), 404)
        self.assertEqual(self.callback(query, headers={"Host": f"localhost:{self.port}"}), 400)
        self.assertEqual(self.callback(query + "&state=duplicate"), 400)
        self.assertEqual(self.callback(query + "&iss=" + ISSUER), 400)
        self.assertEqual(self.callback(urlencode({"state": fields["state"], "code": "private-code"})), 400)
        self.assertEqual(self.callback(self.callback_query(fields, iss=ISSUER + "/")), 400)
        self.assertEqual(self.callback(self.callback_query(fields, state="wrong")), 400)
        self.assertFalse(self.exchange.requests)
        self.assertEqual(self.callback(query), 200)
        exchange = self.form(0)
        verifier = exchange["code_verifier"]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(challenge, fields["code_challenge"])
        self.assertEqual(exchange, {"grant_type": "authorization_code", "client_id": CLIENT,
                                    "redirect_uri": self.redirect, "code": "private-code",
                                    "code_verifier": verifier, "resource": RESOURCE})
        self.assertEqual(self.oauth.status(), {"configured": True, "state": "connected"})
        epoch, access = self.oauth.connection()
        self.assertEqual(access, "fixture-a")
        self.assertEqual(self.oauth.epoch(), epoch)
        with self.assertRaises(OAuthError):
            self.oauth.begin()
        with self.assertRaises(OSError):
            self.callback(query)
        self.assertEqual(len(self.exchange.requests), 1)
        self.now += 301
        self.assertEqual(self.oauth.connection(), (epoch, "fixture-b"))
        self.assertEqual(self.form(1), {"grant_type": "refresh_token", "client_id": CLIENT,
                                         "refresh_token": "fixture-r", "resource": RESOURCE})
        self.now += 301
        self.assertEqual(self.oauth.connection(), (epoch, "fixture-c"))
        self.assertEqual(self.form(2)["refresh_token"], "fixture-s")
        self.now += 301
        self.exchange.responses.append(token("fixture-d", None))
        self.assertEqual(self.oauth.connection(), (epoch, "fixture-d"))
        self.assertEqual(self.form(3)["refresh_token"], "fixture-s")
        self.assertEqual(self.oauth.disconnect(), {"configured": True, "state": "idle"})
        self.assertIsNone(self.oauth.epoch())
        with self.assertRaises(OAuthError):
            self.oauth.connection()
        self.assertEqual(len(self.exchange.requests), 4)

    def test_denial_and_expired_pending_attempt_do_not_exchange(self):
        fields = self.begin()
        query = urlencode({"state": fields["state"], "iss": ISSUER, "error": "access_denied",
                           "error_description": "<private-code>"})
        self.assertEqual(self.callback(query), 400)
        self.assertEqual(self.oauth.status()["state"], "failed")
        self.assertFalse(self.exchange.requests)

        self.oauth = self.make_client(redirect=f"http://127.0.0.1:{free_port()}{self.path}")
        self.oauth.begin()
        self.now += 601
        self.assertEqual(self.oauth.status()["state"], "failed")
        self.assertFalse(self.exchange.requests)

    def test_callback_connection_failure_is_generic_and_closes_listener(self):
        fields = self.begin()
        self.exchange.responses.append(OSError("private-code in error body"))
        self.assertEqual(self.callback(self.callback_query(fields)), 502)
        self.assertEqual(self.oauth.status()["state"], "failed")
        self.assertNotIn("private-code", json.dumps(self.oauth.status()))
        with self.assertRaises(OSError):
            self.callback(self.callback_query(fields))

    def test_incomplete_callback_response_fails_without_leaving_a_pending_epoch(self):
        fields = self.begin()
        self.exchange.responses.append(IncompleteTokenResponse())
        self.assertEqual(self.callback(self.callback_query(fields)), 502)
        self.assertEqual(self.oauth.status(), {"configured": True, "state": "failed",
                                              "message": "Higgsfield could not complete the token exchange. Try again."})
        self.assertIsNone(self.oauth.epoch())

    def test_incomplete_refresh_response_keeps_the_epoch_for_an_explicit_retry(self):
        fields = self.begin()
        self.exchange.responses.append(token())
        self.assertEqual(self.callback(self.callback_query(fields)), 200)
        epoch, _ = self.oauth.connection()
        self.now += 301
        for result in (IncompleteTokenResponse(), HTTPError(ISSUER + "/oauth/token", 400, "private-code", {},
                                                             IncompleteTokenResponse())):
            with self.subTest(response=type(result).__name__):
                self.exchange.responses.append(result)
                with self.assertRaises(OAuthError) as failure:
                    self.oauth.connection()
                self.assertEqual(failure.exception.status, 502)
                self.assertEqual(str(failure.exception), "Higgsfield could not complete the token exchange. Try again.")
                self.assertEqual(self.oauth.epoch(), epoch)
        self.exchange.responses.append(token("fixture-after-retry", "fixture-rotated"))
        self.assertEqual(self.oauth.connection(), (epoch, "fixture-after-retry"))
        for index in range(1, 4):
            self.assertEqual(self.form(index)["refresh_token"], "fixture-r")

    def test_disconnect_releases_fixed_port_for_a_new_account(self):
        fields = self.begin()
        for _ in range(4):
            previous_state = fields["state"]
            self.oauth.disconnect()
            fields = self.begin()
            self.assertNotEqual(fields["state"], previous_state)
        self.exchange.responses.append(token())
        self.assertEqual(self.callback(self.callback_query(fields)), 200)
        current_epoch, _ = self.oauth.connection()
        self.oauth.disconnect()
        fields = self.begin()
        self.exchange.responses.append(token("second-account"))
        self.assertEqual(self.callback(self.callback_query(fields)), 200)
        new_epoch, access = self.oauth.connection()
        self.assertEqual(access, "second-account")
        self.assertNotEqual(new_epoch, current_epoch)

    def test_missing_refresh_and_invalid_grant_require_explicit_reauthorization(self):
        fields = self.begin()
        self.exchange.responses.append(token(refresh=None))
        self.assertEqual(self.callback(self.callback_query(fields)), 200)
        self.now += 301
        with self.assertRaises(OAuthError) as failure:
            self.oauth.connection()
        self.assertEqual(failure.exception.status, 409)
        self.assertEqual(self.oauth.status()["state"], "failed")
        self.assertIsNone(self.oauth.epoch())

    def test_revoked_refresh_clears_epoch_without_leaking_provider_response(self):
        fields = self.begin()
        self.exchange.responses.append(token())
        self.assertEqual(self.callback(self.callback_query(fields)), 200)
        revoked = HTTPError(ISSUER + "/oauth/token", 400, "private-code", {},
                            io.BytesIO(b'{"error":"invalid_grant","error_description":"private-code"}'))
        self.exchange.responses.append(revoked)
        self.now += 301
        with self.assertRaises(OAuthError) as failure:
            self.oauth.connection()
        self.assertEqual(failure.exception.status, 409)
        self.assertEqual(failure.exception.code, RECONNECT_REQUIRED)
        self.assertIsNone(self.oauth.epoch())
        self.assertNotIn("private-code", str(failure.exception))
        with self.assertRaises(OAuthError) as retry:
            self.oauth.connection()
        self.assertEqual(retry.exception.code, RECONNECT_REQUIRED)

    def test_close_and_disconnect_can_run_under_lifecycle_lock(self):
        fields = self.begin()
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        actual_open = self.exchange.open
        self.exchange.responses.append(token())

        def pause(request, timeout):
            entered.set()
            if not release.wait(3):
                raise TimeoutError()
            return actual_open(request, timeout)

        self.exchange.open = pause
        responses = []
        callback = threading.Thread(target=lambda: responses.append(self.callback(self.callback_query(fields))), daemon=True)
        callback.start()
        self.assertTrue(entered.wait(2))
        with self.oauth.lock:
            self.oauth.disconnect()
            self.oauth.close()
        release.set()
        callback.join(3)
        self.assertEqual(responses, [409])
        self.assertIsNone(self.oauth.epoch())


if __name__ == "__main__":
    unittest.main()
