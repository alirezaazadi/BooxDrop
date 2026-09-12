"""`booxdrop rm`: delete folders (with everything below them) or documents from the device."""

import argparse

from ..core import fmt_size
from .console import add_device_arguments, confirm, open_service


def add_arguments(ap: argparse.ArgumentParser):
    ap.add_argument("paths", nargs="+", metavar="path",
                    help="folder (Books/Old) or document (Books/Old/notes.pdf) on the device")
    ap.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    add_device_arguments(ap)


def run(args) -> int:
    service = open_service(args)
    if service is None:
        return 1
    folders = service.folders()
    failed = 0
    for raw in args.paths:
        path = raw.strip("/")
        if path in folders:
            folder = folders[path]
            below = service.subtree(folder, folders)
            docs = sum(f.doc_count for f in below)
            print(f"\n/{path}: folder with {len(below) - 1} subfolder(s) and {docs} document(s)")
            if not (args.yes or confirm("Delete all of it?")):
                print("Skipped.")
                continue
            result = service.delete_folder(folder, on_event=lambda kind, p: print(f"  deleted {kind} /{p}"))
            if result.complete:
                print(f"Deleted {result.folders} folder(s) and {result.documents} document(s).")
            else:
                print(f"/{path} is still listed by the device; it may need a moment. Run `booxdrop ls` to check.")
                failed += 1
            folders = service.folders()
            continue
        doc = service.find_document(path, folders)
        if doc is None:
            print(f"\nNo folder or document '/{path}' on the device.")
            failed += 1
            continue
        print(f"\n/{path}: document, {fmt_size(doc.size)}")
        if not (args.yes or confirm("Delete it?")):
            print("Skipped.")
            continue
        if service.delete_document(doc):
            print("Deleted.")
        else:
            print("The device refused to delete it.")
            failed += 1
    return 1 if failed else 0
