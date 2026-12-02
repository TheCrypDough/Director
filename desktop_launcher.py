"""PyInstaller entry point: native lifecycle controls, local browser workspace."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import urllib.request
import webbrowser

from director.runtime import WorkspaceInUse, configure_frozen_certificates, default_data_dir
from director.server import LocalServer, ROOT


def self_test(output):
    """Exercise bundled resources and a real loopback server without a GUI/network."""
    with tempfile.TemporaryDirectory(prefix="director-bundle-check-") as directory:
        with LocalServer(0, Path(directory), schedule=False) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def get(path):
                    with urllib.request.urlopen(server.origin + path, timeout=10) as response:
                        return response.read()
                session = json.loads(get("/api/session"))
                shots = json.loads(get("/api/shots?page_size=1"))
                page = get("/")
                media = get(shots["shots"][0]["thumbnail_url"])
                assert session.get("token"), "Session token unavailable"
                assert shots["total"] >= 24, "Bundled seed library missing"
                assert b"<html" in page.lower(), "Bundled web interface missing"
                assert len(media) > 1000, "Bundled image missing"
                assert (ROOT / "skills" / "director-reference-workflow" / "SKILL.md").is_file(), "Public workflow skill missing"
                assert (ROOT / "docs" / "sources.md").is_file(), "Attribution documentation missing"
                assert b"PolyForm Noncommercial License 1.0.0" in (ROOT / "LICENSE").read_bytes(), "Director license missing"
                assert (ROOT / "static/fonts/OFL.txt").is_file(), "Instrument Serif font license missing"
                assert (ROOT / "docs/third-party.md").is_file(), "Third-party notices missing"
                if getattr(sys, "frozen", False):
                    for pattern in ("third-party/python/LICENSE*", "certifi-*.dist-info/licenses/LICENSE*", "pyinstaller-*.dist-info/licenses/COPYING.txt"):
                        assert any(p.is_file() for p in ROOT.glob(pattern)), "Bundled license missing: " + pattern
                result = {"status": "ok", "frozen": bool(getattr(sys, "frozen", False)),
                          "shots": shots["total"], "static_bytes": len(page), "image_bytes": len(media)}
            finally:
                server.shutdown()
                thread.join(timeout=3)
    Path(output).write_text(json.dumps(result, indent=2), encoding="utf-8")


def open_folder(path):
    if sys.platform == "win32":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def desktop():
    import tkinter as tk
    from tkinter import messagebox, ttk
    window = tk.Tk()
    window.title("Director")
    window.geometry("470x290")
    window.resizable(False, False)
    data_dir = default_data_dir(ROOT).resolve()
    server = None
    try:
        try:
            server = LocalServer(0, data_dir)
        except WorkspaceInUse as error:
            if error.url:
                webbrowser.open(error.url)
            else:
                messagebox.showinfo("Director is already open", "This workspace is already open. Use its Director window, or wait for it to finish starting.", parent=window)
            window.destroy()
            return
        thread = threading.Thread(target=server.serve_forever, name="director-desktop-http", daemon=True)
        thread.start()
        panel = ttk.Frame(window, padding=24)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Director", font=("TkDefaultFont", 24, "bold")).pack(anchor="w")
        ttk.Label(panel, text="Your local film workspace is running.").pack(anchor="w", pady=(8, 2))
        ttk.Label(panel, text="Keep this window open while you work.").pack(anchor="w")
        ttk.Label(panel, text=server.origin, foreground="#666666").pack(anchor="w", pady=(10, 12))
        ttk.Button(panel, text="Open Director", command=lambda: webbrowser.open(server.origin)).pack(fill="x", pady=3)
        ttk.Button(panel, text="Open my data folder", command=lambda: open_folder(data_dir)).pack(fill="x", pady=3)
        def close():
            window.destroy()
        ttk.Button(panel, text="Stop Director", command=close).pack(fill="x", pady=3)
        window.protocol("WM_DELETE_WINDOW", close)
        window.after(250, lambda: webbrowser.open(server.origin))
        window.mainloop()
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()


def main():
    parser = argparse.ArgumentParser(description="Director desktop launcher")
    parser.add_argument("--self-test-output", type=Path, help=argparse.SUPPRESS)
    options = parser.parse_args()
    try:
        configure_frozen_certificates()
        if options.self_test_output:
            self_test(options.self_test_output)
        else:
            desktop()
    except Exception as error:
        if options.self_test_output:
            options.self_test_output.write_text(json.dumps({"status": "failed", "error": str(error)}), encoding="utf-8")
            raise SystemExit(1)
        try:
            from tkinter import messagebox
            messagebox.showerror("Director could not start", str(error) + "\n\nYour existing data has been preserved.")
        except Exception:
            # Linux sessions without a desktop can still use python -m director.
            if sys.stderr is not None:
                print("Director could not start: " + str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
