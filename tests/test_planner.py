import os
import tempfile
import unittest
import zipfile

from boox_drop.core.model import Item
from boox_drop.core.planner import (
    assign_unique_names,
    device_safe_name,
    drop_empty_folders,
    fmt_size,
    package_epub_dir,
    plan_entries,
    scan_local,
)
from boox_drop.device import MultipartStream


class DeviceSafeName(unittest.TestCase):
    def test_replaces_fat_invalid_characters(self):
        self.assertEqual(device_safe_name("Title: Sub/Part? <v1>|x*.pdf"), "Title - Sub_Part_ (v1)-x_.pdf")

    def test_collapses_whitespace(self):
        self.assertEqual(device_safe_name("  a   b  .txt"), "a b .txt")

    def test_leaves_valid_names_alone(self):
        self.assertEqual(device_safe_name("Plain name (2024).epub"), "Plain name (2024).epub")


class PlanEntries(unittest.TestCase):
    ENTRIES = [
        {"path": "Lib", "dir": True},
        {"path": "Lib/Empty", "dir": True},
        {"path": "Lib/Sub/paper.pdf", "size": 10},
        {"path": "Lib/paper.pdf", "size": 20},
        {"path": "Lib/Sub/note: draft.txt", "size": 5},
        {"path": "Lib/Sub/photo.jpg", "size": 5},
        {"path": "Lib/.DS_Store", "size": 1},
        {"path": "Lib/__pycache__/x.pdf", "size": 1},
        {"path": "Lib/Book.epub/mimetype", "size": 20},
        {"path": "Lib/Book.epub/META-INF/container.xml", "size": 30},
        {"path": "Lib/Book.epub/iTunesMetadata.plist", "size": 99},
        {"path": "root.pdf", "size": 7},
    ]

    def setUp(self):
        self.plan = plan_entries(self.ENTRIES)

    def test_folders_include_ancestors_and_empty_dirs_parents_first(self):
        self.assertEqual(self.plan.folders, ["Lib", "Lib/Empty", "Lib/Sub"])

    def test_items_are_ordered_root_first_then_by_folder(self):
        self.assertEqual([i.folder for i in self.plan.items], ["", "Lib", "Lib", "Lib/Sub", "Lib/Sub"])
        self.assertEqual([i.name for i in self.plan.items_in("")], ["root.pdf"])

    def test_unpacked_epub_becomes_one_item_without_itunes_metadata(self):
        (book,) = [i for i in self.plan.items_in("Lib") if i.kind == "epub_dir"]
        self.assertEqual(book.name, "Book.epub")
        self.assertEqual(book.members, ["Lib/Book.epub/META-INF/container.xml", "Lib/Book.epub/mimetype"])
        self.assertEqual(book.size, 50)

    def test_dropped_files_carry_reasons(self):
        reasons = {d.path: d.reason for d in self.plan.dropped}
        self.assertEqual(reasons["Lib/Sub/photo.jpg"], "unsupported type '.jpg'")
        self.assertEqual(reasons["Lib/.DS_Store"], "hidden or system file")
        self.assertEqual(reasons["Lib/__pycache__/x.pdf"], "hidden or system file")
        self.assertEqual(len(reasons), 3)

    def test_invalid_characters_are_renamed_but_local_name_kept(self):
        (note,) = [i for i in self.plan.items_in("Lib/Sub") if i.local_name == "note: draft.txt"]
        self.assertEqual(note.name, "note - draft.txt")

    def test_duplicate_names_get_folder_suffix(self):
        by_path = {i.path: i for i in self.plan.items}
        self.assertEqual(by_path["Lib/paper.pdf"].name, "paper.pdf")
        self.assertEqual(by_path["Lib/Sub/paper.pdf"].name, "paper (Sub).pdf")
        self.assertEqual(by_path["Lib/Sub/paper.pdf"].dup_of, "paper.pdf")

    def test_ignores_paths_escaping_the_root(self):
        plan = plan_entries([{"path": "../x.pdf", "size": 1}, {"path": "/", "dir": True}])
        self.assertEqual((plan.folders, plan.items, plan.dropped), ([], [], []))

    def test_drop_empty_folders(self):
        plan = drop_empty_folders(self.plan)
        self.assertEqual(plan.folders, ["Lib", "Lib/Sub"])

    def test_public_shape_is_json_friendly(self):
        pub = self.plan.public()
        self.assertEqual(set(pub), {"folders", "folders_existing", "items", "dropped"})
        self.assertEqual(pub["items"][0]["status"], "pending")
        self.assertEqual(pub["dropped"][0], {"path": "Lib/Sub/photo.jpg", "reason": "unsupported type '.jpg'"})


class AssignUniqueNames(unittest.TestCase):
    def test_falls_back_to_full_path_when_leaf_collides(self):
        def item(folder):
            return Item("file", f"{folder}/a.pdf", "a.pdf", "a.pdf", 1, folder=folder)

        items = {"": [item("")], "X/S": [item("X/S")], "Y/S": [item("Y/S")]}
        assign_unique_names(["X", "Y", "X/S", "Y/S"], items)
        self.assertEqual(items["X/S"][0].name, "a (S).pdf")
        self.assertEqual(items["Y/S"][0].name, "a (Y - S).pdf")


class OnDisk(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.write("A/one.pdf", b"1")
        self.write("A/B/two.epub", b"22")
        self.write("A/.hidden/three.pdf", b"3")
        self.write("Book.epub/mimetype", b"application/epub+zip")
        self.write("Book.epub/META-INF/container.xml", b"<xml/>")
        self.write("Book.epub/iTunesMetadata.plist", b"plist")
        os.makedirs(os.path.join(self.root, "Empty"))

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, data):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)

    def test_scan_local(self):
        plan = scan_local(self.root)
        self.assertEqual(plan.folders, ["A", "A/B", "Empty"])
        self.assertEqual([i.name for i in plan.items_in("")], ["Book.epub"])
        self.assertEqual([i.name for i in plan.items_in("A/B")], ["two.epub"])
        self.assertEqual(plan.dropped, [])

    def test_package_epub_dir(self):
        out = os.path.join(self.root, "out.epub")
        package_epub_dir(os.path.join(self.root, "Book.epub"), out)
        with zipfile.ZipFile(out) as zf:
            infos = zf.infolist()
            self.assertEqual(infos[0].filename, "mimetype")
            self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
            self.assertEqual(sorted(i.filename for i in infos), ["META-INF/container.xml", "mimetype"])


class Multipart(unittest.TestCase):
    def test_body_matches_declared_length_and_streams_file(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"x" * 200_000)
        try:
            seen = []
            body = MultipartStream({"parent": "42", "sender": "web"}, f.name, 'my "book".pdf', "BOUNDARY",
                                   callback=lambda sent, total: seen.append((sent, total)))
            data = b""
            while True:
                chunk = body.read(4096)
                if not chunk:
                    break
                data += chunk
            body.close()
        finally:
            os.remove(f.name)
        self.assertEqual(len(data), body.total_size)
        self.assertTrue(data.startswith(b'--BOUNDARY\r\nContent-Disposition: form-data; name="parent"\r\n\r\n42\r\n'))
        self.assertIn(b'filename="my \\"book\\".pdf"', data)
        self.assertTrue(data.endswith(b"\r\n--BOUNDARY--\r\n"))
        self.assertEqual(seen[-1], (200_000, 200_000))
        self.assertEqual(body.content_type, "multipart/form-data; boundary=BOUNDARY")


class FmtSize(unittest.TestCase):
    def test_units(self):
        self.assertEqual(fmt_size(512), "512.0 B")
        self.assertEqual(fmt_size(1536), "1.5 KB")
        self.assertEqual(fmt_size(3 * 1024 ** 3), "3.0 GB")


if __name__ == "__main__":
    unittest.main()
