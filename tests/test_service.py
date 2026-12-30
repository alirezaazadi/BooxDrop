import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
from fake_device import FakeDevice, serve  # noqa: E402

from boox_drop.core import LibraryService, plan_entries  # noqa: E402
from boox_drop.device import BooxDropClient  # noqa: E402

ENTRIES = [
    {"path": "Lib/a.pdf", "size": 3},
    {"path": "Lib/Sub/b.pdf", "size": 4},
    {"path": "Lib/Book.epub/mimetype", "size": 20},
    {"path": "Lib/Book.epub/OEBPS/ch1.xhtml", "size": 12},
]


class ServiceAgainstFakeDevice(unittest.TestCase):
    def setUp(self):
        self.device = FakeDevice()
        self.server, url = serve(self.device)
        self.service = LibraryService(BooxDropClient(url))
        self.tmp = tempfile.TemporaryDirectory()
        for rel, data in {"Lib/a.pdf": b"pdf", "Lib/Sub/b.pdf": b"pdf2",
                          "Lib/Book.epub/mimetype": b"application/epub+zip",
                          "Lib/Book.epub/OEBPS/ch1.xhtml": b"<html/>"}.items():
            path = os.path.join(self.tmp.name, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def local(self, item):
        return os.path.join(self.tmp.name, *item.path.split("/"))

    def upload_all(self, plan):
        ids = self.service.ensure_folders(plan)
        for it in plan.pending:
            self.service.upload_item(it, self.local(it), ids[it.folder])
        return ids

    def test_folders_are_keyed_by_path_and_read_fresh(self):
        top = self.device.add_folder("Top")
        self.device.add_folder("Sub", top)
        folders = self.service.folders()
        self.assertEqual(sorted(folders), ["Top", "Top/Sub"])
        self.assertEqual(folders["Top/Sub"].parent_id, top)
        self.assertEqual(folders["Top/Sub"].raw["idString"], folders["Top/Sub"].id)
        self.device.folders.clear()
        self.assertEqual(self.service.folders(), {})

    def test_ensure_folders_creates_missing_and_reports_which(self):
        events = []
        plan = plan_entries(ENTRIES)
        ids = self.service.ensure_folders(plan, on_folder=lambda path, created: events.append((path, created)))
        self.assertEqual(events, [("Lib", True), ("Lib/Sub", True)])
        self.assertEqual(ids[""], None)
        self.assertEqual(self.device.folders[ids["Lib/Sub"]]["parentUniqueId"], ids["Lib"])

        events.clear()
        self.service.ensure_folders(plan_entries(ENTRIES), on_folder=lambda path, created: events.append(created))
        self.assertEqual(events, [False, False])
        self.assertEqual(len(self.device.folders), 2)

    def test_resolve_marks_existing_documents_unless_forced(self):
        self.upload_all(plan_entries(ENTRIES))
        plan = self.service.resolve(plan_entries(ENTRIES + [{"path": "Lib/new.pdf", "size": 1}]))
        self.assertEqual(sorted(plan.existing_folders), ["Lib", "Lib/Sub"])
        self.assertEqual({i.name: i.status for i in plan.items},
                         {"a.pdf": "exists", "Book.epub": "exists", "b.pdf": "exists", "new.pdf": "pending"})
        forced = self.service.resolve(plan_entries(ENTRIES), force=True)
        self.assertTrue(all(i.status == "pending" for i in forced.items))

    def test_upload_item_zips_epub_dirs_and_records_outcome(self):
        plan = plan_entries(ENTRIES)
        phases = []
        ids = self.service.ensure_folders(plan)
        (book,) = [i for i in plan.items if i.kind == "epub_dir"]
        self.service.upload_item(book, self.local(book), ids["Lib"],
                                 on_progress=lambda phase, done, total: phases.append(phase))
        self.assertEqual(book.status, "ok")
        self.assertEqual(phases[0], "zipping")
        self.assertIn("uploading", phases)
        self.assertGreater(self.device.books["Book.epub"]["size"], 20)
        self.assertEqual(self.device.books["Book.epub"]["folder"], ids["Lib"])

    def test_upload_item_failure_is_recorded_not_raised(self):
        plan = plan_entries([{"path": "x.pdf", "size": 1}])
        item = plan.items[0]
        self.service.upload_item(item, os.path.join(self.tmp.name, "missing.pdf"), None)
        self.assertEqual(item.status, "failed")
        self.assertFalse(item.unreachable)
        self.assertIn("missing.pdf", item.error)

    def test_documents_lists_a_folder(self):
        ids = self.upload_all(plan_entries(ENTRIES))
        docs = self.service.documents(ids["Lib"])
        self.assertEqual(sorted(d.name for d in docs), ["Book.epub", "a.pdf"])
        self.assertEqual(docs[0].location, "/storage/emulated/0/Books/Book.epub")
        self.assertGreater(docs[0].size, 20)
        self.assertEqual(self.service.documents(None), [])

    def test_folder_counts_and_subtree(self):
        self.upload_all(plan_entries(ENTRIES))
        folders = self.service.folders()
        self.assertEqual({p: f.doc_count for p, f in folders.items()}, {"Lib": 2, "Lib/Sub": 1})
        self.assertEqual(self.service.root_count, 0)
        self.assertEqual([f.path for f in self.service.subtree(folders["Lib"], folders)], ["Lib", "Lib/Sub"])
        self.assertEqual([f.path for f in self.service.subtree(folders["Lib/Sub"], folders)], ["Lib/Sub"])

    def test_find_document_by_path(self):
        self.upload_all(plan_entries(ENTRIES))
        doc = self.service.find_document("Lib/Sub/b.pdf")
        self.assertEqual((doc.name, doc.location), ("b.pdf", "/storage/emulated/0/Books/b.pdf"))
        self.assertIsNone(self.service.find_document("Lib/Sub/nope.pdf"))
        self.assertIsNone(self.service.find_document("Nope/b.pdf"))
        self.assertIsNone(self.service.find_document("b.pdf"))  # not at the root

    def test_delete_folder_is_recursive_documents_first(self):
        self.upload_all(plan_entries(ENTRIES))
        events = []
        result = self.service.delete_folder(self.service.folders()["Lib"], wait=2,
                                            on_event=lambda kind, path: events.append((kind, path)))
        self.assertEqual((result.folders, result.documents, result.complete), (2, 3, True))
        self.assertEqual(self.device.books, {})
        self.assertEqual(self.device.folders, {})
        kinds = [k for k, _ in events]
        self.assertEqual(kinds.index("folder"), kinds.count("document"))  # every document before any folder
        self.assertEqual([p for k, p in events if k == "folder"], ["Lib/Sub", "Lib"])  # deepest first

    def test_delete_folder_finishes_when_the_reader_fails_halfway(self):
        for failing in ("Lib", "Sub"):
            with self.subTest(failing=failing):
                self.upload_all(plan_entries(ENTRIES))
                self.device.half_deletes = {failing}
                result = self.service.delete_folder(self.service.folders()["Lib"], wait=2)
                self.assertEqual((result.folders, result.documents, result.complete), (2, 3, True))
                self.assertEqual(self.device.folders, {})

    def test_delete_folder_reports_a_reader_that_keeps_failing(self):
        self.upload_all(plan_entries(ENTRIES))
        with mock.patch.object(self.service.client, "delete_library", side_effect=RuntimeError("HTTP 500")):
            result = self.service.delete_folder(self.service.folders()["Lib"], wait=0.2)
        self.assertEqual((result.folders, result.complete), (0, False))


if __name__ == "__main__":
    unittest.main()
