"""Create an offline event player from a verified, finished Director movie."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import tempfile
import zipfile


INDEX = """<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; media-src 'self' file:">
<title>Director · Cinematic playback</title>
<style>
body{margin:0;background:#101215;color:#f4f2ea;font:1rem/1.5 system-ui}
main{max-width:64rem;margin:8vh auto;padding:0 5vw}
p{color:#b6bbbf}h1{font-size:clamp(2rem,5vw,4rem);font-weight:540;letter-spacing:-.045em;margin:.4em 0}
video{width:100%;max-height:62vh;background:black}
button{font:inherit;font-weight:600;background:#facc74;color:#101215;border:0;border-radius:.35em;padding:.8em 1.3em;cursor:pointer}
button:focus-visible{outline:3px solid white;outline-offset:4px}
button:disabled{opacity:.5}small{color:#facc74;letter-spacing:.14em}
</style>
<main><small>DIRECTOR &nbsp; / &nbsp; GAME CINEMATIC</small>
<h1>Playback rehearsal</h1>
<video hidden playsinline preload="metadata" src="movie.mp4"></video>
<button id="play">Trigger scene</button> <button id="skip" hidden>Skip scene</button>
<p role="status">Game controls ready. Trigger the scene to test the cut.</p></main>
<script type="module">
/* BINDING */
const play = document.querySelector('#play');
const status = document.querySelector('[role=status]');
bindCinematic({
  target: window, event: 'director:play',
  video: document.querySelector('video'), skip: document.querySelector('#skip'),
  onControl(ready) {
    play.disabled = !ready;
    if (!ready) status.textContent = 'Playing cinematic. Game controls suspended.';
  },
  onFinish(reason) {
    status.textContent = ({ended:'Scene finished.', skip:'Scene skipped.', error:'Playback failed. Check movie.mp4.'})[reason] + ' Game controls restored.';
  }
});
play.onclick = () => window.dispatchEvent(new CustomEvent('director:play'));
</script></html>"""


@contextmanager
def cinematic_kit(movie, manifest):
    if not movie or not manifest:
        raise ValueError("Select a completed MP4 render.")
    expected = json.loads(manifest.read_text(encoding="utf-8")).get("sha256")
    binding = (Path(__file__).resolve().parent.parent / "static" / "cinematic.js").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="director-playback-") as folder:
        path = Path(folder) / "Director cinematic.zip"
        digest = hashlib.sha256()
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
            with movie.open("rb") as source, archive.open("movie.mp4", "w", force_zip64=True) as out:
                while chunk := source.read(1024 * 1024):
                    digest.update(chunk)
                    out.write(chunk)
            if digest.hexdigest() != expected:
                raise ValueError("The film no longer matches the render manifest. Render it again before packaging.")
            archive.writestr("cinematic.js", binding)
            archive.writestr("index.html", INDEX.replace("/* BINDING */", binding))
            archive.writestr("README.txt", """Director game cinematic

Extract all three files together and open index.html. Test completion, skip and replay.
For a browser game, import { bindCinematic } from './cinematic.js' and follow the
example in index.html. Connect onControl to your own input handler. Dispatch
director:play from a player action. Call the returned function when leaving the scene.

Keep the original Director manifest for credits and permissions. This kit contains
the finished picture and sound. Review them before sharing. No upload is required.
""")
        yield path
