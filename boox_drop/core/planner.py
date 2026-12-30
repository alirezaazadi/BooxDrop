"""Pure planning rules: which local files count as documents, how a folder tree maps
onto the device library, and how names must be adapted for it. No device access."""

import os
import posixpath
import unicodedata
import zipfile
from typing import Dict, List

from .model import Dropped, Item, Plan

SUPPORTED_EXTENSIONS = {
    '.pdf', '.epub', '.mobi', '.azw', '.azw3', '.cbz', '.cbr',
    '.chm', '.djvu', '.doc', '.docm', '.docx', '.fb2', '.fbz',
    '.jeb', '.jdnovel', '.odt', '.pdb', '.prc', '.rtf', '.sxw',
    '.trc', '.txt', '.xml', '.htm', '.html', '.xhtml',
    '.ppt', '.pptx', '.xls', '.xlsx', '.caj',
}
JUNK_DIRS = {"__pycache__", "node_modules", "__MACOSX"}
EPUB_SKIP_FILES = {"iTunesMetadata.plist", "iTunesMetadata-original.plist"}  # Apple Books leftovers

# Android external storage rejects FAT-invalid characters; the device answers HTTP 500.
_UNSAFE_CHARS = str.maketrans({":": " -", "\\": "_", "/": "_", "*": "_", "?": "_",
                               '"': "'", "<": "(", ">": ")", "|": "-"})


def device_safe_name(name):
    return " ".join(name.translate(_UNSAFE_CHARS).split())


def local_safe_name(name):
    name = device_safe_name(name) if os.name == "nt" else name.replace("/", "_").replace("\\", "_")
    return name if name.strip(". ") else "_"


def path_key(path):
    return unicodedata.normalize("NFC", path).casefold()


def fmt_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _hidden_or_junk(parts):
    return any(p.startswith(".") for p in parts) or any(p in JUNK_DIRS for p in parts)


def plan_entries(entries) -> Plan:
    """Map a file listing onto device folders.

    entries: {"path": "A/B/c.pdf", "size": 123} for files, {"path": "A/B", "dir": True}
    for directories; paths are relative and "/"-separated.
    """
    items_by_folder: Dict[str, List[Item]] = {}
    folders, dropped, epubs = set(), [], {}

    for e in entries:
        path = posixpath.normpath(str(e.get("path", "")).replace("\\", "/")).strip("/")
        if not path or path == "." or path.split("/")[0] == "..":
            continue
        parts = path.split("/")
        if e.get("dir"):
            if not _hidden_or_junk(parts) and not any(p.lower().endswith(".epub") for p in parts):
                folders.add(path)
            continue
        size = int(e.get("size") or 0)
        if _hidden_or_junk(parts):
            dropped.append(Dropped(path, "hidden or system file"))
            continue
        epub_idx = next((i for i, p in enumerate(parts[:-1]) if p.lower().endswith(".epub")), None)
        if epub_idx is not None:
            if parts[-1] in EPUB_SKIP_FILES:
                continue
            ep = epubs.setdefault("/".join(parts[:epub_idx + 1]), {"members": [], "size": 0})
            ep["members"].append(path)
            ep["size"] += size
            continue
        folder, name = posixpath.split(path)
        ext = posixpath.splitext(name)[1].lower()
        if ext not in SUPPORTED_EXTENSIONS:
            dropped.append(Dropped(path, f"unsupported type '{ext or 'no extension'}'"))
            continue
        items_by_folder.setdefault(folder, []).append(
            Item("file", path, name, device_safe_name(name), size, folder=folder))

    for rel, ep in epubs.items():
        folder, name = posixpath.split(rel)
        items_by_folder.setdefault(folder, []).append(
            Item("epub_dir", rel, name, device_safe_name(name), ep["size"], folder=folder,
                 members=sorted(ep["members"])))

    for f in list(folders) + [k for k in items_by_folder if k]:
        while f:
            folders.add(f)
            f = posixpath.dirname(f)
    ordered = sorted(folders, key=lambda p: p.split("/"))  # tree order; parents sort before children
    for items in items_by_folder.values():
        items.sort(key=lambda i: i.name.lower())
    assign_unique_names(ordered, items_by_folder)
    return Plan(ordered, [i for rel in [""] + ordered for i in items_by_folder.get(rel, [])], dropped)


def assign_unique_names(folders, items_by_folder):
    """The device keeps all documents in one flat directory, so a name may exist only
    once; later occurrences get a folder-qualified name (item.dup_of is set)."""
    seen = set()
    for rel in [""] + list(folders):
        for it in items_by_folder.get(rel, []):
            if it.name in seen:
                stem, ext = posixpath.splitext(it.name)
                leaf = posixpath.basename(rel) or "root"
                full = rel.replace("/", " - ") or "root"
                for suffix in (leaf, full):
                    candidate = f"{stem} ({suffix}){ext}"
                    if candidate not in seen:
                        break
                it.dup_of = stem + ext
                it.name = candidate
            seen.add(it.name)


def drop_empty_folders(plan: Plan) -> Plan:
    """Keep only folders that contain documents somewhere below them."""
    keep = set()
    for it in plan.items:
        p = it.folder
        while p:
            keep.add(p)
            p = posixpath.dirname(p)
    plan.folders = [f for f in plan.folders if f in keep]
    return plan


def scan_local(root) -> Plan:
    """plan_entries() over a directory tree on disk."""
    entries = []
    for cur, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in JUNK_DIRS)
        rel = os.path.relpath(cur, root)
        base = "" if rel == "." else rel.replace(os.sep, "/") + "/"
        for d in dirs:
            entries.append({"path": base + d, "dir": True})
        for f in sorted(files):
            full = os.path.join(cur, f)
            if os.path.isfile(full):
                entries.append({"path": base + f, "size": os.path.getsize(full)})
    return plan_entries(entries)


def package_epub_dir(epub_dir, out_path):
    """Zip an unpacked EPUB directory into a spec-compliant .epub."""
    with zipfile.ZipFile(out_path, "w") as zf:
        mimetype = os.path.join(epub_dir, "mimetype")
        if os.path.isfile(mimetype):
            zf.write(mimetype, "mimetype", compress_type=zipfile.ZIP_STORED)
        else:
            zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for cur, dirs, files in os.walk(epub_dir):
            dirs.sort()
            for f in sorted(files):
                if f.startswith(".") or f == "mimetype" or f in EPUB_SKIP_FILES:
                    continue
                full = os.path.join(cur, f)
                zf.write(full, os.path.relpath(full, epub_dir), compress_type=zipfile.ZIP_DEFLATED)
