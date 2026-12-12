"""Windows-side ReceiverLab bridge. No I/O on import. One TS source per session."""
import argparse
import atexit
from collections import deque
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import queue
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time

from .client import Tuner
from .transport import Transport

PLAYER = Path(__file__).with_name("player")
BLOCK = 512 * 188
ASSETS = {"index.html": "text/html; charset=utf-8", "player.js": "application/javascript",
          "player.css": "text/css", "hls.light.min.js": "application/javascript"}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # URLs include a random per-session path.

    def do_GET(self):
        bridge = self.server.bridge
        prefix = bridge._prefix
        path = self.path.partition("?")[0]
        if self.headers.get("Host") != bridge._host or not path.startswith(prefix):
            return self.send_error(404)
        name = path[len(prefix):] or "index.html"
        try:
            if name == "status.json":
                mime = "application/json"
                body = json.dumps(bridge.status(), allow_nan=False).encode()
            elif name in ASSETS:
                mime = ASSETS[name]
                body = (PLAYER / name).read_bytes()
            elif name == "live.m3u8" or re.fullmatch(r"part[0-9]+\.ts", name):
                mime = "application/vnd.apple.mpegurl" if name.endswith("m3u8") else "video/mp2t"
                body = (bridge._root / name).read_bytes()
            else:
                return self.send_error(404)
        except FileNotFoundError:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; media-src 'self' blob:; "
                         "worker-src 'self' blob:; object-src 'none'; base-uri 'none'; "
                         "frame-ancestors 'self' http://localhost:* http://127.0.0.1:* "
                         "https://localhost:* https://127.0.0.1:*")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionError, TimeoutError):
            pass


def _encoder(exe, sid):
    # Always pick the requested service, not FFmpeg's default or an adjacent SID.
    return [exe, "-nostdin", "-hide_banner", "-loglevel", "warning", "-f", "mpegts",
            "-analyzeduration", "1200000", "-probesize", "2400000", "-i", "pipe:0",
            "-map", f"0:p:{sid}:v:0", "-map", f"0:p:{sid}:a:0", "-sn", "-dn",
            "-vf", "yadif=mode=send_frame:parity=auto:deint=interlaced,scale=960:540,setsar=1",
            "-c:v", "libx264", "-preset", "veryfast", "-threads", "3", "-tune", "zerolatency",
            "-pix_fmt", "yuv420p", "-crf", "22", "-maxrate", "3M", "-bufsize", "5M",
            "-g", "30", "-sc_threshold", "0", "-c:a", "aac", "-ac", "2", "-ar", "48000",
            "-b:a", "128k", "-f", "hls", "-hls_time", "1", "-hls_list_size", "9",
            "-hls_delete_threshold", "3", "-hls_flags", "delete_segments+independent_segments+temp_file",
            "-hls_segment_filename", "part%08d.ts", "live.m3u8"]


def _probe(path, sid, card):
    if not path.is_file() or not path.stat().st_size or path.stat().st_size % 188:
        raise ValueError("Choose a nonempty, packet-aligned 188-byte TS file")
    with path.open("rb") as f:
        info = Transport(sid).feed(f.read(BLOCK * 32)).report()
    if not info["av_packets"] or not info["bitrate_mbps"]:
        raise ValueError(f"No usable PMT, A/V or PCR for SID {sid} at start of file")
    if not card and info["av_encrypted"]:
        raise ValueError("Scrambled A/V: enable card=True with your local reader or select a clear file")
    return info["bitrate_mbps"] * 1e6 / 8


def panel(url):
    """Embed in a trusted Windows localhost notebook. The kernel does not ferry video."""
    from IPython.display import IFrame
    if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}/[0-9a-f]{32}/", url):
        raise ValueError("Expected a local ReceiverLab session URL")
    return IFrame(url, width="100%", height=620, extras=[
        'title="ReceiverLab TV"', 'allow="autoplay; fullscreen; picture-in-picture"'])


class MediaBridge:
    """Use replay() for an existing TS or live() for one explicit receiver channel."""

    def __init__(self, sid=151, *, card=False, tvtest_port=None, lang="en"):
        self._before = Transport(sid)
        self._after = Transport(sid) if card else self._before
        if lang not in ("zh", "en") or type(card) is not bool:
            raise ValueError("Use lang='zh' or 'en' and a boolean card flag")
        self._sid, self._card, self._port = sid, card, tvtest_port
        self._state = dict(state="new", sid=sid, lang=lang, card=card, receiver=None,
                           before=None, after=None, ca=None, tvtest=None, decode_errors=0, corrupt_frames=0,
                           error=None, hls_error=None)
        self._halt = threading.Event()
        self._done = threading.Event()
        self._encoded = threading.Event()
        self._lock = threading.Lock()
        self._chunks = queue.Queue(maxsize=32)
        self._logs = deque(maxlen=12)
        self._proc = self._server = self._temp = self._source = self._writer = None
        self._root = None
        self.url = None

    def _update(self, **fields):
        with self._lock:
            self._state.update(fields)

    def status(self):
        with self._lock:
            result = self._state.copy()
            result["encoder_log"] = list(self._logs)
        result.update(ready=False, segments=0)
        if self._root:
            try:
                playlist = (self._root/"live.m3u8").read_text(encoding="utf8")
                names = re.findall(r"^part(\d+)\.ts", playlist, re.M)
                if names:
                    result.update(ready=True, segments=int(names[-1])+1)
            except FileNotFoundError:
                pass
        return result

    def show(self):
        if not self.url:
            raise RuntimeError("Start a session first")
        return panel(self.url)

    def replay(self, path):
        path = Path(path).expanduser().resolve(strict=True)
        return self._start("replay", (path, _probe(path, self._sid, self._card)))

    def live(self, *, if_hz, tsid, port=21520, confirm_rf=False, backend="b2"):
        if backend not in ("mock", "b2") or (backend == "b2" and confirm_rf is not True):
            raise ValueError("Live B2 requires explicit confirm_rf=True")
        if type(if_hz) is not int or if_hz <= 0 or type(tsid) is not int or not 0 < tsid <= 65535:
            raise ValueError("Specify IF in Hz and TS_ID")
        return self._start(backend, (port, if_hz, tsid))

    def _start(self, mode, args):
        if self._state["state"] != "new":
            raise RuntimeError("One source per bridge; close it and create a new instance")
        exe = shutil.which("ffmpeg")
        if not exe:
            raise FileNotFoundError("FFmpeg with libx264 and AAC is required on Windows PATH")
        self._update(source=mode, state="starting")
        try:
            self._temp = tempfile.TemporaryDirectory(prefix="ReceiverLab-")
            self._root = Path(self._temp.name)
            self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            self._server.bridge = self
            self._host = "127.0.0.1:" + str(self._server.server_port)
            self._prefix = "/" + secrets.token_hex(16) + "/"
            self.url = "http://" + self._host + self._prefix
            threading.Thread(target=self._server.serve_forever, args=(.1,), daemon=True).start()
            self._proc = subprocess.Popen(_encoder(exe, self._sid), cwd=self._root,
                    stdin=subprocess.PIPE, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self._logger = threading.Thread(target=self._read_log, daemon=True)
            self._logger.start()
            self._writer = threading.Thread(target=self._encode, daemon=True)
            self._writer.start()
            self._source = threading.Thread(target=self._run, args=(mode, args), daemon=True)
            self._source.start()
            atexit.register(self.close)
            return self
        except BaseException:
            self.close()
            raise

    def _read_log(self):
        with self._proc.stderr as stream:
            for line in stream:
                with self._lock:
                    if b"Error submitting packet to decoder" in line or b"Error while decoding" in line:
                        self._state["decode_errors"] += 1
                    if b"corrupt decoded frame" in line:
                        self._state["corrupt_frames"] += 1
                    self._logs.append(line.decode("utf-8", "replace").strip()[:240])

    def _encode(self):
        proc = self._proc
        try:
            with proc.stdin as pipe:
                while not self._halt.is_set():
                    try:
                        chunk = self._chunks.get(timeout=.15)
                    except queue.Empty:
                        if self._done.is_set() and self._chunks.empty():
                            break
                        continue
                    pipe.write(chunk)
            code = proc.wait(timeout=12)
            self._logger.join(timeout=1)
            if code or not self.status()["ready"]:
                raise RuntimeError("FFmpeg did not produce a playable HLS stream; inspect encoder_log")
        except Exception as exc:
            if not self._halt.is_set():
                self._update(hls_error=str(exc), state="error" if self._port is None else "relay-only")
                if self._port is None:
                    self._halt.set()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        finally:
            self._encoded.set()
            self._finished()

    def _finished(self):
        if self._done.is_set() and self._encoded.is_set() and not self._halt.is_set():
            self._update(state="error" if self._state["error"] or self._state["hls_error"] else "ended")

    def _publish(self, data, output, before):
        if not data:
            return
        if self._card:
            self._after.feed(data)
        report = self._after.report() if self._card else before
        if report["av_encrypted"]:
            raise RuntimeError("Scrambled packets remain in the selected A/V; check card, SID and entitlement")
        if output:
            output.feed(data)
        if not self._state["hls_error"]:
            try:
                self._chunks.put_nowait(data)
            except queue.Full:
                self._update(hls_error="HLS encoder stalled; preview stopped at queue limit")
                if not output:
                    raise RuntimeError(self._state["hls_error"])
        self._update(before=before, after=report,
                     tvtest=output.stats() if output else None)

    def _run(self, mode, args):
        tv = output = ca = None
        try:
            with ExitStack() as stack:
                if self._card:
                    from .local_ca import LocalCA
                    ca = stack.enter_context(LocalCA(sid=self._sid))
                if self._port is not None:
                    from .tvtest_out import TVTestOut
                    output = TVTestOut(self._port)
                    stack.callback(output.close)
                if mode == "replay":
                    path, rate = args
                    f = stack.enter_context(path.open("rb"))
                else:
                    port, hz, tsid = args
                    tv = stack.enter_context(Tuner(port))
                    s = tv.status()
                    if s["backend"] != mode or s["state"] != "idle":
                        raise RuntimeError("Receiver busy or wrong backend; not taking ownership")
                    tv.tune(hz, tsid, self._sid)
                self._update(state="receiving")
                start = time.monotonic()
                poll_at = 0
                while not self._halt.is_set():
                    if tv:
                        if time.monotonic() >= poll_at:
                            s = tv.status()
                            self._update(receiver=s)
                            if s["session"] != tv.session or not s["locked"]:
                                raise RuntimeError(s.get("reason") or "Receiver lost session or lock")
                            poll_at = time.monotonic()+.5
                        data = tv.read_packets(BLOCK//188)
                    else:
                        data = f.read(BLOCK)
                        if not data:
                            break
                        if self._halt.wait(max(0, start + f.tell()/rate - time.monotonic())):
                            break
                    before = self._before.feed(data).report()
                    if tv and before["tsid"] not in (None, tsid):
                        raise RuntimeError("Received a different TS_ID from the selected service")
                    self._publish(ca.feed(data) if ca else data, output, before)
                    if ca:
                        self._update(ca=ca.status())
                if ca and not self._halt.is_set():
                    self._publish(ca.finish(), output, self._before.report())
                    self._update(ca=ca.status())
                if tv:
                    tv.stop()
                    end = tv.status()
                    self._update(drained=end["drained"])
                    if not end["drained"]:
                        raise RuntimeError("Receiver did not confirm DDR drain")
        except Exception as exc:
            self._update(state="error", error=str(exc) or type(exc).__name__)
        finally:
            self._update(before=self._before.report(), after=self._after.report(),
                         ca=ca.status() if ca else None,
                         tvtest=output.stats() if output else None)
            if self._state["state"] != "error":
                self._update(state="finishing")
            self._done.set()
            self._finished()

    def close(self):
        """Stop this owner only. Keep a stopped source's last sample available in Python."""
        if self._state["state"] == "closed":
            return
        self._halt.set()
        if self._source and self._source.is_alive():
            self._source.join(timeout=45)
            if self._source.is_alive():
                raise RuntimeError("Receiver has not released the session yet; check STATUS before retuning")
        if self._proc and self._proc.poll() is None:
            self._proc.kill()
            self._proc.wait()
        if self._writer and self._writer.is_alive():
            self._writer.join(timeout=3)
        if self._server:
            self._server.shutdown()
            self._server.server_close()
        if self._temp:
            self._temp.cleanup()
        self.url = None
        self._update(state="closed")
        atexit.unregister(self.close)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--sid", type=int, default=151)
    parser.add_argument("--card", action="store_true")
    parser.add_argument("--tvtest-port", type=int)
    parser.add_argument("--lang", choices=["zh", "en"], default="en")
    args = parser.parse_args()
    bridge = MediaBridge(args.sid, lang=args.lang, card=args.card, tvtest_port=args.tvtest_port)
    try:
        bridge.replay(args.file)
        print(bridge.url, flush=True)
        while True:
            time.sleep(.5)
            state = bridge.status()
            if state["error"] or state["hls_error"]:
                raise RuntimeError(state["error"] or state["hls_error"])
    except KeyboardInterrupt:
        pass
    finally:
        bridge.close()


if __name__ == "__main__":
    main()
