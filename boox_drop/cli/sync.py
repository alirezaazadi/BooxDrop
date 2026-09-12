"""`booxdrop sync`: mirror a local directory into the device library."""

import argparse
import os
import sys
import time
import webbrowser

from ..core import Plan, drop_empty_folders, fmt_size, scan_local
from .console import add_device_arguments, open_service, progress_bar


def add_arguments(ap: argparse.ArgumentParser):
    ap.add_argument("directory", nargs="?", default=".", help="local directory to sync (default: cwd)")
    ap.add_argument("--dry-run", action="store_true", help="show the plan without touching the device")
    ap.add_argument("--no-browser", action="store_true", help="do not open the BOOX Drop web page")
    ap.add_argument("--force", action="store_true", help="re-upload files that already exist on the device")
    ap.add_argument("--skip-empty", action="store_true", help="do not create folders that contain no documents")
    add_device_arguments(ap, wait_help="seconds to wait for a sleeping device before giving up (default: 120)")


def print_plan(plan: Plan):
    print("\nFolders to create/map:")
    for f in plan.folders:
        print(f"  /{f}")
    print(f"\nFiles to upload ({len(plan.items)}):")
    for rel in [""] + plan.folders:
        items = plan.items_in(rel)
        if not items:
            continue
        print(f"\n  {('/' + rel) if rel else '/'} ({len(items)})")
        for it in items:
            tag = "  [dir -> .epub]" if it.kind == "epub_dir" else ""
            print(f"    {it.name} ({fmt_size(it.size)}){tag}")
    if plan.dropped:
        print(f"\nLeft out ({len(plan.dropped)}):")
        for d in plan.dropped:
            print(f"  /{d.path}  ({d.reason})")


def run(args) -> int:
    root = os.path.abspath(args.directory)
    if not os.path.isdir(root):
        print(f"Error: '{root}' is not a directory.")
        return 1

    print("=" * 70)
    print(" BooxDrop folder sync")
    print(f" Source: {root}")
    if args.dry_run:
        print(" Mode:   DRY-RUN")
    print("=" * 70)

    print("\nScanning local folders...")
    plan = scan_local(root)
    if args.skip_empty:
        plan = drop_empty_folders(plan)
    total_bytes = sum(it.size for it in plan.items)
    epub_dirs = sum(1 for it in plan.items if it.kind == "epub_dir")
    print(f"Found {len(plan.folders)} folder(s) and {len(plan.items)} document(s) ({fmt_size(total_bytes)}).")
    if epub_dirs:
        print(f"  {epub_dirs} unpacked EPUB folder(s) will be zipped into .epub files.")
    if plan.dropped:
        print(f"  {len(plan.dropped)} file(s) are not documents and will be left out"
              + ("." if args.dry_run or args.verbose else " (use --dry-run to list them)."))
    renamed = [it for it in plan.items if it.name != it.local_name]
    if renamed:
        print("  Renamed for the device (invalid characters or duplicate names):")
        for it in renamed:
            print(f"    /{it.folder}/{it.local_name}  ->  {it.name}")

    if not plan.items and not plan.folders:
        print("Nothing to sync.")
        return 0
    if args.dry_run:
        print_plan(plan)
        print("\nDry-run complete; nothing was changed.")
        return 0

    print()
    service = open_service(args)
    if service is None:
        return 1
    panel_url = f"{service.client.base_url}/#/pc/document"
    if not args.no_browser:
        webbrowser.open(panel_url)

    print("\nCreating folders...")
    created = []
    folder_ids = service.ensure_folders(plan, on_folder=lambda path, new: created.append(path) if new else None)
    print(f"{len(plan.folders)} folder(s) ready ({len(created)} new).")
    service.resolve(plan, force=args.force)

    print("\nUploading documents...")
    uploaded = skipped = 0
    bytes_up = 0
    failed = []
    start = time.time()
    total = len(plan.items)
    stopped = None
    idx = 0
    try:
        for rel in [""] + plan.folders:
            items = plan.items_in(rel)
            if not items:
                continue
            print(f"\n{('/' + rel) if rel else '/'}  ({len(items)} items)")
            for it in items:
                idx += 1
                prefix = f"  [{idx}/{total}] {it.name[:40]:<40}"
                if it.status == "exists":
                    print(f"{prefix} skipped (exists)")
                    skipped += 1
                    continue
                src = os.path.join(root, *it.path.split("/"))
                t0 = time.time()

                def on_progress(phase, done, size, prefix=prefix):
                    if phase == "zipping":
                        sys.stdout.write(f"{prefix} zipping...")
                        sys.stdout.flush()
                    else:
                        progress_bar(done, size, prefix)

                service.upload_item(it, src, folder_ids[rel], on_progress=on_progress)
                if it.status == "ok":
                    progress_bar(it.bytes, it.bytes, prefix)
                    print(f"  ok ({fmt_size(it.bytes / max(0.01, time.time() - t0))}/s)")
                    uploaded += 1
                    bytes_up += it.bytes
                else:
                    print(f"\n  failed: {it.name}: {it.error}")
                    failed.append((rel, it.name))
                    if it.unreachable:
                        stopped = "device"
                        raise StopIteration
    except StopIteration:
        print("\nStopping: the device stayed offline. Re-run to resume; files already on the device are skipped.")
    except KeyboardInterrupt:
        stopped = "user"
        print("\nInterrupted. Re-run to resume; files already on the device are skipped.")

    print("\n" + "=" * 70)
    print(f" Uploaded: {uploaded}   Skipped: {skipped}   Failed: {len(failed)}")
    print(f" Data:     {fmt_size(bytes_up)} in {time.time() - start:.0f}s")
    print(f" Panel:    {panel_url}")
    if failed:
        print(" Failed files:")
        for rel, name in failed:
            print(f"   {('/' + rel) if rel else '/'}/{name}")
    print("=" * 70)
    return 1 if failed or stopped else 0
