"""In-memory stand-in for the BOOX Drop server, for tests and demos without hardware.

Mimics the endpoints the client uses, including the device's flat document storage
(one entry per file name) and its HTTP 500 on FAT-invalid file names."""

import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

INVALID = re.compile(r'[:\\/*?"<>|]')


class FakeDevice:
    def __init__(self):
        self.folders = {}  # id -> {"idString", "name", "parentUniqueId"}
        self.books = {}    # name -> {"name", "folder", "size", "data" (optional)}
        self.truncated_downloads = 0
        self.downloads = []
        self.half_deletes = set()
        self.lock = threading.Lock()

    def add_folder(self, name, parent=None):
        fid = uuid.uuid4().hex[:16]
        self.folders[fid] = {"idString": fid, "name": name, "parentUniqueId": parent}
        return fid

    def tree(self, parent=None):
        children = []
        for f in self.folders.values():
            if f["parentUniqueId"] == parent:
                children.append({"library": dict(f), "children": self.tree(f["idString"])["children"],
                                 "bookCount": sum(1 for b in self.books.values() if b["folder"] == f["idString"])})
        return {"children": children, "bookCount": sum(1 for b in self.books.values() if b["folder"] == parent)}

    def listing(self, args):
        parent = args.get("libraryUniqueId")
        books = sorted((b for b in self.books.values() if b["folder"] == parent), key=lambda b: b["name"])
        libs = [{"library": dict(f)} for f in self.folders.values() if f["parentUniqueId"] == parent]
        lo, hi = args.get("offset", 0), args.get("offset", 0) + args.get("limit", 20)
        visible = [{"name": b["name"],
                    "metadata": {"name": b["name"], "_id": self.location(b["name"]), "size": b["size"]}}
                   for b in books[lo:hi]]
        return {"bookCount": len(books), "libraryCount": len(libs),
                "visibleBookList": visible, "visibleLibraryList": libs[lo:hi]}

    def content(self, location):
        book = self.books.get(location.rsplit("/", 1)[-1])
        return None if book is None else book.get("data", b"x" * book["size"])

    @staticmethod
    def location(name):
        return f"/storage/emulated/0/Books/{name}"


def parse_multipart(body, content_type):
    boundary = content_type.split("boundary=", 1)[1].encode()
    fields, file_name, file_data = {}, None, None
    for part in body.split(b"--" + boundary)[1:]:
        if part.startswith(b"--"):
            break
        head, _, data = part.partition(b"\r\n\r\n")
        data = data[:-2]  # trailing CRLF before the next boundary
        name = re.search(rb'name="([^"]*)"', head).group(1).decode()
        fn = re.search(rb'filename="((?:[^"\\]|\\.)*)"', head)
        if fn:
            file_name, file_data = fn.group(1).decode().replace('\\"', '"'), data
        else:
            fields[name] = data.decode()
    return fields, file_name, file_data


class FakeHandler(BaseHTTPRequestHandler):
    device = None

    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, location):
        d = self.device
        data = d.content(location)
        if data is None:
            self._send(404, b"")
            return
        d.downloads.append(location)
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if d.truncated_downloads:
            d.truncated_downloads -= 1
            data = data[:len(data) // 2]
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        d = self.device
        with d.lock:
            if u.path == "/api/ping":
                self._send(200, b"ok", "text/plain")
            elif u.path == "/api/device":
                self._send(200, {"model": "Go7", "storageTotal": "64GB", "storageUsed": "14.8GB", "type": "server"})
            elif u.path == "/api/library/tree":
                self._send(200, d.tree())
            elif u.path == "/api/library":
                self._send(200, d.listing(json.loads(parse_qs(u.query)["args"][0])))
            elif u.path == "/api/storage/file":
                self._send_file(parse_qs(u.query)["args"][0])
            else:
                self._send(404, {"error": "not found"})

    def do_POST(self):
        u = urlparse(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        d = self.device
        with d.lock:
            if u.path == "/api/library":
                req = json.loads(body)
                fid = d.add_folder(req["name"], req.get("parent"))
                self._send(200, {"code": 0, "data": dict(d.folders[fid]), "successful": True})
            elif u.path == "/api/library/upload":
                fields, name, data = parse_multipart(body, self.headers["Content-Type"])
                if name is None or INVALID.search(name):
                    self._send(500, {"code": 500, "message": "storage rejected file name"})
                    return
                d.books[name] = {"name": name, "folder": fields.get("parent"), "size": len(data),
                                 "data": data}
                self._send(200, {"code": 0, "data": {"location": d.location(name)}, "successful": True})
            elif u.path == "/api/library/delete":
                fid = json.loads(body).get("idString")
                name = d.folders.get(fid, {}).get("name")
                if name in d.half_deletes:
                    d.half_deletes.remove(name)
                    d.folders[fid].update(name=None, parentUniqueId=None)
                    self._send(500, b"")
                    return
                ok = d.folders.pop(fid, None) is not None
                self._send(200, {"code": 0 if ok else 1, "successful": ok})
            else:
                self._send(404, {"error": "not found"})

    def do_DELETE(self):
        u = urlparse(self.path)
        d = self.device
        with d.lock:
            if u.path == "/api/storage/delete":
                location = parse_qs(u.query).get("args", [""])[0]
                name = location.rsplit("/", 1)[-1]
                ok = d.books.pop(name, None) is not None
                self._send(200, {"code": 0 if ok else 1, "successful": ok})
            else:
                self._send(404, {"error": "not found"})


def serve(device=None):
    """Start a fake device on an ephemeral port; returns (server, base_url)."""
    handler = type("Handler", (FakeHandler,), {"device": device or FakeDevice()})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


if __name__ == "__main__":
    import time
    srv, url = serve()
    print(f"Fake BOOX Drop at {url}  (Ctrl-C to stop)")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.shutdown()
