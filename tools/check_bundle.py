"""Run the real frozen application without opening windows or using the network."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop_launcher import self_test_jpeg
from director import __version__
from director.catalog import Catalog
from director.shotdeck import INBOX_NAME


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
    elif sys.platform == "darwin":
        executable = options.dist / "Director.app" / "Contents" / "MacOS" / "Director"
    else:
        executable = options.dist / "Director" / "Director"
    output = options.output.resolve()
    result = run_self_test(executable.resolve(), output)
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
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
