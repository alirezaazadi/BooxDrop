import argparse
import sys

from .. import __version__
from ..web import server as web
from . import download, ls, rm, sync

COMMANDS = {
    "web": (web, "open the web panel: drag-and-drop upload, browse and delete"),
    "sync": (sync, "mirror a local directory into the device library"),
    "download": (download, "copy the device library into a local directory"),
    "ls": (ls, "show the device library"),
    "rm": (rm, "delete folders (recursively) or documents from the device"),
}


def build_parser():
    ap = argparse.ArgumentParser(prog="booxdrop",
                                 description="Manage the library of an Onyx BOOX e-reader over BOOX Drop.")
    ap.add_argument("--version", action="version", version=f"booxdrop {__version__}")
    sub = ap.add_subparsers(dest="command", metavar="command")
    sub.required = True
    for name, (module, help_text) in COMMANDS.items():
        p = sub.add_parser(name, help=help_text, description=module.__doc__)
        module.add_arguments(p)
        p.set_defaults(run=module.run)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
