"""Exercise Director's direct connection with fixture credentials and transports."""
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import ANY, Mock, patch

from director.higgsfield_oauth import OAuthError
from director.studio import MCP_URL, RemoteMCP, Studio, StudioError


BASE = "/api/studio/higgsfield"
FIRST_TOKEN = "fixture-access-first-abcdefgh"
SECOND_TOKEN = "fixture-access-rotated-abcdefgh"
THIRD_TOKEN = "fixture-access-other-abcdefgh"


class OAuthFixture:
    def __init__(self, configured=True):
        self.lock = threading.RLock()
        self.configured = configured
        self.selected = None
        self.closed = False

    def status(self):
        with self.lock:
            return {"configured": self.configured, "state": "connected" if self.selected else "idle"}

    def begin(self):
        return {"authorization_url": "https://authorization.example/authorize", "status": self.status()}

    def disconnect(self):
        with self.lock:
            self.selected = None
            return self.status()

    def close(self):
        self.disconnect()
        self.closed = True

    def connect(self, epoch, token):
        with self.lock:
            self.selected = (epoch, token)

    def epoch(self):
        return self.selected[0] if self.selected else None

    def connection(self):
        if not self.selected:
            raise OAuthError("Connect Higgsfield in Director first.", 409)
        return self.selected


class DirectHiggsfieldTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="director-direct-higgsfield-test-")
        self.addCleanup(self.temp.cleanup)
        self.oauth = OAuthFixture()
        with patch("director.studio.HiggsfieldOAuth", return_value=self.oauth):
            self.studio = Studio(Path(self.temp.name), Mock())
        self.addCleanup(self.studio.close_oauth)

    def call(self, name, arguments=None, **payload):
        return self.studio.handle("POST", BASE + "/call",
                                  {"name": name, "arguments": arguments or {}, **payload})

    def spend(self, quote):
        return self.call("generate_video", quote["generation_arguments"],
                         quote_id=quote["quote_id"], confirm_spend=True)

    def test_model_explorer_uses_connected_account_without_a_quote(self):
        arguments = {"action": "list", "type": "video", "limit": 20}
        self.oauth.connect(1, FIRST_TOKEN)
        with patch("director.studio.RemoteMCP") as create:
            client = create.return_value
            client.call.return_value = {"structuredContent": {"models": [{"id": "fixture-model"}]}}
            self.assertEqual(self.call("models_explore", arguments), {"result": client.call.return_value})
            create.assert_called_once_with(access_token=FIRST_TOKEN)
            client.call.assert_called_once_with("models_explore", arguments)
            self.assertFalse(self.studio.quotes)

    def test_configured_native_mode_does_not_fall_back_to_bearer(self):
        with (
            patch.dict("os.environ", {"HIGGSFIELD_MCP_ACCESS_TOKEN": "fixture-bearer"}),
            patch.object(self.studio.mcp, "discover") as discover,
            patch.object(self.studio.mcp, "call") as old_call,
        ):
            status = self.studio.handle("GET", "/api/studio/production/status")["higgsfield"]
            self.assertFalse(status["remote_token_configured"])
            self.assertEqual(self.studio.handle("GET", BASE + "/oauth/status"), {"status": status["oauth"]})
            started = self.studio.handle("POST", BASE + "/oauth/start", {})
            self.assertEqual(started["status"], status["oauth"])
            self.assertNotIn("fixture-bearer", json.dumps({"status": status, "started": started}))
            with self.assertRaisesRegex(StudioError, "Connect Higgsfield"):
                self.studio.handle("POST", BASE + "/discover", {})
            with self.assertRaisesRegex(StudioError, "Connect Higgsfield"):
                self.call("models_list")
            discover.assert_not_called()
            old_call.assert_not_called()
            self.oauth.configured = False
            legacy_status = self.studio.handle("GET", "/api/studio/production/status")["higgsfield"]
            self.assertTrue(legacy_status["remote_token_configured"])
            self.studio.handle("POST", BASE + "/discover", {})
            discover.assert_called_once_with()

    def test_oauth_rotation_restarts_mcp_and_preserves_only_same_account_quotes(self):
        def make_client(access_token):
            client = Mock()
            client.call.return_value = {"structuredContent": {"cost": {"credits": 2}, "quote_ref": "fixture-ref"}}
            return client

        self.oauth.connect(1, FIRST_TOKEN)
        with patch("director.studio.RemoteMCP", side_effect=make_client) as create:
            first = self.call("estimate_video_cost")
            self.call("models_list")
            first_client = self.studio._native_mcp[1]
            self.assertEqual(create.call_count, 1)
            self.oauth.connect(1, SECOND_TOKEN)
            self.spend(first)
            self.assertIsNot(self.studio._native_mcp[1], first_client)
            self.studio._native_mcp[1].call.assert_called_once_with(
                "generate_video", {"params": {"ref": "fixture-ref"}}, deadline=ANY)
            stale = self.call("estimate_video_cost")
            self.oauth.connect(2, THIRD_TOKEN)
            with self.assertRaisesRegex(StudioError, "connection or quote expired"):
                self.spend(stale)
            self.studio._native_mcp[1].call.assert_not_called()
            latest = self.call("estimate_video_cost")
            result = self.studio.handle("POST", BASE + "/oauth/disconnect", {})
            self.assertEqual(result, {"status": self.oauth.status()})
            self.assertIsNone(self.studio._native_mcp)
            self.assertEqual(self.studio.quotes, {})
            with self.assertRaisesRegex(StudioError, "Quote expired"):
                self.spend(latest)

    def test_spend_blocks_native_disconnect_without_blocking_board_reads(self):
        self.oauth.connect(1, FIRST_TOKEN)
        entered = threading.Event()
        release = threading.Event()
        signing_out = threading.Event()
        disconnected = threading.Event()
        outcome = []

        def outbound(name, arguments, *, deadline=None):
            if name == "estimate_video_cost":
                return {"structuredContent": {"cost": {"credits": 2}, "quote_ref": "fixture-ref"}}
            entered.set()
            if not release.wait(2):
                raise AssertionError("The test did not allow the in-flight spend to finish.")
            return {"structuredContent": {"jobs": [{"id": "fixture-job"}]}}

        def submit():
            try:
                outcome.append(self.spend(quote))
            except Exception as error:
                outcome.append(error)

        def disconnect():
            signing_out.set()
            self.studio.handle("POST", BASE + "/oauth/disconnect", {})
            disconnected.set()

        with patch("director.studio.RemoteMCP", return_value=Mock(call=Mock(side_effect=outbound))):
            quote = self.call("estimate_video_cost")
            spend_thread = threading.Thread(target=submit)
            signout_thread = threading.Thread(target=disconnect)
            spend_thread.start()
            try:
                self.assertTrue(entered.wait(1))
                signout_thread.start()
                self.assertTrue(signing_out.wait(1))
                self.assertFalse(disconnected.wait(0.05))
                self.assertTrue(self.studio.handle("GET", "/api/studio/boards")["boards"])
            finally:
                release.set()
                spend_thread.join(2)
                if signout_thread.ident is not None:
                    signout_thread.join(2)
            self.assertTrue(disconnected.is_set())
            self.assertEqual(outcome[0]["submission"], "provider_response")

    def test_native_spend_is_not_replayed_after_a_timeout(self):
        self.oauth.connect(1, FIRST_TOKEN)
        reply = {"structuredContent": {"cost": {"credits": 3}, "quote_ref": "fixture-ref"}}
        client = Mock()
        client.call.side_effect = [reply, TimeoutError("unknown outcome")]
        with patch("director.studio.RemoteMCP", return_value=client):
            quote = self.call("estimate_video_cost")
            with self.assertRaises(TimeoutError):
                self.spend(quote)
            with self.assertRaisesRegex(StudioError, "Quote expired"):
                self.spend(quote)
        self.assertEqual(client.call.call_count, 2)

    def test_native_quote_expiring_during_discovery_never_dispatches_spend(self):
        self.oauth.connect(1, FIRST_TOKEN)
        original = RemoteMCP(access_token=FIRST_TOKEN)
        original.tools = {"estimate_video_cost": {}}
        original._rpc = Mock(return_value={"structuredContent": {
            "cost": {"credits": 3}, "quote_ref": "fixture-ref",
        }})
        rotated = RemoteMCP(access_token=SECOND_TOKEN)
        rotated._rpc = Mock()
        clock = [100.0]

        def slow_discovery():
            clock[0] = 701.0
            rotated.tools = {"generate_video": {}}

        with (
            patch("director.studio.RemoteMCP", side_effect=[original, rotated]),
            patch("director.studio.time.monotonic", side_effect=lambda: clock[0]),
            patch.object(rotated, "discover", side_effect=slow_discovery) as discover,
        ):
            quote = self.call("estimate_video_cost")
            self.oauth.connect(1, SECOND_TOKEN)
            with self.assertRaisesRegex(StudioError, "expired before submission"):
                self.spend(quote)
            discover.assert_called_once_with()
            rotated._rpc.assert_not_called()
            with self.assertRaisesRegex(StudioError, "Quote expired"):
                self.spend(quote)

    def test_retirement_does_not_wait_for_discovery_and_prevents_spend_dispatch(self):
        self.oauth.connect(1, FIRST_TOKEN)
        original = RemoteMCP(access_token=FIRST_TOKEN)
        original.tools = {"estimate_video_cost": {}}
        original._rpc = Mock(return_value={"structuredContent": {
            "cost": {"credits": 3}, "quote_ref": "fixture-ref",
        }})
        rotated = RemoteMCP(access_token=SECOND_TOKEN)
        rotated._rpc = Mock()
        discovering = threading.Event()
        release = threading.Event()
        returned = threading.Event()
        cleaned = threading.Event()
        outcome = []
        close = self.oauth.close

        def slow_discovery():
            discovering.set()
            if not release.wait(2):
                raise AssertionError("The test did not release the in-flight discovery.")
            rotated.tools = {"generate_video": {}}

        def cleanup():
            close()
            cleaned.set()

        def closing_workspace():
            self.studio.close_oauth()
            returned.set()

        def submit():
            try:
                self.spend(quote)
            except Exception as error:
                outcome.append(error)

        with (
            patch("director.studio.RemoteMCP", side_effect=[original, rotated]),
            patch.object(rotated, "discover", side_effect=slow_discovery),
            patch.object(self.oauth, "close", side_effect=cleanup) as close_call,
        ):
            quote = self.call("estimate_video_cost")
            self.oauth.connect(1, SECOND_TOKEN)
            worker = threading.Thread(target=submit)
            closer = threading.Thread(target=closing_workspace)
            worker.start()
            try:
                self.assertTrue(discovering.wait(1))
                closer.start()
                self.assertTrue(returned.wait(0.5), "Workspace close must not wait on provider IO")
                self.assertFalse(self.oauth.closed)
                with self.assertRaisesRegex(StudioError, "workspace has closed"):
                    self.studio.handle("GET", "/api/studio/boards")
                self.studio.close_oauth()
            finally:
                release.set()
                worker.join(2)
                if closer.ident is not None:
                    closer.join(2)
            self.assertTrue(cleaned.wait(1))
            close_call.assert_called_once_with()
            rotated._rpc.assert_not_called()
            self.assertEqual(len(outcome), 1)
            self.assertIsInstance(outcome[0], StudioError)
            self.assertEqual(outcome[0].status, 409)

    def test_retirement_closes_uncontended_oauth_immediately(self):
        self.studio.close_oauth()
        self.assertTrue(self.oauth.closed)
        self.assertTrue(self.studio.retired)

    def test_completed_job_uses_native_connection_and_local_media_dispatch(self):
        self.oauth.connect(1, FIRST_TOKEN)
        client = Mock()
        client.call.return_value = {"structuredContent": {"jobs": [
            {"index": 0, "job_id": "job-synthetic", "status": "completed", "type": "video",
             "result_url": "https://media.example/video.mp4"},
        ]}}
        with (
            patch("director.studio.RemoteMCP", return_value=client),
            patch("director.studio.fetch_completed_mp4", return_value=b"synthetic bytes") as download,
        ):
            self.assertEqual(self.studio._completed_higgsfield_video("job-synthetic"), b"synthetic bytes")
        client.call.assert_called_once_with("jobs_wait", {
            "jobs": [{"index": 0, "job_id": "job-synthetic"}], "timeout_seconds": 0})
        download.assert_called_once_with("https://media.example/video.mp4")

    def test_native_transport_rejects_credential_echo_and_resets_expired_session(self):
        class Response(io.BytesIO):
            headers = {"Content-Type": "application/json", "Mcp-Session-Id": "fixture-session"}

        client = RemoteMCP(access_token=FIRST_TOKEN)
        reflected = Response(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"credential": FIRST_TOKEN}}).encode())
        with (
            patch.dict("os.environ", {"HIGGSFIELD_MCP_ACCESS_TOKEN": "fixture-legacy"}),
            patch.object(client._opener, "open", return_value=reflected) as outbound,
        ):
            with self.assertRaisesRegex(StudioError, "credential-bearing") as error:
                client._rpc("tools/list")
        self.assertNotIn(FIRST_TOKEN, str(error.exception))
        request = outbound.call_args.args[0]
        self.assertEqual(request.full_url, MCP_URL)
        self.assertEqual(request.get_header("Authorization"), "Bearer " + FIRST_TOKEN)
        client.tools = {"jobs_wait": {}}
        with patch.object(client._opener, "open", side_effect=urllib.error.HTTPError(MCP_URL, 401, "", {}, None)):
            with self.assertRaisesRegex(StudioError, "direct connection"):
                client._rpc("tools/list")
        self.assertIsNone(client.session)
        self.assertEqual(client.tools, {})
