"""Keeps whisper.cpp's whisper-server running with the speech model loaded, so each
transcription takes ~0.4 s instead of ~1.2 s (whisper-cli loads the model and starts the GPU
every time). If the server isn't built, won't start, or fails, transcribe() returns None and
the caller uses whisper-cli as before.

    stt = WhisperServer(whisper_bin, model, threads=6)
    stt.start()                                   # in the background; ready a second or two later
    text, sure = stt.transcribe("input.wav", prompt="Names: Sam.")   # or None
"""
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid


def _die_with_parent():
    """Linux: the server gets SIGTERM when Claudette's process ends (even if she's killed)."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").prctl(1, signal.SIGTERM)      # PR_SET_PDEATHSIG
    except Exception:
        pass


class WhisperServer:
    def __init__(self, whisper_bin, model, threads=4, port=8178, use_gpu=True):
        exe = os.path.basename(whisper_bin).replace("whisper-cli", "whisper-server")
        self.bin = os.path.join(os.path.dirname(whisper_bin), exe)
        self.model, self.threads, self.port, self.use_gpu = model, int(threads), int(port), use_gpu
        self.proc = None
        self.ready = False
        self.retry_after = 0.0
        self.lock = threading.Lock()
        self.url = f"http://127.0.0.1:{self.port}"

    @property
    def available(self):
        return os.path.exists(self.bin) and os.path.exists(self.model)

    def _answering(self, timeout=0.5):
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=timeout):
                return True
        except OSError:
            return False

    def start(self):
        """Starts the server in the background (returns at once)."""
        if not self.available:
            print(f"[STT] whisper-server not found ({self.bin}); using whisper-cli", flush=True)
            return
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        """Starts the server, then stays alive until it stops. (Linux sends the 'parent died' signal
        when the THREAD that started the server ends, so this thread must outlive it.)"""
        self._start()
        proc = self.proc
        if proc is not None and self.ready:
            proc.wait()
            if self.proc is proc and self.ready:
                print(f"[STT] whisper-server stopped (exit {proc.returncode})", flush=True)
                self.ready = False

    def _start(self):
        with self.lock:
            if self.proc is not None and self.proc.poll() is None and self.ready:
                return
            self.ready = False
            if self._answering():
                # one left over from before a restart (it should have stopped with her): use it
                print(f"[STT] whisper-server already running on port {self.port}", flush=True)
                self.ready = True
                return
            cmd = [self.bin, "-m", self.model, "-l", "en", "-t", str(self.threads),
                   "--host", "127.0.0.1", "--port", str(self.port)]
            if not self.use_gpu:
                cmd.append("-ng")
            t0 = time.time()
            try:
                self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                             preexec_fn=_die_with_parent if sys.platform.startswith("linux") else None)
            except Exception as e:
                print(f"[STT] whisper-server failed to start: {e}", flush=True)
                self.retry_after = time.time() + 600
                return
            while time.time() - t0 < 30:
                if self.proc.poll() is not None:
                    print(f"[STT] whisper-server stopped while starting (exit {self.proc.returncode}); "
                          f"using whisper-cli for 10 minutes", flush=True)
                    self.retry_after = time.time() + 600
                    return
                if self._answering(0.3):
                    self.ready = True
                    print(f"[STT] whisper-server ready ({time.time() - t0:.1f}s)", flush=True)
                    return
                time.sleep(0.2)
            print("[STT] whisper-server took too long to start; using whisper-cli", flush=True)
            self.stop()
            self.retry_after = time.time() + 600

    def stop(self):
        self.ready = False
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None

    def _usable(self):
        if self.ready and (self.proc is None or self.proc.poll() is None):
            return True
        if self.available and time.time() >= self.retry_after and not self.lock.locked():
            print("[STT] restarting whisper-server", flush=True)
            self.ready = False
            self.retry_after = time.time() + 30          # don't restart it more than every 30 s
            self.start()                      # ready for next time; this one uses whisper-cli
        return False

    def transcribe(self, filename, prompt=None, timeout=20):
        """-> (text, confidence 0-1 or None), or None if the server can't do it right now."""
        if not self._usable():
            return None
        fields = {"response_format": "verbose_json", "temperature": "0.0"}
        if prompt:
            fields["prompt"] = prompt
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        with open(filename, "rb") as f:
            audio = f.read()
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
                     f'Content-Type: audio/wav\r\n\r\n'.encode() + audio + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(self.url + "/inference", data=b"".join(parts),
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8", errors="ignore"))
        except Exception as e:
            print(f"[STT] whisper-server request failed ({e}); using whisper-cli", flush=True)
            if self.proc is not None and self.proc.poll() is not None:
                self.ready = False
            return None
        if "error" in data:
            print(f"[STT] whisper-server error: {data['error']}", flush=True)
            return None
        text = " ".join((data.get("text") or "").split())
        ps = [w.get("probability") for seg in data.get("segments", []) for w in seg.get("words", [])
              if isinstance(w.get("probability"), (int, float)) and any(c.isalnum() for c in w.get("word", ""))]
        return text, (sum(ps) / len(ps) if ps else None)
