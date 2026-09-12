"""`booxdrop ls`: show the device library."""

import argparse

from ..core import fmt_size
from .console import add_device_arguments, open_service


def add_arguments(ap: argparse.ArgumentParser):
    ap.add_argument("path", nargs="?", default="",
                    help="folder to list, e.g. Books/Rust (default: the whole folder tree)")
    ap.add_argument("-R", "--recursive", action="store_true", help="list documents in every folder, not just counts")
    add_device_arguments(ap)


def run(args) -> int:
    service = open_service(args)
    if service is None:
        return 1
    folders = service.folders()
    path = args.path.strip("/")
    if path and path not in folders:
        print(f"No folder '/{path}' on the device.")
        return 1

    def list_docs(folder_id, indent):
        for doc in service.documents(folder_id):
            print(f"{indent}{doc.name}  ({fmt_size(doc.size)})")

    if path:
        base = folders[path]
        shown = service.subtree(base, folders)[1:]
        base_depth = path.count("/") + 1
        print(f"\n/{path}  ({base.doc_count} documents)")
    else:
        base = None
        shown = list(folders.values())
        base_depth = 0
        total = service.root_count + sum(f.doc_count for f in folders.values())
        print(f"\n/  ({len(folders)} folders, {total} documents)")

    for f in shown:  # subfolders first, then the documents of the listed folder itself
        indent = "  " * (f.path.count("/") - base_depth + 1)
        print(f"{indent}{f.name}/  ({f.doc_count})")
        if args.recursive and f.doc_count:
            list_docs(f.id, indent + "  ")
    if (base.doc_count if base else service.root_count):
        list_docs(base.id if base else None, "  ")
    return 0
