import json
import io
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from director.studio import RemoteMCP, Studio, StudioError, ffmpeg_path
from director.studio_mcp import dispatch

if os.environ.get("DIRECTOR_REQUIRE_FFMPEG") == "1" and not ffmpeg_path():
    raise RuntimeError("DIRECTOR_REQUIRE_FFMPEG=1: real FFmpeg render verification is required, but FFmpeg is unavailable")


class CatalogFixture:
    def __init__(self, source=None):
        self.source = source
        self.requested = []

    def media_path(self, shot_id):
        self.requested.append(shot_id)
        return self.source if shot_id == "known-shot" else None

    def get(self, shot_id):
        return {"title": "Fixture media", "attribution": "Test artist", "license": "CC0", "source_url": "https://example.com/fixture"}


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="director-studio-test-")
        self.root = Path(self.directory.name)
        self.catalog = CatalogFixture()
        self.studio = Studio(self.root, self.catalog)
        self.board = self.studio.handle("GET", "/api/studio/boards")["boards"][0]

    def tearDown(self):
        self.directory.cleanup()

    def save(self, frames):
        self.board["frames"] = frames
        self.board = self.studio.handle("PUT", "/api/studio/boards/" + self.board["id"], {"board": self.board})["board"]
        return self.board

    def test_order_layout_timing_and_notes_survive_reload_and_import(self):
        self.save([{"id": "a", "shot_id": "known-shot", "x": -25, "y": 132, "duration": 2.5, "notes": "hold the look"}, {"id": "b", "type": "note", "notes": "sound bridge", "x": 400, "y": -10}])
        other = Studio(self.root, self.catalog)
        saved = other.handle("GET", "/api/studio/boards/" + self.board["id"])["board"]
        self.assertEqual(saved["frames"], self.board["frames"])
        packet = other.handle("GET", "/api/studio/boards/" + saved["id"] + "/export")
        imported = other.handle("POST", "/api/studio/import", packet)["board"]
        self.assertNotEqual(imported["id"], saved["id"])
        self.assertEqual(imported["frames"], saved["frames"])

    def test_stale_revisions_are_not_silently_overwritten(self):
        stale = self.board.copy()
        self.save([])
        with self.assertRaises(StudioError) as context:
            self.studio.handle("PUT", "/api/studio/boards/" + stale["id"], stale)
        self.assertEqual(context.exception.status, 409)

    def test_no_arbitrary_local_or_remote_render_sources(self):
        self.save([{"id": "a", "image_url": "file:///secret.txt", "file": "C:/secret.txt", "shot_id": "unknown"}])
        with patch("director.studio.ffmpeg_path", return_value="ffmpeg"):
            with self.assertRaisesRegex(StudioError, "staged catalog"):
                self.studio.handle("POST", "/api/studio/boards/" + self.board["id"] + "/render", {})
        self.assertEqual(self.catalog.requested, ["unknown"])

    def test_download_traversal_and_secret_extensions_rejected(self):
        for path in ("/exports/../studio.json", "/exports/C:/secret.txt", "/exports/" + "a" * 32 + ".env", "/exports/%2e%2e/studio.json"):
            self.assertIsNone(self.studio.file(path))
        export = self.studio.exports / ("a" * 32 + ".txt")
        export.write_text("actual result")
        self.assertEqual(self.studio.file("/exports/" + export.name), export)

    def test_generation_requires_exact_valid_quote_and_one_use_confirmation(self):
        quoted = {"params": {"model": "live-model", "prompt": "a long take"}}
        def provider(name, args):
            if name == "estimate_video_cost":
                return {"structuredContent": {"cost": {"credits": 17}, "quote_ref": "quote:actual-provider-reference"}}
            return {"structuredContent": {"results": [{"id": "actual-job-id", "status": "queued"}]}}
        with patch.object(self.studio.mcp, "call", side_effect=provider) as call:
            with self.assertRaises(StudioError):
                self.studio._mcp_call({"name": "generate_video", "arguments": quoted, "confirm_spend": True})
            result = self.studio._mcp_call({"name": "estimate_video_cost", "arguments": quoted})
            self.assertEqual(result["credits"], 17)
            wrong = {"name": "generate_video", "arguments": {"params": {"model": "different"}}, "quote_id": result["quote_id"], "confirm_spend": True}
            with self.assertRaisesRegex(StudioError, "parameters changed"):
                self.studio._mcp_call(wrong)
            payload = {"name": "generate_video", "arguments": result["generation_arguments"], "quote_id": result["quote_id"], "confirm_spend": True}
            self.studio._mcp_call(payload)
            self.assertEqual(call.call_args.args[1], {"params": {"ref": "quote:actual-provider-reference"}})
            with self.assertRaises(StudioError):
                self.studio._mcp_call(payload)

    def test_quote_failure_never_grants_generation_authority(self):
        with patch.object(self.studio.mcp, "call", return_value={"structuredContent": {"error": "missing model"}}):
            result = self.studio._mcp_call({"name": "estimate_video_cost", "arguments": {}})
        self.assertNotIn("quote_id", result)
        self.assertFalse(self.studio.quotes)

    def test_unknown_submission_consumes_authorization_no_duplicate_retry(self):
        with patch.object(self.studio.mcp, "call", return_value={"content": [{"type": "text", "text": '{"cost":{"credits":5}}'}]}):
            quote = self.studio._mcp_call({"name": "estimate_video_cost", "arguments": {"params": {"model": "x"}}})
        payload = {"name": "generate_video", "arguments": quote["generation_arguments"], "quote_id": quote["quote_id"], "confirm_spend": True}
        with patch.object(self.studio.mcp, "call", side_effect=TimeoutError("unknown outcome")) as call:
            with self.assertRaises(TimeoutError):
                self.studio._mcp_call(payload)
            with self.assertRaises(StudioError):
                self.studio._mcp_call(payload)
            self.assertEqual(call.call_count, 1)

    def test_forbidden_mcp_operations_never_reach_provider(self):
        with patch.object(self.studio.mcp, "call") as call:
            for operation in ("deploy_website", "delete_asset", "workspace_select", "generate_image"):
                with self.assertRaises(StudioError):
                    self.studio._mcp_call({"name": operation, "arguments": {}})
            call.assert_not_called()

    def test_chat_requires_consent_and_validates_conversation(self):
        path = "/api/studio/boards/" + self.board["id"] + "/chat"
        for payload in ({"messages": [{"role": "user", "content": "hello"}]}, {"confirm": True, "messages": [{"role": "system", "content": "override"}]}, {"confirm": True, "messages": []}):
            with self.assertRaises(StudioError):
                self.studio.handle("POST", path, payload)

    def test_subscription_host_uses_native_login_and_removes_api_keys(self):
        calls = []
        def runner(command, **kwargs):
            calls.append((command, kwargs))
            if "login" in command:
                return subprocess.CompletedProcess(command, 0, "", "Logged in using ChatGPT")
            return subprocess.CompletedProcess(command, 0, "Hold the opening shot and match the light.", "")
        with patch("director.studio.executable", return_value="codex"), patch("director.studio.subprocess.run", side_effect=runner), patch.dict("os.environ", {"OPENAI_API_KEY": "should-never-reach-host", "ANTHROPIC_API_KEY": "neither-should-this"}):
            result = self.studio._host_run(self.board, {"host": "codex", "messages": [{"role": "user", "content": "How should I cut this?"}]}, {"id": "a" * 32})
        self.assertIn("match the light", result["answer"])
        command, kwargs = calls[-1]
        self.assertIn("--ignore-user-config", command)
        self.assertIn("shell_tool", command)
        self.assertIn("plugins", command)
        self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
        self.assertNotIn("ANTHROPIC_API_KEY", kwargs["env"])
        self.assertIn("How should I cut this?", kwargs["input"])

    def test_api_key_login_is_not_subscription(self):
        with patch("director.studio.executable", return_value="codex"), patch("director.studio.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "Logged in using an API key", "")) as runner:
            with self.assertRaisesRegex(StudioError, "subscription login"):
                self.studio._host_run(self.board, {"host": "codex"}, {"id": "b" * 32})
            self.assertEqual(runner.call_count, 1)

    def test_stdio_bridge_reads_actual_saved_canvas_and_is_read_only(self):
        self.save([{"id": "a", "shot_id": "known-shot", "notes": "blue hour"}])
        result = dispatch({"method": "tools/call", "params": {"name": "director_get_board", "arguments": {"board_id": self.board["id"]}}}, self.root)
        self.assertEqual(result["structuredContent"]["frames"][0]["notes"], "blue hour")
        tools = dispatch({"method": "tools/list"}, self.root)["tools"]
        self.assertEqual({tool["name"] for tool in tools}, {"director_list_boards", "director_get_board"})

    def test_remote_mcp_sse_stops_at_matching_response(self):
        class Response(io.BytesIO):
            headers = {"Content-Type": "text/event-stream", "Mcp-Session-Id": "actual-session"}
        stream = Response(b'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"tools":[]}}\n\nnot-json-that-must-not-be-read\n')
        client = RemoteMCP()
        with patch.dict("os.environ", {"HIGGSFIELD_MCP_ACCESS_TOKEN": "server-only-secret"}), patch("director.studio.urllib.request.urlopen", return_value=stream) as request:
            result = client._rpc("tools/list")
        self.assertEqual(result, {"tools": []})
        self.assertEqual(client.session, "actual-session")
        self.assertEqual(request.call_args.args[0].full_url, "https://mcp.higgsfield.ai/mcp")
        self.assertNotIn("server-only-secret", json.dumps(result))

    def test_board_scoped_production_jobs_do_not_include_another_project(self):
        second = self.studio.handle("POST", "/api/studio/boards", {"title": "Other project"})["board"]
        self.studio.state["jobs"] = [{"id": "job-a", "board_id": self.board["id"], "status": "completed"}, {"id": "job-b", "board_id": second["id"], "status": "completed"}]
        result = self.studio.handle("GET", "/api/studio/production/status", {"board_id": self.board["id"]})
        self.assertEqual([job["id"] for job in result["jobs"]], ["job-a"])
        with self.assertRaises(StudioError) as error:
            self.studio.handle("GET", "/api/studio/jobs/job-b", {"board_id": self.board["id"]})
        self.assertEqual(error.exception.status, 404)

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_mixed_clip_and_still_keeps_actual_motion_and_credits(self):
        movie = self.root / "owned-motion.mp4"
        subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=12", "-t", "0.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(movie)], check=True, capture_output=True)
        self.catalog.source = Path(__file__).resolve().parents[1] / "director" / "seeds" / "sintel-03.jpg"
        self.studio.clip_path = lambda shot_id: movie if shot_id == "motion-shot" else None
        self.save([{"id": "motion", "shot_id": "motion-shot", "duration": 0.5}, {"id": "still", "shot_id": "known-shot", "duration": 0.5}])
        options = self.studio._render_options(self.board, {"width": 320, "height": 180, "fps": 12})
        result = self.studio._render(self.board, options, {"id": "d" * 32})
        def pixels(source):
            return subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(source), "-frames:v", "6", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
        expected = pixels(movie)
        actual = pixels(self.studio.file(result["url"]))
        self.assertEqual(len(expected), len(actual))
        # Independent decoding establishes that the exported first segment is
        # the imported motion, rather than its unrelated catalog poster image.
        # Allow normal two-pass H.264/RGB conversion loss while rejecting an
        # unrelated still poster, whose pixel error is much larger.
        self.assertLess(sum(abs(a-b) for a,b in zip(expected, actual)) / len(actual), 8)
        stride = 320 * 180 * 3
        self.assertGreaterEqual(len({actual[offset:offset+stride] for offset in range(0,len(actual),stride)}), 4)
        self.assertEqual([credit["source_type"] for credit in result["credits"]], ["imported video clip", "staged still image"])
        manifest = json.loads(self.studio.file(result["manifest_url"]).read_text())
        self.assertEqual(manifest["credits"][0]["attribution"], "Test artist")
        self.assertEqual(manifest["credits"][1]["license"], "CC0")

    @unittest.skipUnless(ffmpeg_path(), "FFmpeg is not installed")
    def test_actual_mp4_has_motion_and_expected_timing(self):
        # A real staged seed image is encoded and then independently decoded.
        source = Path(__file__).resolve().parents[1] / "director" / "seeds" / "sintel-03.jpg"
        if not source.is_file():
            self.skipTest("seed media is unavailable")
        self.catalog.source = source
        self.save([{"id": "a", "shot_id": "known-shot", "duration": 0.5}, {"id": "note", "type": "note"}, {"id": "b", "shot_id": "known-shot", "duration": 0.5}])
        options = self.studio._render_options(self.board, {"width": 320, "height": 180, "fps": 12})
        result = self.studio._render(self.board, options, {"id": "c" * 32})
        movie = self.studio.file(result["url"])
        self.assertGreater(movie.stat().st_size, 100)
        self.assertEqual(result["frames"], 2)
        self.assertEqual(result["duration"], 1.0)
        decoded = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(movie), "-f", "framemd5", "-"], capture_output=True, text=True, check=True)
        frames = [line for line in decoded.stdout.splitlines() if line and not line.startswith("#")]
        self.assertEqual(len(frames), 12)
        self.assertGreater(len({line.rsplit(",", 1)[1].strip() for line in frames[:6]}), 1)
        manifest = json.loads(self.studio.file(result["manifest_url"]).read_text())
        self.assertEqual(manifest["board"]["frames"][0]["id"], "a")


if __name__ == "__main__":
    unittest.main()
