import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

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


class PanelEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.device = FakeDevice()
        cls.dev_server, dev_url = serve(cls.device)
        Handler.panel = Panel(dev_url)
        cls.web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.web.daemon_threads = True
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()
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
