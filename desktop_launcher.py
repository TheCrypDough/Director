"""PyInstaller entry point: native lifecycle controls, local browser workspace."""
import argparse
import base64
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback
import urllib.request
import webbrowser
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext

from director import __version__, deck_watch
from director.runtime import WorkspaceInUse, configure_frozen_certificates, default_data_dir, is_newer_version
from director.server import LocalServer, ROOT
from director.drop_library import sync_once


def existing_workspace(folder):
    path = Path(folder).expanduser().resolve()
    markers = ("catalog.sqlite3", "studio.json", "desk.sqlite3", "knowledge/index.json")
    if not path.is_dir() or not any((path / marker).is_file() for marker in markers):
        raise ValueError("Choose an existing Director data folder, such as userdata.")
    return path


def remembered_workspace(default):
    if os.environ.get("DIRECTOR_DATA_DIR"):
        return default
    try:
        choice = json.loads((default / "desktop-workspace.json").read_text(encoding="utf-8"))
        return existing_workspace(choice)
    except (OSError, TypeError, ValueError, RuntimeError):
        return default


def remember_workspace(default, selected):
    if os.environ.get("DIRECTOR_DATA_DIR"):
        return
    default.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(dir=default, mode="w", encoding="utf-8", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(str(selected), stream)
        os.replace(temporary, default / "desktop-workspace.json")
    finally:
        temporary.unlink(missing_ok=True)


class WorkspaceServer:
    def __init__(self, *, schedule=True):
        self.schedule = schedule
        self.path = self.server = self.thread = None

    def open(self, folder):
        path = Path(folder).resolve()
        if self.server is not None and path == self.path:
            return self.server.origin
        # Acquire the replacement before releasing the current workspace lock.
        switch = self.server.studio.switching_workspace() if self.server else nullcontext()
        with switch:
            server = LocalServer(0, path, schedule=self.schedule)
        thread = threading.Thread(target=server.serve_forever, name="director-desktop-http", daemon=True)
        try:
            self.close()
            thread.start()
        except BaseException:
            server.server_close()
            raise
        self.path, self.server, self.thread = path, server, thread
        return server.origin

    def close(self):
        if self.server is not None:
            self.server.shutdown()
            self.thread.join()
            self.server.server_close()
            self.server = self.thread = None


def self_test_jpeg():
    """A synthetic 2-by-2 teal JPEG for isolated verification."""
    return base64.b64decode(
        "/9j/4AAQSkZJRgABAgAAAQABAAD/2wBDAAgEBAQEBAUFBQUFBQYGBgYGBgYGBgYGBgYHBwcI"
        "CAgHBwcGBgcHCAgICAkJCQgICAgJCQoKCgwMCwsODg4RERT/xABMAAEBAAAAAAAAAAAAAAAA"
        "AAAABgEBAQAAAAAAAAAAAAAAAAAABQcQAQAAAAAAAAAAAAAAAAAAAAARAQAAAAAAAAAAAAAA"
        "AAAAAAD/wAARCAACAAIDASIAAhEAAxEA/9oADAMBAAIRAxEAPwCZAKp+/9k="
    )


def verify_image_search_runtime():
    import numpy as np
    import onnxruntime
    import PIL
    from PIL import Image
    import tokenizers

    with Image.open(io.BytesIO(self_test_jpeg())) as image:
        pixels = np.array(image.convert("RGB"), dtype=np.uint8)
    assert pixels.shape == (2, 2, 3) and np.allclose(pixels[0, 0], [0, 128, 127], atol=2), "Pillow could not decode the test JPEG"
    assert "CPUExecutionProvider" in onnxruntime.get_available_providers(), "ONNX CPU execution provider is missing"
    tensor = onnxruntime.OrtValue.ortvalue_from_numpy(pixels)
    assert np.array_equal(tensor.numpy(), pixels), "ONNX Runtime could not read the NumPy image tensor"
    words = tokenizers.models.WordLevel({"[UNK]": 0, "frame": 1}, unk_token="[UNK]")
    assert tokenizers.Tokenizer(words).encode("frame").ids == [1], "Tokenizers could not encode the test text"
    return {"onnxruntime": onnxruntime.__version__, "numpy": np.__version__,
            "pillow": PIL.__version__, "tokenizers": tokenizers.__version__}


def verify_workspace_reopen(directory, client):
    workspace = WorkspaceServer(schedule=False)
    sources = [directory / "Camera references", directory / "Prompt references"]
    source_bytes = [b"# Camera\nChoose the lens and lighting for the frame.\n",
                    b"# Prompt\nKeep the prompt linked to the production scene.\n"]
    for folder, content in zip(sources, source_bytes):
        folder.mkdir()
        (folder / "guide.md").write_bytes(content)
    try:
        previous = directory / "Previous workspace"
        workspace.open(previous)
        imported = workspace.server.knowledge.import_sources(sources)
        assert imported["ok"] and imported["documents"] == 2 and imported["skills"] > 0, "Native reference import failed"
        studio = workspace.server.studio
        board = studio.handle("POST", "/api/studio/boards", {"title": "Existing project"})["board"]
        workspace.open(directory / "New workspace")
        assert workspace.server.knowledge.verify()["documents"] == 0, "Workspaces mix reference content"
        origin = workspace.open(existing_workspace(previous))
        with client.open(origin + "/api/knowledge/status", timeout=10) as response:
            knowledge = json.load(response)
        with client.open(origin + "/api/knowledge/skills", timeout=10) as response:
            skills = json.load(response)["skills"]
        with client.open(origin + "/api/studio/boards", timeout=10) as response:
            boards = json.load(response)["boards"]
        assert knowledge["documents"] == 2 and knowledge["private_skills"] == imported["skills"], "Reopened knowledge is missing"
        assert sum(skill["scope"] == "private" for skill in skills) == imported["skills"], "Private skill editions are missing"
        assert any(saved["id"] == board["id"] for saved in boards), "Reopened project is missing"
        assert [(folder / "guide.md").read_bytes() for folder in sources] == source_bytes, "Reference source files changed"
        return {"documents": 2, "private_skills": knowledge["private_skills"], "existing_project": "reopened"}
    finally:
        workspace.close()


def verify_clip_playback(server, get, ffmpeg, client, session):
    """Exercise the desktop inbox, frame lookup and temporary playback route."""
    folder = server.catalog.shotdeck_inbox_path()
    folder.mkdir(exist_ok=True)
    video = folder / "Test_FRAME123.mp4"
    args = [ffmpeg, "-nostdin", "-v", "error"]
    for command in (
        ["-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=1",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-c:a", "aac", str(video)],
        ["-ss", "0.5", "-i", str(video), "-frames:v", "1", "-q:v", "2", str(video.with_suffix(".jpg"))],
    ):
        subprocess.run([*args, *command], check=True, capture_output=True, timeout=15,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    report = server.catalog.sync(inbox_only=True)["shotdeck_inbox"]
    assert report.get("processed_pairs") == 1, "Synthetic motion pair failed verification"
    still, = json.loads(get("/api/shots?collection=shotdeck&motion=matched"))["shots"]
    clip, = json.loads(get("/api/desk/matched-clips?id=" + still["id"]))["clips"]
    lookup = urllib.request.Request(server.origin + "/api/desk/matched-frame",
        data=json.dumps({"id": still["id"], "clip_id": clip["id"]}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": server.origin, "X-Director-Token": session["token"]})
    with client.open(lookup, timeout=30) as reply:
        position = json.load(reply)
    assert position["frame_index"] == 12 and position["frame_count"] == 24, "Wrong frame in synthetic clip"
    assert abs(position["starts_at"] - 0.5) < 0.001 and 0.5 <= position["seconds"] < 13 / 24
    preview = urllib.request.Request(server.origin + "/api/desk/clip-preview",
        data=json.dumps({"id": clip["id"]}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": server.origin, "X-Director-Token": session["token"]})
    with client.open(preview, timeout=30) as reply:
        assert reply.headers.get_content_type() == "video/mp4" and reply.headers["Cache-Control"] == "no-store"
        sample = reply.read()
    assert sample[4:8] == b"ftyp" and b"avc1" in sample and b"mp4a" in sample
    subprocess.run([*args, "-xerror", "-f", "mov", "-i", "pipe:0", "-map", "0:v:0", "-map", "0:a:0",
                    "-f", "null", "-"], input=sample, capture_output=True, check=True, timeout=15,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert get(clip["url"]) == video.read_bytes(), "Playback preview changed the imported MP4"

    def post_clip(action, payload):
        request = urllib.request.Request(server.origin + "/api/shots/" + clip["id"] + "/" + action,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": server.origin, "X-Director-Token": session["token"]})
        with client.open(request, timeout=30) as reply:
            return json.load(reply)

    strip = post_clip("cuts", {})
    assert strip["previews"] and strip["previews"][0]["yuv420"], "No clip previews"
    selection = {"time_ms": 501, "shot_size": "Wide shot"}
    capture = post_clip("frame", selection)
    saved = capture["shot"]
    assert capture["created"] and saved["provenance_kind"] == "clip_frame"
    assert saved["private_shotdeck_reference"] and saved["source_clip_id"] == clip["id"]
    assert saved["shot_size"] == "Wide shot" and saved["source_clip_frame_ms"] == 500
    assert get(saved["image_url"]).startswith(b"\x89PNG\r\n\x1a\n")
    repeat = post_clip("frame", selection)
    assert not repeat["created"] and repeat["shot"]["id"] == saved["id"]
    return {"matched_frame": position, "clip_preview": "avc1+mp4a-original-preserved",
            "clip_capture": "filmstrip-png-private-deduplicated"}


def self_test(output):
    """Exercise bundled resources and a real loopback server without a GUI."""
    with tempfile.TemporaryDirectory(prefix="director-bundle-check-") as directory:
        with LocalServer(0, Path(directory), schedule=False) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                def get(path):
                    with client.open(server.origin + path, timeout=10) as response:
                        return response.read()

                session = json.loads(get("/api/session"))
                shots = json.loads(get("/api/shots?page_size=1"))
                sources = json.loads(get("/api/sources"))["sources"]
                page = get("/")
                assert session.get("token"), "Session token unavailable"
                assert session.get("version") == __version__, "Running Director version differs from the bundle"
                assert shots["total"] == 0, "Pristine workspace contains reference shots"
                assert not any(source["enabled"] for source in sources), "Pristine workspace has enabled feeds"
                assert b"<html" in page.lower(), "Bundled web interface missing"
                assert json.loads(get("/api/shotdeck/status"))["total"] == 0, "Pristine ShotDeck view contains shots"
                scoped = "/api/shots?collection=shotdeck&page_size=1"
                original = self_test_jpeg()
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr("test-frame.jpg", original)
                request = urllib.request.Request(server.origin + "/api/shotdeck/import?shot_size=Wide+shot",
                    data=archive.getvalue(), headers={"Content-Type": "application/zip", "Origin": server.origin,
                    "X-Director-Token": session["token"]})
                with client.open(request, timeout=10) as reply:
                    assert reply.status == 201
                scoped_shots = json.loads(get(scoped))
                assert scoped_shots["total"] == 1, "Synthetic ShotDeck frame missing"
                frame = scoped_shots["shots"][0]
                assert frame["shot_size"] == "Wide shot", "Framing missing"
                assert frame["provenance_kind"] == "shotdeck_reference", "ShotDeck provenance missing"
                assert json.loads(get("/api/shotdeck/status"))["total"] == 1, "ShotDeck count did not update"
                assert get(frame["image_url"]) == original, "Reference pixels changed"
                for action, state in (("archive", "archived"), ("trash", "trashed"), ("restore", "active")):
                    move = urllib.request.Request(server.origin + "/api/shot-lifecycle",
                        data=json.dumps({"action": action, "ids": [frame["id"]]}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "Origin": server.origin,
                                 "X-Director-Token": session["token"]})
                    with client.open(move, timeout=10) as reply:
                        assert json.load(reply)["state"] == state, "Saved shot lifecycle state differs"
                    visible = json.loads(get(scoped))
                    assert visible["total"] == int(state == "active"), "Shot lifecycle browse count differs"
                    if state != "active":
                        recovery = json.loads(get("/api/shot-lifecycle?state=" + state))
                        assert [shot["id"] for shot in recovery["shots"]] == [frame["id"]], "Shot missing from recovery"
                    assert get(frame["image_url"]) == original, "Shot lifecycle changed reference pixels"
                assert (ROOT / "skills" / "director-reference-workflow" / "SKILL.md").is_file(), "Public workflow skill missing"
                assert (ROOT / "docs" / "sources.md").is_file(), "Attribution documentation missing"
                assert b"PolyForm Noncommercial License 1.0.0" in (ROOT / "LICENSE").read_bytes(), "Director license missing"
                assert (ROOT / "static/fonts/OFL.txt").is_file(), "Instrument Serif font license missing"
                assert (ROOT / "docs/third-party.md").is_file(), "Third-party notices missing"
                frozen = bool(getattr(sys, "frozen", False))
                if frozen:
                    for folder in ("director/seeds", "director/collections", "docs/screenshots"):
                        assert not (ROOT / folder).exists(), "Catalog or sample assets found in bundle: " + folder
                    for pattern in ("third-party/python/LICENSE*", "certifi-*.dist-info/licenses/LICENSE*",
                                    "pyinstaller-*.dist-info/licenses/COPYING.txt", "numpy-*.dist-info/LICENSE.txt",
                                    "pillow-*.dist-info/licenses/LICENSE", "tokenizers-*.dist-info/sboms/*.json"):
                        assert any(p.is_file() for p in ROOT.glob(pattern)), "Bundled license missing: " + pattern
                    for notice in ("tcl/license.terms", "tk/license.terms", "openssl/LICENSE.txt", "libmpdec/COPYRIGHT.txt",
                                   "clip/LICENSE.txt", "onnxruntime/LICENSE", "onnxruntime/ThirdPartyNotices.txt",
                                   "tokenizers/LICENSE.txt", "tokenizers/THIRD-PARTY-NOTICES.txt"):
                        assert (ROOT / "third-party" / notice).is_file(), "Bundled license missing: " + notice
                    for pattern in ("*.onnx", "*.ort", "tokenizer.json"):
                        assert not any(ROOT.rglob(pattern)), "Image-search model data found in bundle: " + pattern
                    inventory = ROOT / "third-party/linux/package-versions.tsv"
                    if inventory.is_file():
                        for row in inventory.read_text(encoding="utf-8").splitlines()[1:]:
                            package = row.split("\t", 1)[0].split(":", 1)[0]
                            assert (inventory.parent / package / "copyright").is_file(), "Bundled license missing: " + package
                result = {"status": "ok", "version": __version__, "frozen": frozen,
                          "shots": shots["total"], "disabled_sources": len(sources), "static_bytes": len(page),
                          "fixture_image_bytes": len(original),
                          "private_fixture_import": "byte-identical", "shot_lifecycle": "archive-trash-restore"}
                if frozen:
                    result["image_search_runtime"] = verify_image_search_runtime()
                if os.environ.get("DIRECTOR_CHECK_GAMEBRAIN") == "1":
                    bridge = server.combined
                    fixture = bridge.root / "fixtures" / "film" / "director" / "sequence.json"
                    packet = fixture.read_text(encoding="utf-8")
                    native = bridge._run(dict(action="import", snapshot=packet, projectKind="film"))
                    assert native["frameCount"] == 156 and native["status"] == "imported"
                    assert bridge.launch()["url"].startswith("http://d-")
                    shot = json.loads(packet)["placements"][2]
                    note = bridge._run(dict(action="review", snapshot=packet, receipt=native["receipt"],
                                            note="nt_smoke", text="Hold.", offset=7,
                                            placement=shot["placement"], shot=shot["shot"]))
                    assert note["frame"] == 127
                    result["combined_studio"] = "156 frames, session and return at 127"
                if ffmpeg := shutil.which("ffmpeg"):
                    result.update(verify_clip_playback(server, get, ffmpeg, client, session))
            finally:
                server.shutdown()
                thread.join(timeout=3)
        result["workspace_reopen"] = verify_workspace_reopen(Path(directory), client)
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
    from tkinter import filedialog, messagebox, ttk
    window = tk.Tk()
    window.title("Director")
    window.geometry("560x520")
    window.minsize(500, 520)
    default = default_data_dir(ROOT).resolve()
    workspace = WorkspaceServer()
    importer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="director-reference-import")
    pending_import = None

    def resolve_running_workspace(path, conflict, *, startup=False):
        running_version = conflict.running_version()
        if running_version == __version__ and webbrowser.open(conflict.url):
            return False

        if startup:
            window.withdraw()
        dialog = tk.Toplevel(window)
        dialog.title("Director workspace already open")
        if not startup:
            dialog.transient(window)
        panel = ttk.Frame(dialog, padding=24)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text=str(path), wraplength=440).pack(anchor="w", pady=(0, 8))
        status = tk.StringVar()
        ttk.Label(panel, textvariable=status, wraplength=440).pack(anchor="w", pady=(0, 16))
        actions = ttk.Frame(panel)
        actions.pack(anchor="e")
        opened = False

        def update_status():
            status.set(conflict.handoff_message(running_version, __version__))
            open_running.state(["!disabled" if running_version is not None else "disabled"])
            retry_button.state(["disabled" if is_newer_version(running_version, __version__) else "!disabled"])

        def retry():
            nonlocal opened, conflict, running_version
            try:
                workspace.open(path)
            except WorkspaceInUse as error:
                conflict = error
                running_version = conflict.running_version()
                update_status()
                return
            except Exception as error:
                messagebox.showerror("Could not open workspace", str(error), parent=dialog)
                return
            opened = True
            dialog.destroy()

        open_running = ttk.Button(actions, text="Open running workspace",
            command=lambda: webbrowser.open(conflict.url))
        open_running.pack(side="left")
        retry_button = ttk.Button(actions, text="Retry", command=retry)
        retry_button.pack(side="left", padx=8)
        ttk.Button(actions, text="Cancel", command=dialog.destroy).pack(side="left")
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        update_status()
        dialog.wait_visibility()
        dialog.grab_set()
        dialog.wait_window()
        if startup and opened:
            window.deiconify()
        return opened

    try:
        startup_path = remembered_workspace(default)
        try:
            try:
                workspace.open(startup_path)
            except WorkspaceInUse:
                raise
            except Exception as error:
                if startup_path == default:
                    raise
                startup_path = default
                workspace.open(startup_path)
                messagebox.showwarning("Could not open the saved workspace",
                    "Director opened its default workspace instead.\n\n" + str(error), parent=window)
        except WorkspaceInUse as error:
            if not resolve_running_workspace(startup_path, error, startup=True):
                window.destroy()
                return

        panel = ttk.Frame(window, padding=(24, 18))
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Director", font=("TkDefaultFont", 24, "bold")).pack(anchor="w")
        ttk.Label(panel, text="Keep this window open while you work.").pack(anchor="w", pady=(4, 8))
        ttk.Label(panel, text="Current workspace").pack(anchor="w")
        workspace_label = tk.StringVar(value=str(workspace.path))
        ttk.Label(panel, textvariable=workspace_label, wraplength=450).pack(anchor="w", pady=(1, 0))
        address = tk.StringVar(value=workspace.server.origin)
        ttk.Label(panel, textvariable=address).pack(anchor="w", pady=(1, 12))
        inbox_label = tk.StringVar(value=str(workspace.server.catalog.shotdeck_inbox_path()))
        watch_label = tk.StringVar()

        def open_director():
            webbrowser.open(workspace.server.origin)

        def fit_window():
            window.update_idletasks()
            window.minsize(500, max(520, panel.winfo_reqheight()))

        def choose_workspace():
            folder = filedialog.askdirectory(parent=window, title="Open an existing Director workspace",
                initialdir=str(workspace.path), mustexist=True)
            if not folder:
                return
            try:
                selected = existing_workspace(folder)
                workspace.open(selected)
            except WorkspaceInUse as error:
                if not resolve_running_workspace(selected, error):
                    return
            except Exception as error:
                messagebox.showerror("Could not open workspace", str(error), parent=window)
                return
            workspace_label.set(str(workspace.path))
            address.set(workspace.server.origin)
            inbox_label.set(str(workspace.server.catalog.shotdeck_inbox_path()))
            import_status.set("")
            refresh_zip_watch()
            try:
                remember_workspace(default, selected)
            except OSError as error:
                messagebox.showwarning("Workspace opened for this session",
                    "Director could not remember the selection.\n\n" + str(error), parent=window)
            open_director()

        def set_inbox(folder):
            catalog = workspace.server.catalog
            try:
                catalog.set_shotdeck_inbox(folder)
            except (OSError, ValueError) as error:
                messagebox.showerror("Could not set the ShotDeck inbox", str(error), parent=window)
                return
            inbox_label.set(str(catalog.shotdeck_inbox_path()))
            fit_window()

        def choose_inbox():
            current = workspace.server.catalog.shotdeck_inbox_path()
            selection = filedialog.askdirectory(parent=window, title="Choose a folder for ShotDeck deck exports",
                initialdir=str(current if current.is_dir() else workspace.path), mustexist=True)
            if selection:
                set_inbox(selection)

        def refresh_zip_watch():
            watched = deck_watch.folder(workspace.server.catalog)
            watch_label.set(str(watched) if watched else "Off")
            watch_button.configure(text="Change ZIP folder…" if watched else "Watch ZIP folder…")
            stop_watch_button.state(["!disabled" if watched else "disabled"])
            manage_followed_button.state(["!disabled" if watched else "disabled"])
            fit_window()

        def set_zip_watch(folder):
            try:
                deck_watch.configure(workspace.server.catalog, folder)
            except (OSError, ValueError) as error:
                messagebox.showerror("Could not update the ShotDeck ZIP watch", str(error), parent=window)
            refresh_zip_watch()

        def choose_zip_watch():
            watched = deck_watch.folder(workspace.server.catalog)
            initial = watched if watched and watched.is_dir() else workspace.path
            selected = filedialog.askdirectory(parent=window, title="Choose a folder to watch for ShotDeck ZIPs",
                initialdir=str(initial), mustexist=True)
            if selected and messagebox.askyesno(
                "Watch this folder for ShotDeck ZIPs?",
                f"{selected}\n\nDirector will import matching ShotDeck deck ZIPs already in this folder and future "
                "exports into this workspace. JPEGs, MP4s, and other files are ignored. All originals stay in place.",
                default=messagebox.NO, parent=window,
            ):
                set_zip_watch(Path(selected))

        def manage_followed_zips():
            catalog = workspace.server.catalog
            watched = deck_watch.folder(catalog)
            if watched is None:
                refresh_zip_watch()
                return

            dialog = tk.Toplevel(window)
            dialog.title("Followed ShotDeck ZIPs")
            dialog.transient(window)
            dialog.geometry("530x265")
            dialog.minsize(400, 245)
            body = ttk.Frame(dialog, padding=16)
            body.pack(fill="both", expand=True)
            ttk.Label(body, text="Director follows replacements and numbered copies such as My Deck (1).zip.",
                      wraplength=365).pack(anchor="w", pady=(0, 8))

            files = ttk.Frame(body)
            files.pack(fill="both", expand=True)
            files.rowconfigure(0, weight=1)
            files.columnconfigure(0, weight=1)
            names = tk.Listbox(files, selectmode="browse", exportselection=False, height=6)
            names.grid(row=0, column=0, sticky="nsew")
            vertical = ttk.Scrollbar(files, orient="vertical", command=names.yview)
            vertical.grid(row=0, column=1, sticky="ns")
            horizontal = ttk.Scrollbar(files, orient="horizontal", command=names.xview)
            horizontal.grid(row=1, column=0, sticky="ew")
            names.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)

            def update_stop_button(_event=None):
                stop_following.state(["!disabled" if names.curselection() else "disabled"])

            def show_names(status):
                names.delete(0, tk.END)
                for name in status.get("followed", []):
                    names.insert(tk.END, name)
                update_stop_button()

            def follow_zip():
                selected = filedialog.askopenfilename(parent=dialog, title="Choose a ShotDeck ZIP to follow",
                    initialdir=str(watched), filetypes=[("ZIP archives", ("*.zip", "*.ZIP")), ("All files", "*")])
                if selected:
                    try:
                        show_names(deck_watch.follow(catalog, Path(selected)))
                    except (OSError, ValueError) as error:
                        messagebox.showerror("Could not follow the ShotDeck ZIP", str(error), parent=dialog)

            def forget_zip():
                selection = names.curselection()
                if not selection:
                    return
                try:
                    if deck_watch.folder(catalog) != watched:
                        raise ValueError("The watched folder changed. Reopen the followed ZIPs list.")
                    show_names(deck_watch.forget(catalog, names.get(selection[0])))
                except (OSError, ValueError) as error:
                    messagebox.showerror("Could not stop following the ShotDeck ZIP", str(error), parent=dialog)

            actions = ttk.Frame(body)
            actions.pack(fill="x", pady=(10, 0))
            ttk.Button(actions, text="Follow ZIP…", command=follow_zip).pack(side="left")
            stop_following = ttk.Button(actions, text="Stop following", command=forget_zip)
            stop_following.pack(side="left", padx=8)
            ttk.Button(actions, text="Done", command=dialog.destroy).pack(side="right")
            names.bind("<<ListboxSelect>>", update_stop_button)
            dialog.bind("<Escape>", lambda _event: dialog.destroy())
            show_names(deck_watch.status(catalog))
            dialog.wait_visibility()
            dialog.grab_set()
            names.focus_set()

        def finish_import():
            nonlocal pending_import
            if not pending_import.done():
                window.after(150, finish_import)
                return
            try:
                result = pending_import.result()
                summary = f"Knowledge now has {result['documents']:,} source files and {result['skills']:,} private skills."
                import_status.set(f"{result['documents']:,} source files · {result['skills']:,} private skills")
                if result["ok"]:
                    messagebox.showinfo("References imported", summary, parent=window)
                else:
                    issues = result["import_errors"]
                    details = "\n".join(f"{Path(item['path']).name}: {item['error']}" for item in issues[:4])
                    messagebox.showwarning("Reference import needs attention",
                        summary + f"\n\n{len(issues)} import errors and {len(result['failures'])} verification failures.\n" + details,
                        parent=window)
                webbrowser.open(workspace.server.origin + "/#book")
            except Exception as error:
                import_status.set("Reference import failed.")
                messagebox.showerror("Could not import references", str(error), parent=window)
            finally:
                pending_import = None
                choose_button.state(["!disabled"])
                import_button.state(["!disabled"])

        def import_references():
            nonlocal pending_import
            folders = []
            initial = workspace.path.parent
            while True:
                folder = filedialog.askdirectory(parent=window, title="Choose a reference source folder",
                    initialdir=str(initial), mustexist=True)
                if not folder:
                    return
                folders.append(Path(folder))
                initial = folders[-1].parent
                more = messagebox.askyesnocancel("Import reference folders",
                    f"{len(folders)} selected. Choose Yes to add another folder or No to import now.",
                    default=messagebox.NO, parent=window)
                if more is None:
                    return
                if not more:
                    break
            choose_button.state(["disabled"])
            import_button.state(["disabled"])
            import_status.set("Importing references…")
            pending_import = importer.submit(workspace.server.knowledge.import_sources, folders)
            window.after(150, finish_import)

        def close():
            if pending_import is not None:
                messagebox.showinfo("Reference import in progress", "Wait for the import to finish before closing Director.",
                    parent=window)
                return
            window.destroy()

        workspace_controls = ttk.Frame(panel)
        workspace_controls.pack(fill="x")
        workspace_controls.columnconfigure((0, 1), weight=1, uniform="workspace")
        ttk.Button(workspace_controls, text="Open Director", command=open_director).grid(
            row=0, column=0, sticky="ew", padx=(0, 4), pady=3)
        ttk.Button(workspace_controls, text="Open my data folder", command=lambda: open_folder(workspace.path)).grid(
            row=0, column=1, sticky="ew", padx=(4, 0), pady=3)
        choose_button = ttk.Button(workspace_controls, text="Open existing workspace…", command=choose_workspace)
        choose_button.grid(row=1, column=0, sticky="ew", padx=(0, 4), pady=3)
        import_button = ttk.Button(workspace_controls, text="Import reference folders…", command=import_references)
        import_button.grid(row=1, column=1, sticky="ew", padx=(4, 0), pady=3)
        import_status = tk.StringVar()
        ttk.Label(panel, textvariable=import_status, wraplength=450).pack(anchor="w", pady=(6, 6))
        ttk.Label(panel, text="ShotDeck inbox").pack(anchor="w")
        ttk.Label(panel, textvariable=inbox_label, wraplength=450).pack(anchor="w", pady=(1, 4))
        inbox_controls = ttk.Frame(panel)
        inbox_controls.pack(fill="x", pady=(0, 8))
        ttk.Button(inbox_controls, text="Choose inbox folder…", command=choose_inbox).pack(side="left")
        ttk.Button(inbox_controls, text="Use workspace inbox", command=lambda: set_inbox(None)).pack(side="left", padx=(8, 0))
        ttk.Label(panel, text="Automatic ShotDeck ZIP imports").pack(anchor="w")
        ttk.Label(panel, textvariable=watch_label, wraplength=450).pack(anchor="w", pady=(1, 4))
        watch_controls = ttk.Frame(panel)
        watch_controls.pack(fill="x", pady=(0, 8))
        watch_button = ttk.Button(watch_controls, command=choose_zip_watch)
        watch_button.pack(side="left")
        stop_watch_button = ttk.Button(watch_controls, text="Stop watching", command=lambda: set_zip_watch(None))
        stop_watch_button.pack(side="left", padx=(8, 0))
        manage_followed_button = ttk.Button(watch_controls, text="Manage followed ZIPs…", command=manage_followed_zips)
        manage_followed_button.pack(side="left", padx=(8, 0))
        ttk.Button(panel, text="Stop Director", command=close).pack(fill="x", pady=3)
        refresh_zip_watch()
        window.protocol("WM_DELETE_WINDOW", close)
        window.after(250, open_director)
        window.mainloop()
    finally:
        importer.shutdown()
        workspace.close()


def main():
    parser = argparse.ArgumentParser(description="Director desktop launcher")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--self-test-output", type=Path, help=argparse.SUPPRESS)
    mode.add_argument("--sync", action="store_true", help="Refresh enabled shot sources once without opening Director")
    parser.add_argument("--index-search", action="store_true",
                        help="With --sync, index new local stills and clips using the installed search model")
    parser.add_argument("--tuesday-drops", action="store_true", help="With --sync, also check ShotDeck's public release notices when due")
    mode.add_argument("--set-shotdeck-inbox", type=Path, metavar="FOLDER", help="Watch an existing folder for ShotDeck deck ZIPs")
    mode.add_argument("--reset-shotdeck-inbox", action="store_true", help="Watch the workspace's default ShotDeck inbox")
    mode.add_argument("--watch-shotdeck-zips", type=Path, metavar="FOLDER",
                      help="Import existing and future ShotDeck ZIP exports from an additional folder")
    mode.add_argument("--stop-watching-shotdeck-zips", action="store_true", help="Stop watching the additional ZIP folder")
    mode.add_argument("--follow-shotdeck-zip", type=Path, metavar="FILE",
                      help="Follow an exact ZIP filename using its absolute path in the watched folder")
    mode.add_argument("--forget-shotdeck-zip", metavar="NAME",
                      help="Stop following a ZIP by its filename including .zip")
    mode.add_argument("--mcp", action="store_true", help="Serve a workspace over read-only MCP stdio")
    parser.add_argument("--due-only", action="store_true", help="With --sync, refresh remote feeds only when due")
    parser.add_argument("--data-dir", type=Path, help="Workspace for a headless command (required for --mcp)")
    options = parser.parse_args()
    if options.index_search and not options.sync:
        parser.error("--index-search requires --sync")
    if options.due_only and not options.sync:
        parser.error("--due-only requires --sync")
    if options.tuesday_drops and not options.sync:
        parser.error("--tuesday-drops requires --sync")
    if options.mcp:
        if options.data_dir is None or not options.data_dir.is_dir():
            parser.error("--mcp requires --data-dir pointing to an existing Director workspace.")
        if sys.stdin is None or sys.stdout is None:
            parser.error("MCP requires stdin and stdout. Use Director-MCP.exe on Windows.")
        from director.studio_mcp import serve

        serve(options.data_dir.resolve(), sys.stdin.buffer, sys.stdout.buffer)
        return 0
    configure_inbox = options.set_shotdeck_inbox is not None or options.reset_shotdeck_inbox
    configure_watch = options.watch_shotdeck_zips is not None or options.stop_watching_shotdeck_zips
    configure_followed = options.follow_shotdeck_zip is not None or options.forget_shotdeck_zip is not None
    headless = options.sync or configure_inbox or configure_watch or configure_followed
    if options.data_dir is not None and not headless:
        parser.error("Use --data-dir with --sync, --mcp, or a ShotDeck settings command.")
    try:
        configure_frozen_certificates()
        if headless:
            from director.catalog import Catalog

            workspace = (options.data_dir or remembered_workspace(default_data_dir(ROOT).resolve())).resolve()
            catalog = Catalog(workspace)
            if configure_inbox:
                catalog.set_shotdeck_inbox(options.set_shotdeck_inbox)
                if sys.stdout is not None:
                    print(json.dumps(catalog.source_status()["shotdeck_inbox"], indent=2))
                return 0
            if configure_watch or configure_followed:
                if options.follow_shotdeck_zip is not None:
                    status = deck_watch.follow(catalog, options.follow_shotdeck_zip)
                elif options.forget_shotdeck_zip is not None:
                    status = deck_watch.forget(catalog, options.forget_shotdeck_zip)
                else:
                    status = deck_watch.configure(catalog, options.watch_shotdeck_zips)
                if sys.stdout is not None:
                    output = {"enabled": status["enabled"], "folder_name": status["folder_name"] or None}
                    if configure_followed:
                        output["followed"] = status.get("followed", [])
                    print(json.dumps(output, indent=2))
                return 0
            result = sync_once(catalog, options.due_only, options.tuesday_drops, options.index_search)
            if sys.stdout is not None:
                print(json.dumps(result, indent=2))
            return 0 if result["status"] in {"complete", "already_running"} else 1
        elif options.self_test_output:
            self_test(options.self_test_output)
        else:
            desktop()
    except Exception as error:
        if headless:
            if sys.stderr is not None:
                action = "source refresh"
                if configure_inbox:
                    action = "inbox setup"
                elif configure_watch:
                    action = "ZIP watch setup"
                elif configure_followed:
                    action = "followed ZIP setup"
                print(f"Director {action} failed: {error}", file=sys.stderr)
            return 1
        if options.self_test_output:
            failure = {"status": "failed", "error": str(error)[:2000],
                       "traceback": traceback.format_exc(limit=12)[-6000:]}
            options.self_test_output.write_text(json.dumps(failure, indent=2) + "\n", encoding="utf-8")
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
