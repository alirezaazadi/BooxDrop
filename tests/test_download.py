import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
from fake_device import FakeDevice, serve  # noqa: E402

from boox_drop import cli  # noqa: E402

LIBRARY = {
    "top.pdf": b"top",
    "Lib/a.pdf": b"first",
    "Lib/Sub/a.pdf": b"second",
    "Lib/Sub/x: y.txt": b"text",
    "Lib/Book.epub/mimetype": b"application/epub+zip",
    "Lib/Book.epub/OEBPS/c.xhtml": b"<p/>",
}


class DownloadCommand(unittest.TestCase):
    def setUp(self):
        self.device = FakeDevice()
        self.server, self.url = serve(self.device)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.root = os.path.join(tmp.name, "mybooks")

    def path(self, rel):
        return os.path.join(self.root, *rel.split("/"))

    def write(self, rel, data=b"local"):
        os.makedirs(os.path.dirname(self.path(rel)), exist_ok=True)
        with open(self.path(rel), "wb") as f:
            f.write(data)

    def read(self, rel):
        with open(self.path(rel), "rb") as f:
            return f.read()

    def files(self):
        return sorted(os.path.relpath(os.path.join(cur, f), self.root).replace(os.sep, "/")
                      for cur, _, names in os.walk(self.root) for f in names)

    def add_book(self, name, folder=None, data=b"reader"):
        self.device.books[name] = {"name": name, "folder": folder, "size": len(data), "data": data}

    def run_cli(self, command, *options, stdin="", url=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("sys.stdin", io.StringIO(stdin)):
            code = cli.main([command, self.root, *options, "--url", url or self.url])
        return code, out.getvalue()

    def sync_library(self):
        for rel, data in LIBRARY.items():
            self.write(rel, data)
        self.assertEqual(self.run_cli("sync", "--no-browser")[0], 0)

    def test_recreates_the_library_in_a_new_directory(self):
        books = self.device.add_folder("Books")
        rust = self.device.add_folder("Rust", books)
        self.device.add_folder("Empty", books)
        self.add_book("loose.txt", None, b"root")
        self.add_book("intro.pdf", books, b"intro")
        self.add_book("کتاب & more.epub", rust, b"rust" * 50000)
        code, out = self.run_cli("download")
        self.assertEqual(code, 0)
        self.assertIn("Downloaded: 3   Unchanged: 0   Failed: 0", out)
        self.assertEqual(self.files(), sorted(["Books/Rust/کتاب & more.epub", "Books/intro.pdf", "loose.txt"]))
        self.assertEqual(self.read("Books/Rust/کتاب & more.epub"), b"rust" * 50000)
        self.assertTrue(os.path.isdir(self.path("Books/Empty")))
        self.assertEqual(len(self.device.books), 3)

    def test_second_run_downloads_nothing_unless_forced(self):
        self.add_book("a.pdf")
        self.run_cli("download")
        self.device.downloads.clear()
        code, out = self.run_cli("download")
        self.assertEqual((code, self.device.downloads), (0, []))
        self.assertIn("Downloaded: 0   Unchanged: 1   Failed: 0", out)
        self.run_cli("download", "--force")
        self.assertEqual(len(self.device.downloads), 1)

    def test_files_renamed_by_sync_are_recognised(self):
        self.sync_library()
        before = self.files()
        code, out = self.run_cli("download")
        self.assertEqual((code, self.device.downloads), (0, []))
        self.assertIn("Unchanged: 5", out)
        self.assertEqual(self.files(), before)

    def test_changed_document_replaces_the_file_sync_uploaded(self):
        self.sync_library()
        before = self.files()
        self.device.books["a (Sub).pdf"].update(data=b"second, annotated", size=17)
        self.assertEqual(self.run_cli("download")[0], 0)
        self.assertEqual(self.read("Lib/Sub/a.pdf"), b"second, annotated")
        self.assertEqual(self.read("Lib/a.pdf"), b"first")
        self.assertEqual(self.files(), before)

    def test_unpacked_epub_is_never_replaced(self):
        self.sync_library()
        self.device.books["Book.epub"].update(data=b"changed", size=7)
        code, _ = self.run_cli("download", "--force")
        self.assertEqual(code, 0)
        self.assertEqual(self.read("Lib/Book.epub/mimetype"), b"application/epub+zip")

    def test_unsupported_type_on_the_reader_is_not_downloaded_twice(self):
        self.add_book("cover.png")
        self.run_cli("download")
        self.run_cli("download")
        self.assertEqual(len(self.device.downloads), 1)

    def test_dry_run_writes_nothing(self):
        self.add_book("a.pdf", self.device.add_folder("Books"))
        code, out = self.run_cli("download", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("/Books/a.pdf", out)
        self.assertFalse(os.path.exists(self.root))
        self.assertEqual(self.device.downloads, [])

    def test_names_from_the_reader_stay_inside_the_directory(self):
        up = self.device.add_folder("..", self.device.add_folder(".."))
        self.add_book("escape.pdf", up)
        self.add_book("song.pdf", self.device.add_folder("AC/DC"))
        self.assertEqual(self.run_cli("download")[0], 0)
        self.assertEqual(self.files(), ["AC_DC/song.pdf", "_/_/escape.pdf"])
        self.assertEqual(os.listdir(os.path.dirname(self.root)), ["mybooks"])

    def test_two_documents_with_one_local_path_do_not_overwrite_each_other(self):
        self.add_book("a.pdf", None, b"one")
        self.device.books["other"] = {"name": "a.pdf", "folder": None, "size": 9}
        code, out = self.run_cli("download")
        self.assertEqual(code, 1)
        self.assertIn("Downloaded: 1   Unchanged: 0   Failed: 1", out)

    def test_interrupted_transfer_is_retried(self):
        self.add_book("a.pdf", None, b"0123456789")
        self.device.truncated_downloads = 1
        self.assertEqual(self.run_cli("download")[0], 0)
        self.assertEqual(self.read("a.pdf"), b"0123456789")

    def test_failed_transfer_keeps_the_old_file_and_leaves_no_partial(self):
        self.write("a.pdf", b"old")
        self.add_book("a.pdf", None, b"0123456789")
        self.device.truncated_downloads = 99
        code, out = self.run_cli("download")
        self.assertEqual(code, 1)
        self.assertIn("Failed: 1", out)
        self.assertEqual((self.files(), self.read("a.pdf")), (["a.pdf"], b"old"))

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "needs enforced POSIX permissions")
    def test_unwritable_folder_fails_its_documents_and_the_rest_continue(self):
        self.add_book("a.pdf", self.device.add_folder("Locked"))
        self.add_book("b.pdf", self.device.add_folder("Open"))
        os.makedirs(self.path("Locked"))
        os.chmod(self.path("Locked"), 0o555)
        self.addCleanup(os.chmod, self.path("Locked"), 0o755)
        code, out = self.run_cli("download")
        self.assertEqual(code, 1)
        self.assertIn("Permission denied", out)
        self.assertNotIn("offline", out)
        self.assertEqual(self.files(), ["Open/b.pdf"])

    def test_local_only_files_are_listed_and_kept(self):
        self.add_book("a.pdf")
        self.write("mine/own.pdf")
        code, out = self.run_cli("download")
        self.assertEqual(code, 0)
        self.assertIn("  /mine/own.pdf\n  /mine/\n", out)
        self.assertEqual(self.files(), ["a.pdf", "mine/own.pdf"])

    def test_delete_asks_before_removing_local_only_documents(self):
        self.add_book("a.pdf")
        self.write("mine/own.pdf")
        self.write("mine/Old.epub/mimetype")
        self.write("photo.jpg")
        self.run_cli("download", "--delete", stdin="n\n")
        self.assertEqual(self.files(), ["a.pdf", "mine/Old.epub/mimetype", "mine/own.pdf", "photo.jpg"])
        code, _ = self.run_cli("download", "--delete", stdin="y\n")
        self.assertEqual(code, 0)
        self.assertEqual(self.files(), ["a.pdf", "photo.jpg"])
        self.assertFalse(os.path.exists(self.path("mine")))

    def test_delete_keeps_a_file_that_differs_only_in_case(self):
        self.add_book("A.pdf", self.device.add_folder("Books"))
        self.write("books/a.pdf", b"reader")
        self.run_cli("download", "--delete", "--yes")
        self.assertEqual([f.lower() for f in self.files()], ["books/a.pdf"])

    def test_delete_keeps_a_file_the_reader_has_when_another_folder_has_the_same_name(self):
        self.add_book("a.pdf", self.device.add_folder("Sub"))
        self.write("a.pdf", b"mine")
        self.write("Sub/a.pdf", b"reader")
        _, out = self.run_cli("download", "--delete", "--yes")
        self.assertNotIn("/Sub/a.pdf", out)
        self.assertEqual(self.files(), ["Sub/a.pdf"])

    def test_exact_name_wins_over_a_name_sync_would_have_given(self):
        sub = self.device.add_folder("Sub")
        self.add_book("a.pdf", sub, b"exact")
        self.add_book("a (Sub).pdf", sub, b"qualified")
        self.write("a.pdf", b"mine")
        self.write("Sub/a.pdf", b"old")
        self.assertEqual(self.run_cli("download")[0], 0)
        self.assertEqual({f: self.read(f) for f in self.files()},
                         {"a.pdf": b"mine", "Sub/a.pdf": b"exact", "Sub/a (Sub).pdf": b"qualified"})

    def test_delete_does_nothing_after_a_failed_download(self):
        self.add_book("a.pdf", None, b"0123456789")
        self.write("own.pdf")
        self.device.truncated_downloads = 99
        self.assertEqual(self.run_cli("download", "--delete", "--yes")[0], 1)
        self.assertEqual(self.files(), ["own.pdf"])

    def test_delete_does_nothing_when_the_reader_lists_no_documents(self):
        self.write("own.pdf")
        code, _ = self.run_cli("download", "--delete", "--yes")
        self.assertEqual(code, 1)
        self.assertEqual(self.files(), ["own.pdf"])

    def test_delete_does_nothing_when_the_listing_is_shorter_than_the_count(self):
        self.add_book("a.pdf")
        self.add_book("b.pdf")
        self.write("b.pdf", b"reader")
        full = self.device.listing

        def short(args):
            page = full(args)
            page["visibleBookList"] = [b for b in page["visibleBookList"] if b["name"] != "b.pdf"]
            return page

        with mock.patch.object(self.device, "listing", short):
            code, _ = self.run_cli("download", "--delete", "--yes")
        self.assertEqual(code, 1)
        self.assertEqual(self.files(), ["a.pdf", "b.pdf"])

    def test_target_that_is_a_file_is_refused(self):
        with open(self.root, "wb") as f:
            f.write(b"x")
        code, out = self.run_cli("download")
        self.assertEqual(code, 1)
        self.assertIn("is not a directory", out)

    def test_unreachable_reader_exits_nonzero(self):
        code, out = self.run_cli("download", "--wait", "0", url="http://127.0.0.1:9")
        self.assertEqual(code, 1)
        self.assertIn("Cannot reach", out)


if __name__ == "__main__":
    unittest.main()
