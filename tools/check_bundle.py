"""Run the real frozen application without opening windows or using the network."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop_launcher import self_test_jpeg
from director import __version__
from director.catalog import Catalog
from director.desk import Desk
from director.shotdeck import INBOX_NAME


def check_canvas_mcp(executable):
    with tempfile.TemporaryDirectory(prefix="director-frozen-mcp-") as directory:
        workspace = Path(directory) / "MCP workspace"
        catalog = Catalog(workspace)
        original = self_test_jpeg()
        private_jpeg = original[:2] + b"\xff\xfe\x00\x04SD" + original[2:]
        title = "Éclairage 夜"
        owner = catalog.import_shot({"title": title, "image_base64": base64.b64encode(original).decode("ascii")})
        private = catalog.import_shot({"title": "Private sample", "provenance_kind": "shotdeck_reference",
                                      "shot_size": "Close-up", "image_base64": base64.b64encode(private_jpeg).decode("ascii")})
        state = {"boards": [{"id": "sample", "title": title, "frames": [
            {"id": "owner", "shot_id": owner["id"], "title": title},
            {"id": "private", "shot_id": private["id"], "title": "Private sample"},
        ]}]}
        (workspace / "studio.json").write_text(json.dumps(state), encoding="utf-8")
        command = [str(executable), "--mcp", "--data-dir", str(workspace)]
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        without_workspace = subprocess.run(command[:2], cwd=directory, env=env, capture_output=True, timeout=15)
        if without_workspace.returncode != 2 or without_workspace.stdout or b"--data-dir" not in without_workspace.stderr:
            raise SystemExit("Frozen MCP did not require an explicit workspace")
        with ThreadPoolExecutor(max_workers=1) as reader, subprocess.Popen(
            command, cwd=directory, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as process:
            def call(request_id, method, params=None):
                request = {"jsonrpc": "2.0", "id": request_id, "method": method}
                if params is not None:
                    request["params"] = params
                process.stdin.write((json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"))
                process.stdin.flush()
                line = reader.submit(process.stdout.readline).result(timeout=20)
                response = json.loads(line.decode("utf-8"))
                if response.get("id") != request_id or "result" not in response:
                    raise SystemExit("Frozen MCP returned an unexpected response: " + str(response))
                return response["result"]

            def frame(request_id, name):
                return call(request_id, "tools/call", {"name": "director_get_frame",
                            "arguments": {"board_id": "sample", "frame_id": name}})

            try:
                hello = call("初期化", "initialize")
                boards = call(2, "tools/call", {"name": "director_list_boards"})
                image = frame(3, "owner")["content"][1]
                protected = frame(4, "private")
                process.stdin.close()
                if process.wait(timeout=10) or process.stdout.read() or process.stderr.read():
                    raise SystemExit("Frozen MCP emitted unexpected output while closing")
            finally:
                if process.poll() is None:
                    process.kill()
        if hello["serverInfo"]["name"] != "director-canvas" or boards["structuredContent"]["boards"][0]["title"] != title:
            raise SystemExit("Frozen MCP did not read the selected workspace using UTF-8")
        if image["mimeType"] != "image/jpeg" or base64.b64decode(image["data"]) != original:
            raise SystemExit("Frozen MCP did not return the synthetic owner still byte for byte")
        if ([block["type"] for block in protected["content"]] != ["text"]
                or protected["structuredContent"]["visual_metadata"]["shot_size"] != "Close-up"):
            raise SystemExit("Frozen MCP did not preserve the private reference boundary")
        return {"status": "ok", "transport": "stdio", "owner_frame": "byte-identical", "shotdeck_frame": "text-only"}


def run_self_test(executable, output):
    with tempfile.TemporaryDirectory(prefix="director-frozen-report-") as directory:
        report = Path(directory) / "self-test.json"
        process = subprocess.run([str(executable), "--self-test-output", str(report)],
                                 capture_output=True, encoding="utf-8", errors="replace", timeout=45)
        try:
            with report.open(encoding="utf-8", errors="replace") as stream:
                body = stream.read(16_000)
        except FileNotFoundError:
            body = ""
        if process.returncode:
            if body:
                output.write_text(body, encoding="utf-8")
            details = [f"Frozen app self-test exited with status {process.returncode}.", body,
                       process.stderr[-4000:], process.stdout[-4000:]]
            raise SystemExit("\n".join(part for part in details if part))
    try:
        result = json.loads(body)
    except ValueError as error:
        raise SystemExit("Frozen app self-test returned no valid report.\n" + body) from error
    if not isinstance(result, dict):
        raise SystemExit("Frozen app self-test returned an invalid report.\n" + body)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--output", type=Path, default=Path("frozen-smoke.json"))
    options = parser.parse_args()
    if sys.platform == "win32":
        executable = options.dist / "Director" / "Director.exe"
        mcp_executable = executable.with_name("Director-MCP.exe")
    elif sys.platform == "darwin":
        contents = options.dist / "Director.app" / "Contents"
        executable = contents / "MacOS" / "Director"
        mcp_executable = executable.with_name("Director-MCP")
        with (contents / "Info.plist").open("rb") as stream:
            app_metadata = plistlib.load(stream)
        if app_metadata.get("CFBundleExecutable") != "Director" or app_metadata.get("LSBackgroundOnly"):
            raise SystemExit("The macOS app must launch the foreground desktop executable")
    else:
        executable = options.dist / "Director" / "Director"
        mcp_executable = executable
    output = options.output.resolve()
    result = run_self_test(executable.resolve(), output)
    if result.get("matched_frame", {}).get("frame_index") != 12:
        raise SystemExit("Frozen app did not find the expected JPEG in the local video")
    if result.get("clip_preview") != "avc1+mp4a-original-preserved":
        raise SystemExit("Frozen app did not decode a temporary preview and preserve the original clip")
    if result.get("clip_capture") != "filmstrip-png-private-deduplicated":
        raise SystemExit("Frozen app did not save a typed private frame from the local clip")
    requirements = Path(__file__).resolve().parents[1] / "requirements-image-search.txt"
    image_search_versions = dict(line.lower().split("==", 1) for line in requirements.read_text(encoding="utf-8").splitlines()
                                 if line and not line.startswith("#"))
    if result.get("image_search_runtime") != image_search_versions:
        raise SystemExit("Frozen image-search runtime verification failed: " + str(result.get("image_search_runtime")))
    workspace_check = result.get("workspace_reopen", {})
    if (result.get("status") != "ok" or result.get("version") != __version__ or
            result.get("frozen") is not True or result.get("shots") != 0 or
            result.get("private_fixture_import") != "byte-identical" or workspace_check.get("documents") != 2 or
            workspace_check.get("existing_project") != "reopened"):
        raise SystemExit("Frozen app verification failed: " + str(result))
    with tempfile.TemporaryDirectory(prefix="director-bundle-sync-") as directory:
        workspace = Path(directory) / "scheduled workspace"
        executable_command = [str(executable.resolve()), "--sync", "--data-dir", str(workspace)]
        subprocess.run(executable_command, check=True, timeout=45, cwd=directory)
        if not (workspace / "catalog-sync.lock").is_file():
            raise SystemExit("Frozen headless sync did not initialize the chosen workspace")
        catalog = Catalog(workspace)
        sources = catalog.source_status()["sources"]
        shots = catalog.count()
        if shots != 0 or len(sources) != result.get("disabled_sources") or any(source["enabled"] for source in sources):
            raise SystemExit("Frozen headless sync populated a pristine workspace or enabled feeds")
        result["headless_sync"] = {"status": "ok", "shots": shots, "disabled_sources": len(sources)}
        original = self_test_jpeg()
        archive = workspace / INBOX_NAME / "native-inbox-fixture.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("fixture.jpg", original)
        subprocess.run(executable_command, check=True, timeout=45, cwd=directory)
        imported = catalog.search({"collection": "shotdeck"})
        if imported["total"] != 1 or catalog.count() != 1:
            raise SystemExit("Frozen inbox sync did not import a single private reference")
        media = catalog.media_path(imported["shots"][0]["id"])
        if not media or media.read_bytes() != original:
            raise SystemExit("Frozen inbox import failed to preserve the original JPEG")
        result["inbox_fixture_import"] = "byte-identical"
        watched = Path(directory) / "Decks cinéma"
        watched.mkdir()
        headless = [str(mcp_executable.resolve()), "--data-dir", str(workspace)]
        selection = subprocess.run([*headless, "--set-shotdeck-inbox", str(watched)], check=True,
                                   capture_output=True, text=True, timeout=45, cwd=directory)
        if json.loads(selection.stdout).get("folder") != watched.name:
            raise SystemExit("Frozen inbox command did not report the selected folder")
        refused = subprocess.run([*headless, "--set-shotdeck-inbox", str(watched / "Missing")],
                                 capture_output=True, text=True, timeout=45, cwd=directory)
        if refused.returncode != 1 or "existing local ShotDeck inbox folder" not in refused.stderr:
            raise SystemExit("Frozen inbox command did not report an invalid folder")
        distinct = original[:2] + b"\xff\xfe\x00\x03A" + original[2:]
        with zipfile.ZipFile(watched / archive.name, "w") as bundle:
            bundle.writestr("watched-fixture.jpg", distinct)
        subprocess.run(executable_command, check=True, timeout=45, cwd=directory)
        found = catalog.search({"collection": "shotdeck"})
        stored = {catalog.media_path(shot["id"]).read_bytes() for shot in found["shots"]}
        if found["total"] != 2 or stored != {original, distinct}:
            raise SystemExit("Frozen sync did not use the chosen inbox and preserve both original JPEGs")
        source = "https://shotdeck.com/shots?shotId=CLIP4321"
        (watched / (archive.name + ".metadata.json")).write_text(json.dumps({
            sha256(distinct).hexdigest(): {"source_url": source},
        }), encoding="utf-8")
        clip = watched / "Source motion.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                        "testsrc2=size=96x64:rate=12:duration=1", "-pix_fmt", "yuv420p", str(clip)],
                       check=True, timeout=25, cwd=directory)
        raw = clip.read_bytes()
        (watched / (clip.name + ".metadata.json")).write_text(json.dumps({
            "source_url": source, "original_sha256": sha256(raw).hexdigest(),
        }), encoding="utf-8")
        subprocess.run([*headless, "--sync", "--due-only"], check=True, timeout=45, cwd=directory)
        attached = catalog.search({"collection": "shotdeck"})["shots"]
        still = next((shot for shot in attached if shot.get("shotdeck_id") == "CLIP4321"), None)
        desk = Desk(workspace, catalog)
        matches = desk.matched_clips(still["id"]) if still else []
        if len(attached) != 2 or len(matches) != 1 or desk.file(matches[0]["url"]).read_bytes() != raw:
            raise SystemExit("Frozen sync did not match the original MP4 to the still by exact publisher ID")
        result["motion_inbox_fixture"] = "private byte-identical exact-ID MP4"
        paired_clip = watched / "Fixture_PAIR1234.mp4"
        paired_still = paired_clip.with_suffix(".jpg")
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                        "testsrc2=size=320x180:rate=24:duration=1", "-pix_fmt", "yuv420p", str(paired_clip)],
                       check=True, timeout=25, cwd=directory)
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", "0.5", "-i", str(paired_clip),
                        "-frames:v", "1", "-q:v", "2", str(paired_still)], check=True, timeout=25, cwd=directory)
        subprocess.run([*headless, "--sync", "--due-only"], check=True, timeout=45, cwd=directory)
        paired = [s for s in catalog.search({"collection": "shotdeck"})["shots"] if s.get("shotdeck_id") == "PAIR1234"]
        movies = desk.matched_clips(paired[0]["id"]) if len(paired) == 1 else []
        if (len(movies) != 1 or desk.file(movies[0]["url"]).read_bytes() != paired_clip.read_bytes()
                or catalog.media_path(paired[0]["id"]).read_bytes() != paired_still.read_bytes()):
            raise SystemExit("Frozen sync did not verify and preserve the paired JPEG and MP4")
        result["verified_pair_fixture"] = "byte-identical JPEG and MP4 without sidecars"
        subprocess.run([*headless, "--reset-shotdeck-inbox"], check=True, timeout=45, cwd=directory)
        if catalog.shotdeck_inbox_path() != workspace / INBOX_NAME:
            raise SystemExit("Frozen sync did not restore the default inbox")
        result["chosen_inbox_fixture"] = "byte-identical with default restored"
    result["canvas_mcp"] = check_canvas_mcp(mcp_executable.resolve())
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
