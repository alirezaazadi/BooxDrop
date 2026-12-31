import io
import json
import os
import shutil
import sys
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
from fake_device import FakeDevice, serve  # noqa: E402

from boox_drop.device import BooxDropClient  # noqa: E402
from boox_drop.web import Handler, Panel  # noqa: E402

ENTRIES = [
    {"path": "Lib", "dir": True},
    {"path": "Lib/Sub", "dir": True},
    {"path": "Lib/a.pdf", "size": 3},
    {"path": "Lib/Sub/a.pdf", "size": 4},
    {"path": "Lib/Sub/bad: name.txt", "size": 2},
    {"path": "Lib/Sub/image.png", "size": 9},
    {"path": "Lib/Book.epub/mimetype", "size": 20},
    {"path": "Lib/Book.epub/OEBPS/ch1.xhtml", "size": 12},
    {"path": "Lib/Book.epub/iTunesMetadata.plist", "size": 5},
]
CONTENT = {"Lib/a.pdf": b"pdf", "Lib/Sub/a.pdf": b"pdf2", "Lib/Sub/bad: name.txt": b"hi",
           "Lib/Book.epub/mimetype": b"application/epub+zip", "Lib/Book.epub/OEBPS/ch1.xhtml": b"<html></html>"}


class PanelCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.device = FakeDevice()
        cls.dev_server, dev_url = serve(cls.device)
        Handler.panel = Panel(dev_url)
        cls.web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.web.daemon_threads = True
        threading.Thread(target=cls.web.serve_forever, args=(0.02,), daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.web.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        for srv in (cls.web, cls.dev_server):
            srv.shutdown()
            srv.server_close()
        Handler.panel.cleanup_all()

    def call(self, method, path, body=None, raw=False):
        data = body if raw or body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={} if raw else {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())

    def assert_status(self, status, method, path, body=None):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.call(method, path, body)
        cm.exception.close()
        self.assertEqual(cm.exception.code, status)


class PanelEndToEnd(PanelCase):
    def run_upload(self):
        plan = self.call("POST", "/api/plan", {"entries": ENTRIES})
        sid = plan["session"]
        self.call("POST", f"/api/start/{sid}")
        for it in plan["items"]:
            if it["status"] != "pending":
                continue
            for m in it.get("members") or [it["path"]]:
                self.call("POST", f"/api/stage/{sid}?path={urllib.request.quote(m)}", CONTENT[m], raw=True)
            self.call("POST", f"/api/upload/{sid}", {"id": it["id"]})
        return plan, self.call("POST", f"/api/finish/{sid}")

    def test_01_status(self):
        st = self.call("GET", "/api/status")
        self.assertTrue(st["connected"])
        self.assertEqual(st["device"]["model"], "Go7")

    def test_02_first_upload_creates_folders_and_documents(self):
        plan, report = self.run_upload()
        self.assertEqual(plan["folders"], ["Lib", "Lib/Sub"])
        self.assertEqual(plan["folders_existing"], [])
        self.assertEqual([d["path"] for d in plan["dropped"]], ["Lib/Sub/image.png"])

        self.assertEqual(report["uploaded"], 4)
        self.assertEqual(report["failed"], [])
        self.assertEqual((report["folders_created"], report["folders_merged"]), (2, 0))
        self.assertEqual(sorted((r["from"], r["to"]) for r in report["renamed"]),
                         [("a.pdf", "a (Sub).pdf"), ("bad: name.txt", "bad - name.txt")])
        self.assertFalse(report["stopped_early"])

        names = {n: b for n, b in self.device.books.items()}
        self.assertEqual(sorted(names), ["Book.epub", "a (Sub).pdf", "a.pdf", "bad - name.txt"])
        by_id = self.device.folders
        self.assertEqual(by_id[names["a.pdf"]["folder"]]["name"], "Lib")
        self.assertEqual(by_id[names["a (Sub).pdf"]["folder"]]["name"], "Sub")
        self.assertGreater(names["Book.epub"]["size"], 20)  # a real zip, not the raw member

    def test_03_second_upload_merges_and_skips(self):
        plan, report = self.run_upload()
        self.assertEqual(plan["folders_existing"], ["Lib", "Lib/Sub"])
        self.assertTrue(all(i["status"] == "exists" for i in plan["items"]))
        self.assertEqual((report["uploaded"], report["skipped"]), (0, 4))
        self.assertEqual((report["folders_created"], report["folders_merged"]), (0, 2))
        self.assertEqual(len(self.device.folders), 2)

    def test_04_folders_deleted_on_device_are_recreated_not_merged(self):
        self.device.folders.clear()
        self.device.books.clear()
        plan, report = self.run_upload()
        self.assertEqual(plan["folders_existing"], [])
        self.assertEqual((report["folders_created"], report["folders_merged"]), (2, 0))
        self.assertEqual(report["uploaded"], 4)
        self.assertEqual({f["name"] for f in self.device.folders.values()}, {"Lib", "Sub"})

    def test_05_stage_rejects_paths_outside_the_plan(self):
        sid = self.call("POST", "/api/plan", {"entries": ENTRIES, "force": True})["session"]
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.call("POST", f"/api/stage/{sid}?path=../etc/passwd", b"x", raw=True)
        cm.exception.close()
        self.assertEqual(cm.exception.code, 400)
        self.call("POST", f"/api/finish/{sid}")

    def test_06_unknown_session_is_404(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.call("POST", "/api/start/nope")
        cm.exception.close()
        self.assertEqual(cm.exception.code, 404)

    def test_07_library_browse_and_delete(self):
        self.device.folders.clear()
        self.device.books.clear()
        self.run_upload()
        lib = self.call("GET", "/api/library")
        self.assertEqual([f["path"] for f in lib["folders"]], ["Lib", "Lib/Sub"])
        self.assertEqual([f["doc_count"] for f in lib["folders"]], [2, 2])
        self.assertEqual((lib["root_count"], lib["documents"]), (0, 4))
        sub = lib["folders"][1]
        self.assertEqual(sub["parent_id"], lib["folders"][0]["id"])

        docs = self.call("GET", f"/api/library/documents?id={sub['id']}")
        self.assertEqual(sorted(d["name"] for d in docs), ["a (Sub).pdf", "bad - name.txt"])
        self.assertEqual(self.call("GET", "/api/library/documents?id="), [])

        res = self.call("POST", "/api/library/delete", {"document": "Lib/Sub/bad - name.txt"})
        self.assertEqual((res["kind"], res["documents"], res["complete"]), ("document", 1, True))
        self.assertNotIn("bad - name.txt", self.device.books)

        res = self.call("POST", "/api/library/delete", {"folder": "Lib"})
        self.assertEqual((res["kind"], res["folders"], res["documents"], res["complete"]), ("folder", 2, 3, True))
        self.assertEqual((self.device.folders, self.device.books), ({}, {}))

        for body in ({"folder": "Nope"}, {"document": "Lib/x.pdf"}):
            with self.assertRaises(urllib.error.HTTPError) as cm:
                self.call("POST", "/api/library/delete", body)
            cm.exception.close()
            self.assertEqual(cm.exception.code, 404)


class PanelDownload(PanelCase):
    def setUp(self):
        self.device.folders.clear()
        self.device.books.clear()
        books = self.device.add_folder("Books")
        self.rust = self.device.add_folder("Rust", books)
        self.device.add_folder("Empty", books)
        for name, folder, data in (("loose.txt", None, b"root"), ("intro.pdf", books, b"intro"),
                                   ("کتاب.epub", self.rust, b"rust" * 50000)):
            self.device.books[name] = {"name": name, "folder": folder, "size": len(data), "data": data}

    def run_download(self, **body):
        plan = self.call("POST", "/api/download", body)
        for it in plan["items"]:
            self.call("POST", f"/api/fetch/{plan['session']}", {"id": it["id"]})
        return plan, self.call("POST", f"/api/finish/{plan['session']}")

    def archive(self, sid):
        with urllib.request.urlopen(f"{self.base}/api/archive/{sid}", timeout=10) as r:
            data = r.read()
            self.assertEqual(int(r.headers["Content-Length"]), len(data))
            return r.headers["Content-Disposition"], zipfile.ZipFile(io.BytesIO(data))

    def test_whole_library_as_a_zip(self):
        plan, report = self.run_download()
        self.assertEqual([(i["folder"], i["name"], i["size"]) for i in plan["items"]],
                         [("", "loose.txt", 4), ("Books", "intro.pdf", 5), ("Books/Rust", "کتاب.epub", 200000)])
        self.assertEqual((report["downloaded"], report["bytes"], report["failed"]), (3, 200009, []))
        self.assertFalse(report["stopped_early"])
        disposition, zf = self.archive(plan["session"])
        self.assertIn("boox-library.zip", disposition)
        self.assertIsNone(zf.testzip())
        self.assertEqual(sorted(zf.namelist()), sorted(["Books/", "Books/Empty/", "Books/Rust/", "Books/intro.pdf",
                                                        "Books/Rust/کتاب.epub", "loose.txt"]))
        self.assertEqual(zf.read("Books/Rust/کتاب.epub"), b"rust" * 50000)

    def test_one_folder_keeps_its_full_path(self):
        plan, _ = self.run_download(folder="Books/Rust")
        disposition, zf = self.archive(plan["session"])
        self.assertIn("Rust.zip", disposition)
        self.assertEqual(sorted(zf.namelist()), ["Books/Rust/", "Books/Rust/کتاب.epub"])

    def test_unknown_folder_is_404(self):
        self.assert_status(404, "POST", "/api/download", {"folder": "Nope"})

    def test_failed_document_is_reported_and_left_out(self):
        plan = self.call("POST", "/api/download", {"folder": "Books"})
        del self.device.books["intro.pdf"]
        results = [self.call("POST", f"/api/fetch/{plan['session']}", {"id": i["id"]}) for i in plan["items"]]
        self.assertEqual([r["status"] for r in results], ["failed", "ok"])
        report = self.call("POST", f"/api/finish/{plan['session']}")
        self.assertEqual([f["name"] for f in report["failed"]], ["intro.pdf"])
        _, zf = self.archive(plan["session"])
        self.assertNotIn("Books/intro.pdf", zf.namelist())

    def test_stopped_download_keeps_what_arrived(self):
        plan = self.call("POST", "/api/download", {})
        self.call("POST", f"/api/fetch/{plan['session']}", {"id": plan["items"][0]["id"]})
        report = self.call("POST", f"/api/finish/{plan['session']}")
        self.assertEqual((report["downloaded"], report["not_attempted"], report["stopped_early"]), (1, 2, True))
        self.assertEqual(self.archive(plan["session"])[1].read("loose.txt"), b"root")

    def test_discard_deletes_the_archive(self):
        plan, _ = self.run_download()
        staging = Handler.panel.sessions[plan["session"]].staging
        self.assertTrue(os.path.isdir(staging))
        self.call("POST", f"/api/discard/{plan['session']}")
        self.assertFalse(os.path.exists(staging))
        self.assert_status(404, "GET", f"/api/archive/{plan['session']}")

    def test_new_download_drops_an_abandoned_one(self):
        abandoned = self.call("POST", "/api/download", {})
        self.call("POST", f"/api/fetch/{abandoned['session']}", {"id": abandoned["items"][0]["id"]})
        staging = Handler.panel.sessions[abandoned["session"]].staging
        self.run_download()
        self.assertFalse(os.path.exists(staging))

    def test_new_download_leaves_a_running_one_alone(self):
        running = self.call("POST", "/api/download", {})
        session = Handler.panel.sessions[running["session"]]
        session.current = {"id": "0"}
        self.run_download()
        self.assertTrue(os.path.exists(session.staging))
        self.call("POST", f"/api/discard/{running['session']}")

    def test_archive_is_not_served_before_the_download_finishes(self):
        plan = self.call("POST", "/api/download", {})
        self.assert_status(400, "GET", f"/api/archive/{plan['session']}")
        self.call("POST", f"/api/discard/{plan['session']}")

    def test_too_little_disk_space_is_refused_up_front(self):
        usage = shutil.disk_usage("/")._replace(free=1000)
        with mock.patch("shutil.disk_usage", return_value=usage):
            self.assert_status(400, "POST", "/api/download", {})


class ClientAgainstFakeDevice(unittest.TestCase):
    def test_endpoints(self):
        device = FakeDevice()
        server, url = serve(device)
        try:
            c = BooxDropClient(url)
            self.assertTrue(c.ping())
            self.assertEqual(c.device_info()["model"], "Go7")
            top = c.create_library("Top")
            sub = c.create_library("Sub", top["idString"])
            tree = c.library_tree()
            self.assertEqual(tree["children"][0]["library"]["idString"], top["idString"])
            self.assertEqual(tree["children"][0]["children"][0]["library"]["name"], "Sub")
            page = c.library_page(top["idString"])
            self.assertEqual((page["bookCount"], page["libraryCount"]), (0, 1))
            self.assertTrue(c.delete_library(sub))
            self.assertFalse(c.delete_library(sub))  # already gone
            self.assertEqual(len(device.folders), 1)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
