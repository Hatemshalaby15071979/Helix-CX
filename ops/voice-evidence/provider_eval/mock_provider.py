"""Local OpenAI-compatible mock provider for evaluation and failure injection.

Stdlib only (no FastAPI/uvicorn). Implements the two endpoints the app's real
adapters call:

  GET  /models
  POST /audio/speech
  POST /audio/transcriptions

Per-request behaviour is selected with the ``X-Mock-Mode`` header or ``?mode=``:

  ok          valid WAV (speech) / echo transcript (STT)
  empty       200 with a zero-byte body (speech) / empty text (STT)
  truncated   200 advertising the full length but sending half the bytes
  badwav      200 with non-RIFF bytes while response_format=wav
  error500    500 response
  slow        sleep 3s then ok

The STT echo reads ``X-Mock-Transcript`` so the harness can simulate a perfect
transcriber for the round-trip pipeline self-test. This is a test double, not a
speech engine; it proves plumbing, not recognition quality.

A fixed dummy bearer ``test-key`` is accepted; it is not a secret.
"""

from __future__ import annotations

import json
import math
import struct
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

DUMMY_KEY = "test-key"


def _wav_sine(seconds: float = 0.6, rate: int = 16000, freq: float = 220.0) -> bytes:
    n = int(seconds * rate)
    frames = bytearray()
    for i in range(n):
        value = int(12000 * math.sin(2 * math.pi * freq * i / rate))
        frames += struct.pack("<h", value)
    data = bytes(frames)
    header = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
    header += struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    header += b"data" + struct.pack("<I", len(data))
    return header + data


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_a):  # silence per-request logging
        return

    def _mode(self) -> str:
        header = self.headers.get("X-Mock-Mode", "")
        if header:
            return header
        q = parse_qs(urlparse(self.path).query)
        if q.get("mode"):
            return q["mode"][0]
        return getattr(self.server, "default_mode", "ok")

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if urlparse(self.path).path == "/models":
            self._json(
                200, {"object": "list", "data": [{"id": "mock", "object": "model"}]}
            )
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        mode = self._mode()
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length) if length else b""

        if mode == "slow":
            time.sleep(3.0)
            mode = "ok"
        if mode == "error500":
            self._json(500, {"error": "mock failure"})
            return

        if path == "/audio/speech":
            self._speech(mode, body)
        elif path == "/audio/transcriptions":
            self._transcribe(mode)
        else:
            self._json(404, {"error": "not found"})

    def _speech(self, mode: str, body: bytes) -> None:
        try:
            payload = json.loads(body or b"{}")
        except json.JSONDecodeError:
            payload = {}
        fmt = str(payload.get("response_format", "wav")).lower()
        audio = _wav_sine()

        if mode == "empty":
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if mode == "badwav":
            bad = b"NOTRIFF" + b"\x00" * 32
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(bad)))
            self.end_headers()
            self.wfile.write(bad)
            return
        if mode == "truncated":
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(audio)))
            self.end_headers()
            self.wfile.write(audio[: len(audio) // 2])
            self.close_connection = True
            return

        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg" if fmt == "mp3" else "audio/wav")
        self.send_header("Content-Length", str(len(audio)))
        self.end_headers()
        self.wfile.write(audio)

    def _transcribe(self, mode: str) -> None:
        if mode == "empty":
            self._json(200, {"text": ""})
            return
        text = self.headers.get("X-Mock-Transcript", "") or getattr(
            self.server, "default_transcript", ""
        )
        self._json(200, {"text": unquote(text), "language": "ar"})


def serve(port: int = 18090) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    return server


def main() -> None:
    server = serve()
    print(f"[mock] listening on http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
