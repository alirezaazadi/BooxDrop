"""Library manager for Onyx BOOX e-readers, over the BOOX Drop HTTP API: folder
upload and sync, browsing, recursive delete.

Packages, bottom up; each one depends only on those below it:

- device   the API layer: HTTP transport, one method per BOOX Drop endpoint, discovery
- core     the domain: data model, planning rules, LibraryService
- web      the panel: HTTP server and the browser UI
- cli      the `booxdrop` command and its subcommands
"""

__version__ = "1.0.0"
