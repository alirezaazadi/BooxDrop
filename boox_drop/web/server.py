"""`booxdrop web`: local web panel. Drag-and-drop folders in the browser, streamed to
the device; browse the device library and remove folders or documents.

This module is the HTTP server: static files and the JSON routes the browser calls.
The work happens in panel.Panel and, below it, core.LibraryService."""

import argparse
import json
import os
import shutil
import signal
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from ..device import DeviceUnreachable
from .panel import NoDevice, Panel, Session

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png"}


class Handler(BaseHTTPRequestHandler):
    panel: Panel = None  # assigned before the server starts

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _static(self, name):
        path = os.path.join(STATIC_DIR, name)
        ext = os.path.splitext(name)[1]
        if "/" in name or ext not in STATIC_TYPES or not os.path.isfile(path):
            self._send(404, {"error": "not found"})
            return
        with open(path, "rb") as f:
            self._send(200, f.read(), STATIC_TYPES[ext])

    def _archive(self, s: Session):
        if s.state != "done" or not os.path.isfile(s.archive):
            raise ValueError("this download is not finished")
        with open(s.archive, "rb") as f:
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(os.fstat(f.fileno()).st_size))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(s.archive_name)}")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                shutil.copyfileobj(f, self.wfile, 1 << 20)
            except ConnectionError:
                self.close_connection = True

    def _json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def _session(self, sid) -> Session:
        s = self.panel.sessions.get(sid)
        if not s:
            raise KeyError("unknown or expired session; drop the folder again")
        return s

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/":
                self._static("index.html")
            elif u.path.startswith("/static/"):
                self._static(u.path[len("/static/"):])
            elif u.path == "/api/status":
                self._send(200, self.panel.device_status())
            elif u.path == "/api/library":
                self._send(200, self.panel.library())
            elif u.path == "/api/library/documents":
                self._send(200, self.panel.library_documents(q.get("id", [""])[0]))
            elif u.path.startswith("/api/progress/"):
                s = self._session(u.path.rsplit("/", 1)[1])
                self._send(200, self.panel.progress(s, int(q.get("since", ["0"])[0])))
            elif u.path.startswith("/api/archive/"):
                self._archive(self._session(u.path.rsplit("/", 1)[1]))
            else:
                self._send(404, {"error": "not found"})
        except KeyError as e:
            self._send(404, {"error": str(e)})
        except ValueError as e:
            self._send(400, {"error": str(e)})
        except (DeviceUnreachable, NoDevice) as e:
            self._send(503, {"error": str(e)})
        except Exception as e:
            self._send(500, {"error": str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        parts = u.path.strip("/").split("/")
        try:
            if u.path == "/api/plan":
                body = self._json_body()
                self._send(200, self.panel.build_plan(body.get("entries", []), bool(body.get("force"))))
                return
            if u.path == "/api/download":
                self._send(200, self.panel.build_download(self._json_body().get("folder")))
                return
            if u.path == "/api/library/delete":
                self._send(200, self.panel.library_delete(self._json_body()))
                return
            if len(parts) != 3 or parts[0] != "api":
                self._send(404, {"error": "not found"})
                return
            action, s = parts[1], self._session(parts[2])
            if action == "start":
                self._send(200, self.panel.start(s))
            elif action == "stage":
                length = int(self.headers.get("Content-Length") or 0)
                self.panel.stage(s, q.get("path", [""])[0], self.rfile, length)
                self._send(200, {"ok": True})
            elif action == "upload":
                self._send(200, self.panel.upload(s, str(self._json_body().get("id"))))
            elif action == "fetch":
                self._send(200, self.panel.fetch(s, str(self._json_body().get("id"))))
            elif action == "discard":
                self.panel.discard(s)
                self._send(200, {"ok": True})
            elif action == "finish":
                self._send(200, self.panel.finish(s))
            else:
                self._send(404, {"error": "not found"})
        except KeyError as e:
            self._send(404, {"error": str(e)})
        except ValueError as e:
            self._send(400, {"error": str(e)})
        except (DeviceUnreachable, NoDevice) as e:
            self._send(503, {"error": str(e)})
        except Exception as e:
            self._send(500, {"error": str(e)})


def add_arguments(ap: argparse.ArgumentParser):
    ap.add_argument("--url", default=os.environ.get("BOOX_URL"),
                    help="BOOX Drop base URL, e.g. http://192.168.1.50:8085 (default: $BOOX_URL, "
                         "otherwise the local network is scanned until the device appears)")
    ap.add_argument("--port", type=int, default=8765, help="local port for the panel (default: 8765)")
    ap.add_argument("--host", default="127.0.0.1", help="local bind address (default: 127.0.0.1)")
    ap.add_argument("--wait", type=int, default=120,
                    help="seconds to wait for a sleeping device during uploads (default: 120)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the panel in a browser")


def run(args) -> int:
    Handler.panel = Panel(args.url, args.wait)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    panel_url = f"http://{args.host}:{args.port}/"
    print(f"BooxDrop panel: {panel_url}   (device: {args.url or 'searching the network'})   Ctrl-C to stop")
    if not args.no_browser:
        webbrowser.open(panel_url)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        Handler.panel.cleanup_all()
    return 0
