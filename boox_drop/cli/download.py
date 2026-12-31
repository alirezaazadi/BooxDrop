"""`booxdrop download`: copy the device library into a local directory."""

import argparse
import os
import time

from ..core import DownloadPlan, fmt_size
from ..device import DeviceUnreachable
from .console import add_device_arguments, confirm, open_service, progress_bar


def add_arguments(ap: argparse.ArgumentParser):
    ap.add_argument("directory", help="local directory to copy the library into; created if missing")
    ap.add_argument("--dry-run", action="store_true", help="show what would change without writing anything")
    ap.add_argument("--force", action="store_true", help="download files again even if the size already matches")
    ap.add_argument("--delete", action="store_true",
                    help="also delete local documents and folders that are not on the device (asks first)")
    ap.add_argument("-y", "--yes", action="store_true", help="do not ask before deleting")
    add_device_arguments(ap)


def print_extra(plan: DownloadPlan):
    if plan.extra or plan.extra_folders:
        print(f"\nNot on the device ({len(plan.extra)} document(s), {len(plan.extra_folders)} folder(s)):")
        for path in plan.extra + [f + "/" for f in plan.extra_folders]:
            print(f"  /{path}")


def run(args) -> int:
    root = os.path.abspath(args.directory)
    if os.path.exists(root) and not os.path.isdir(root):
        print(f"Error: '{root}' is not a directory.")
        return 1
    service = open_service(args)
    if service is None:
        return 1

    print("\nReading the library...")
    try:
        plan = service.plan_download(root, force=args.force)
    except DeviceUnreachable as e:
        print(f"The device went offline: {e}")
        return 1
    pending = plan.pending
    print(f"{len(plan.items)} document(s) in {len(plan.folders)} folder(s); "
          f"{len(pending)} to download ({fmt_size(sum(i.document.size for i in pending))}).")

    if args.dry_run:
        for item in pending:
            print(f"  /{item.path} ({fmt_size(item.document.size)})")
        print_extra(plan)
        print("\nDry-run complete; nothing was changed.")
        return 0

    for folder in [""] + plan.folders:
        os.makedirs(os.path.join(root, *folder.split("/")), exist_ok=True)

    start = time.time()
    stopped = False
    try:
        for idx, item in enumerate(pending, 1):
            prefix = f"  [{idx}/{len(pending)}] {item.path.rsplit('/', 1)[-1][:40]:<40}"
            service.download_item(item, root, lambda done, total, prefix=prefix: progress_bar(done, total, prefix))
            print("  ok" if item.status == "ok" else f"\n  failed: /{item.path}: {item.error}")
            if item.unreachable:
                stopped = True
                print("\nStopping: the device stayed offline. Re-run to resume.")
                break
    except KeyboardInterrupt:
        stopped = True
        print("\nInterrupted. Re-run to resume.")

    done = [i for i in plan.items if i.status == "ok"]
    failed = [i for i in plan.items if i.status == "failed"]
    unchanged = sum(1 for i in plan.items if i.status == "exists")
    print(f"\nDownloaded: {len(done)}   Unchanged: {unchanged}   Failed: {len(failed)}")
    print(f"Data:       {fmt_size(sum(i.document.size for i in done))} in {time.time() - start:.0f}s")
    for item in failed:
        print(f"  failed: /{item.path}: {item.error}")

    print_extra(plan)
    if args.delete and (plan.extra or plan.extra_folders):
        if failed or stopped or not plan.complete:
            print("Nothing was deleted: the library was not copied completely.")
            return 1
        if args.yes or confirm("Delete these documents, and these folders if nothing else is in them?"):
            service.delete_extra(plan, root)
            print("Deleted.")
    return 1 if failed or stopped else 0
