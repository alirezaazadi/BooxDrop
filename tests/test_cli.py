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


class SyncCommand(unittest.TestCase):
    def setUp(self):
        self.device = FakeDevice()
        self.server, self.url = serve(self.device)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        for rel, data in {"Lib/a.pdf": b"a", "Lib/Sub/a.pdf": b"aa", "Lib/Sub/x: y.txt": b"t",
                          "Lib/Sub/skip.jpg": b"j", "Lib/Book.epub/mimetype": b"application/epub+zip",
                          "Lib/Book.epub/OEBPS/c.xhtml": b"<p/>"}.items():
            path = os.path.join(self.root, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_dry_run_changes_nothing(self):
        code, out = self.run_cli("sync", self.root, "--url", self.url, "--no-browser", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("x: y.txt  ->  x - y.txt", out)
        self.assertIn("/Lib/Sub/skip.jpg  (unsupported type '.jpg')", out)
        self.assertEqual(self.device.folders, {})

    def test_sync_then_resync_skips_existing(self):
        code, out = self.run_cli("sync", self.root, "--url", self.url, "--no-browser")
        self.assertEqual(code, 0)
        self.assertIn("Uploaded: 4   Skipped: 0   Failed: 0", out)
        self.assertEqual(sorted(self.device.books), ["Book.epub", "a (Sub).pdf", "a.pdf", "x - y.txt"])
        self.assertEqual(sorted(f["name"] for f in self.device.folders.values()), ["Lib", "Sub"])

        code, out = self.run_cli("sync", self.root, "--url", self.url, "--no-browser")
        self.assertEqual(code, 0)
        self.assertIn("2 folder(s) ready (0 new)", out)
        self.assertIn("Uploaded: 0   Skipped: 4   Failed: 0", out)

    def test_unreachable_device_exits_nonzero(self):
        code, out = self.run_cli("sync", self.root, "--url", "http://127.0.0.1:9", "--no-browser", "--wait", "0")
        self.assertEqual(code, 1)
        self.assertIn("Cannot reach", out)


class LsAndRmCommands(unittest.TestCase):
    def setUp(self):
        self.device = FakeDevice()
        self.server, self.url = serve(self.device)
        books = self.device.add_folder("Books")
        rust = self.device.add_folder("Rust", books)
        self.device.add_folder("Empty", books)
        self.device.add_folder("Notes")
        for name, folder, size in (("intro.pdf", books, 1000), ("book.epub", rust, 2048), ("loose.txt", None, 10)):
            self.device.books[name] = {"name": name, "folder": folder, "size": size}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def run_cli(self, *argv, stdin=""):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("sys.stdin", io.StringIO(stdin)):
            code = cli.main([*argv, "--url", self.url])
        return code, out.getvalue()

    def test_ls_tree_with_counts_then_root_documents(self):
        code, out = self.run_cli("ls")
        self.assertEqual(code, 0)
        body = out[out.index("\n/") + 1:]
        self.assertEqual(body.splitlines(), [
            "/  (4 folders, 3 documents)",
            "  Books/  (1)",
            "    Rust/  (1)",
            "    Empty/  (0)",
            "  Notes/  (0)",
            "  loose.txt  (10.0 B)",
        ])

    def test_ls_folder_and_recursive(self):
        code, out = self.run_cli("ls", "Books")
        self.assertEqual(code, 0)
        self.assertIn("/Books  (1 documents)\n  Rust/  (1)\n  Empty/  (0)\n  intro.pdf  (1000.0 B)", out)
        code, out = self.run_cli("ls", "-R", "Books")
        self.assertIn("  Rust/  (1)\n    book.epub  (2.0 KB)\n", out)
        code, out = self.run_cli("ls", "Nope")
        self.assertEqual(code, 1)
        self.assertIn("No folder '/Nope'", out)

    def test_rm_asks_then_deletes_recursively(self):
        code, out = self.run_cli("rm", "Books", stdin="n\n")
        self.assertEqual(code, 0)
        self.assertIn("folder with 2 subfolder(s) and 2 document(s)", out)
        self.assertIn("Skipped.", out)
        self.assertEqual(len(self.device.folders), 4)

        code, out = self.run_cli("rm", "Books", stdin="y\n")
        self.assertEqual(code, 0)
        self.assertIn("Deleted 3 folder(s) and 2 document(s).", out)
        self.assertEqual(sorted(f["name"] for f in self.device.folders.values()), ["Notes"])
        self.assertEqual(sorted(self.device.books), ["loose.txt"])

    def test_rm_document_and_missing_path(self):
        code, out = self.run_cli("rm", "-y", "Books/Rust/book.epub", "Books/nope.pdf", "loose.txt")
        self.assertEqual(code, 1)
        self.assertIn("/Books/Rust/book.epub: document, 2.0 KB\nDeleted.", out)
        self.assertIn("No folder or document '/Books/nope.pdf'", out)
        self.assertEqual(sorted(self.device.books), ["intro.pdf"])


class Parser(unittest.TestCase):
    def test_subcommands_are_registered(self):
        parser = cli.build_parser()
        for name, argv in (("web", []), ("sync", ["."]), ("download", ["x"]), ("ls", []), ("rm", ["x"])):
            args = parser.parse_args([name, *argv])
            self.assertEqual(args.command, name)
            self.assertIs(args.run, cli.COMMANDS[name][0].run)

    def test_command_is_required(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.build_parser().parse_args([])


if __name__ == "__main__":
    unittest.main()
