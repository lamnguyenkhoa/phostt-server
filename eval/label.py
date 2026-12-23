"""Local page for correcting the formatting test clips. Run: uv run eval/label.py

Clips and drafts are in eval/data/ (not in git). Corrections are saved to
eval/corrections.json after every clip, so you can stop and continue at any time.
"""
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
SAVED = Path(os.environ.get("CORRECTIONS_FILE") or HERE / "corrections.json")
PORT = int(os.environ.get("LABEL_PORT", "8200"))
clips = json.loads((DATA / "clips.json").read_text(encoding="utf-8"))
ids = {c["id"] for c in clips}
lock = Lock()


def corrections() -> dict:
    return json.loads(SAVED.read_text(encoding="utf-8")) if SAVED.is_file() else {}


def save(entry: dict) -> None:
    clip_id, status, text = entry["id"], entry["status"], entry["text"].strip()
    if clip_id not in ids or status not in ("done", "skip") or status == "done" and not text:
        raise ValueError("bad correction")
    with lock:
        everything = corrections()
        everything[clip_id] = {"status": status, "text": text}
        part = SAVED.with_name(SAVED.name + ".part")
        part.write_text(json.dumps(everything, ensure_ascii=False, indent=1, sort_keys=True),
                        encoding="utf-8")
        part.replace(SAVED)


class Handler(BaseHTTPRequestHandler):
    def reply(self, body: bytes, kind: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        audio = re.fullmatch(r"/audio/(\w+)", self.path)
        if self.path == "/":
            self.reply((HERE / "label.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/clips":
            body = {"clips": [{k: c[k] for k in ("id", "kind", "text", "draft")} for c in clips],
                    "saved": corrections()}
            self.reply(json.dumps(body).encode(), "application/json")
        elif audio and audio[1] in ids:
            self.reply((DATA / "audio" / f"{audio[1]}.wav").read_bytes(), "audio/wav")
        else:
            self.reply(b"not found", "text/plain", 404)

    def do_POST(self):
        # Requiring JSON keeps other websites open in the browser from posting here.
        if self.path != "/save" or self.headers.get("Content-Type") != "application/json":
            return self.reply(b"bad request", "text/plain", 400)
        try:
            save(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.reply(b"bad request", "text/plain", 400)
        self.reply(b"{}", "application/json")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Open http://localhost:{PORT}  (Ctrl+C to stop; corrections go to {SAVED})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
