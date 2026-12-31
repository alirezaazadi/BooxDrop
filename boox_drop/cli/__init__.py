"""The `booxdrop` command. One module per subcommand (sync, download, ls, rm; web lives in the
web package), each exposing add_arguments(parser) and run(args); console holds what
they share."""

from .main import COMMANDS, build_parser, main

__all__ = ["COMMANDS", "build_parser", "main"]
