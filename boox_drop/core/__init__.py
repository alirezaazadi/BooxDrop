"""The domain: what a library looks like and what can be done to it, independent of
any interface.

- model     dataclasses shared by everything above the device layer
- planner   pure rules: which local files are documents, folder mapping, safe names
- library   LibraryService: operations on the device library, built on the API layer
"""

from .library import LibraryService
from .model import Document, Download, DownloadPlan, Dropped, Folder, Item, Plan, Removal
from .planner import (
    SUPPORTED_EXTENSIONS,
    device_safe_name,
    drop_empty_folders,
    fmt_size,
    package_epub_dir,
    plan_entries,
    scan_local,
)

__all__ = ["SUPPORTED_EXTENSIONS", "Document", "Download", "DownloadPlan", "Dropped", "Folder", "Item",
           "LibraryService", "Plan", "Removal", "device_safe_name", "drop_empty_folders", "fmt_size",
           "package_epub_dir", "plan_entries", "scan_local"]
