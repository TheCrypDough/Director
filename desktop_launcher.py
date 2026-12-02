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
from director.workspace_import import import_workspace_collection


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
                assert shots["total"] > 100, "Curated film collections missing"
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
                    for notice in ("tcl/license.terms", "tk/license.terms", "openssl/LICENSE.txt", "libmpdec/COPYRIGHT.txt"):
                        assert (ROOT / "third-party" / notice).is_file(), "Bundled license missing: " + notice
                    inventory = ROOT / "third-party/linux/package-versions.tsv"
                    if inventory.is_file():
                        for row in inventory.read_text(encoding="utf-8").splitlines()[1:]:
                            package = row.split("\t", 1)[0].split(":", 1)[0]
                            assert (inventory.parent / package / "copyright").is_file(), "Bundled license missing: " + package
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
    from concurrent.futures import ThreadPoolExecutor
    from tkinter import filedialog, messagebox, ttk
    window = tk.Tk()
    window.title("Director")
    window.minsize(470, 340)
    data_dir = default_data_dir(ROOT).resolve()
    server = None
    worker = None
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
        worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="director-collection-import")
        pending = None
        close_after_import = False
        panel = ttk.Frame(window, padding=24)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Director", font=("TkDefaultFont", 24, "bold")).pack(anchor="w")
        ttk.Label(panel, text="Your local film workspace is running.").pack(anchor="w", pady=(8, 2))
        ttk.Label(panel, text="Keep this window open while you work.").pack(anchor="w")
        ttk.Label(panel, text=server.origin, foreground="#666666").pack(anchor="w", pady=(10, 12))
        ttk.Button(panel, text="Open Director", command=lambda: webbrowser.open(server.origin)).pack(fill="x", pady=3)
        status = tk.StringVar()

        def check_import():
            nonlocal pending
            if not pending.done():
                window.after(120, check_import)
                return
            try:
                added = pending.result()
                if added:
                    noun = "frame" if added == 1 else "frames"
                    status.set(f"Added {added:,} new {noun}. Refresh the shot library to see them.")
                else:
                    status.set("These frames are already in your library.")
            except Exception as error:
                status.set("Collection import failed.")
                messagebox.showerror("Could not import film collection", str(error), parent=window)
            finally:
                pending = None
                import_button.state(["!disabled"])
                if close_after_import:
                    window.destroy()

        def select_collection():
            nonlocal pending
            selected = filedialog.askopenfilename(title="Import film collection", parent=window,
                                                  filetypes=[("Director film collection", "*.zip")])
            if selected:
                import_button.state(["disabled"])
                status.set("Importing film collection…")
                pending = worker.submit(import_workspace_collection, server.catalog, selected)
                window.after(120, check_import)

        import_button = ttk.Button(panel, text="Import film collection…", command=select_collection)
        import_button.pack(fill="x", pady=3)
        ttk.Button(panel, text="Open my data folder", command=lambda: open_folder(data_dir)).pack(fill="x", pady=3)
        ttk.Label(panel, textvariable=status, wraplength=420).pack(anchor="w", pady=(4, 0))
        def close():
            nonlocal close_after_import
            if pending is None:
                window.destroy()
            else:
                close_after_import = True
                status.set("Finishing the collection import before closing…")
        ttk.Button(panel, text="Stop Director", command=close).pack(fill="x", pady=3)
        window.protocol("WM_DELETE_WINDOW", close)
        window.after(250, lambda: webbrowser.open(server.origin))
        window.mainloop()
    finally:
        if worker is not None:
            worker.shutdown(wait=True)
        if server is not None:
            server.shutdown()
            server.server_close()


def main():
    parser = argparse.ArgumentParser(description="Director desktop launcher")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--self-test-output", type=Path, help=argparse.SUPPRESS)
    mode.add_argument("--sync", action="store_true", help="Refresh enabled shot sources once without opening Director")
    parser.add_argument("--data-dir", type=Path, help="Workspace for --sync (defaults to the desktop workspace)")
    options = parser.parse_args()
    if options.data_dir is not None and not options.sync:
        parser.error("--data-dir requires --sync; use DIRECTOR_DATA_DIR to choose a desktop workspace")
    try:
        configure_frozen_certificates()
        if options.sync:
            from director.catalog import Catalog

            workspace = (options.data_dir or default_data_dir(ROOT)).resolve()
            result = Catalog(workspace).sync()
            if sys.stdout is not None:
                print(json.dumps(result, indent=2))
            return 0 if result["status"] in {"complete", "already_running"} else 1
        elif options.self_test_output:
            self_test(options.self_test_output)
        else:
            desktop()
    except Exception as error:
        if options.sync:
            if sys.stderr is not None:
                print("Director source refresh failed: " + str(error), file=sys.stderr)
            return 1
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
    raise SystemExit(main())
