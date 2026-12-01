"""Run the real frozen application without opening windows or using the network."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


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
    subprocess.run([str(executable.resolve()), "--self-test-output", str(output)], check=True, timeout=45)
    result = json.loads(output.read_text(encoding="utf-8"))
    if result.get("status") != "ok" or result.get("frozen") is not True:
        raise SystemExit("Frozen app verification failed: " + str(result))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
