"""Helpers shared by the command-line subcommands."""

import argparse
import os
import sys

from ..core import LibraryService, fmt_size
from ..device import BooxDropClient, discover


def add_device_arguments(ap: argparse.ArgumentParser, wait_help="seconds to wait for a sleeping device (default: 120)"):
    ap.add_argument("--url", default=os.environ.get("BOOX_URL"),
                    help="BOOX Drop base URL, e.g. http://192.168.1.50:8085 (default: $BOOX_URL, "
                         "otherwise the local network is scanned)")
    ap.add_argument("--wait", type=int, default=120, help=wait_help)
    ap.add_argument("-v", "--verbose", action="store_true")


def connect(url, wait_seconds, verbose=False):
    """Return a connected client, or None after printing what went wrong."""
    if not url:
        print("Searching the local network for BOOX Drop...", end=" ", flush=True)
        url = discover()
        if not url:
            print("not found.\nOpen BOOX Drop on the device and pass its address with --url http://<ip>:8085")
            return None
        print(url)
    client = BooxDropClient(url, verbose=verbose, wait_seconds=wait_seconds)
    print("Connecting to BOOX device...", end=" ", flush=True)
    if not client.tcp_alive() and not client.wait_for_device():
        print(f"\nCannot reach {url}.\n"
              " - Wake the BOOX (tap the screen) and keep the BOOX Drop screen open.\n"
              " - Confirm the IP shown on the BOOX matches --url.\n"
              " - Computer and BOOX must be on the same Wi-Fi; disable VPN/TUN LAN capture if any.")
        return None
    try:
        if not client.ping():
            print("unexpected response from /api/ping; is this a BOOX Drop URL?")
            return None
    except Exception as e:
        print(f"failed: {e}")
        return None
    info = client.device_info()
    print(f"OK ({info.get('model', 'BOOX')}, {info.get('storageUsed', '?')} / {info.get('storageTotal', '?')} used)")
    return client


def open_service(args):
    client = connect(args.url, args.wait, args.verbose)
    return LibraryService(client) if client else None


def progress_bar(current, total, prefix, width=30):
    pct = 1.0 if total <= 0 else min(1.0, current / total)
    filled = int(width * pct)
    bar = ("=" * filled + (">" if filled < width else "")).ljust(width)
    sys.stdout.write(f"\r{prefix} [{bar}] {pct * 100:5.1f}% ({fmt_size(current)}/{fmt_size(total)})")
    sys.stdout.flush()


def confirm(question):
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False
