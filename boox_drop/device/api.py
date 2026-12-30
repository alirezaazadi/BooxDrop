"""The BOOX Drop API, one method per endpoint. This is the only module that knows the
paths, parameters and response shapes the device uses; everything above works with
what these methods return. To support a new endpoint, add a method here."""

import http.client
import json
import urllib.parse
import uuid

from .transport import HttpClient, MultipartStream

DEFAULT_PORT = 8085


class BooxDropClient(HttpClient):
    @staticmethod
    def _ok(res):
        return bool(res.get("successful", res.get("code") == 0))

    def ping(self):
        """GET /api/ping -> "ok" """
        return self.request("/api/ping", timeout=8, attempts=1).decode("utf-8", "ignore").strip() == "ok"

    def device_info(self, attempts=4):
        """GET /api/device -> {model, storageUsed, storageTotal, mac, host, ...}; {} on failure."""
        try:
            return self.get_json("/api/device", timeout=8, attempts=attempts)
        except Exception as e:
            self.log(f"device info failed: {e}")
            return {}

    def library_tree(self):
        """GET /api/library/tree -> the whole folder hierarchy:
        {"bookCount": n, "children": [{"library": {idString, name, ...}, "bookCount": n, "children": [...]}]}"""
        return self.get_json("/api/library/tree")

    def library_page(self, folder_id=None, offset=0, limit=500):
        """GET /api/library?args=… -> one page of a folder's contents (None = root):
        {visibleBookList: [{name, metadata: {_id, size, ...}}], visibleLibraryList, bookCount, libraryCount}"""
        args = {"limit": limit, "offset": offset, "sortBy": "CreationTime", "order": "Desc",
                "libraryUniqueId": folder_id}
        return self.get_json("/api/library?" + urllib.parse.urlencode({"args": json.dumps(args)}))

    def create_library(self, name, parent_id=None):
        """POST /api/library {parent, name} -> the new library object (idString, name, ...)."""
        res = self.post_json("/api/library", {"parent": parent_id, "name": name})
        if not self._ok(res):
            raise RuntimeError(f"create folder '{name}' failed: {res}")
        return res["data"]

    def delete_library(self, library):
        """POST /api/library/delete <library object as the tree returned it> -> bool.
        Asynchronous on the device; the folder may stay listed for a few seconds, and a
        delete that lands right after the folder's children were deleted is ignored."""
        return self._ok(self.post_json("/api/library/delete", library))

    def delete_storage(self, location):
        """DELETE /api/storage/delete?args=<flat storage path> -> bool."""
        raw = self.request("/api/storage/delete?" + urllib.parse.urlencode({"args": location}), method="DELETE")
        return self._ok(json.loads(raw))

    def download(self, location, out, progress=None):
        def receive(resp):
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            out.seek(0)
            out.truncate()
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                try:
                    out.write(chunk)
                except OSError as e:
                    raise RuntimeError(f"cannot write {out.name}: {e}") from None
                done += len(chunk)
                if progress:
                    progress(done, total)
            if done < total:
                raise http.client.IncompleteRead(b"", total - done)

        return self.request("/api/storage/file?" + urllib.parse.urlencode({"args": location, "sender": "web"}),
                            timeout=120, attempts=3, receive=receive)

    def upload(self, file_path, filename, folder_id=None, progress=None):
        """POST /api/library/upload multipart(parent, sender=web, file) -> response JSON.
        The file is streamed; progress(sent, total) is called as it goes."""
        fields = {}
        if folder_id:
            fields["parent"] = folder_id
        fields["sender"] = "web"
        boundary = uuid.uuid4().hex  # shared by the header and every retry body

        def make_body():
            return MultipartStream(fields, file_path, filename, boundary, callback=progress)

        probe = make_body()
        headers = {"Content-Type": probe.content_type, "Content-Length": str(probe.total_size)}
        probe.close()

        raw = self.request("/api/library/upload", data=make_body, headers=headers,
                           method="POST", timeout=120, attempts=3)
        res = json.loads(raw)
        if not self._ok(res):
            raise RuntimeError(f"upload rejected: {json.dumps(res)[:300]}")
        return res
