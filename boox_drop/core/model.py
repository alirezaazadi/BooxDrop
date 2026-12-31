"""Data model shared by the planner, the service layer and the interfaces."""

from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional


@dataclass
class Folder:
    """A folder in the device library."""

    id: str
    name: str
    parent_id: Optional[str]
    path: str
    doc_count: int = 0  # documents directly inside
    raw: dict = field(default_factory=dict, repr=False, compare=False)  # as sent by the device; delete needs it

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "parent_id": self.parent_id, "path": self.path,
                "doc_count": self.doc_count}


@dataclass
class Document:
    """A document in the device library. `location` is the flat storage path."""

    name: str
    location: str
    folder_id: Optional[str]
    size: int = 0

    def public(self) -> dict:
        return asdict(self)


@dataclass
class Removal:
    """Outcome of a delete: how much went, and whether anything is left."""

    folders: int = 0
    documents: int = 0
    complete: bool = True

    def public(self) -> dict:
        return asdict(self)


@dataclass
class Download:
    document: Document
    path: str
    id: str = ""
    status: str = "pending"
    error: Optional[str] = None
    unreachable: bool = False


@dataclass
class DownloadPlan:
    folders: List[str]
    items: List[Download]
    extra: List[str]
    extra_folders: List[str]
    complete: bool

    @property
    def pending(self) -> List[Download]:
        return [i for i in self.items if i.status == "pending"]


@dataclass
class Dropped:
    """A local file that will not be uploaded, with the reason."""

    path: str
    reason: str


@dataclass
class Item:
    """One planned upload: a document file or an unpacked EPUB directory."""

    kind: str  # "file" | "epub_dir"
    path: str  # local path relative to the dropped root, "/"-separated
    local_name: str
    name: str  # device-safe upload name
    size: int
    folder: str = ""  # device folder path, "" for the root
    members: List[str] = field(default_factory=list)  # files of an epub_dir
    dup_of: Optional[str] = None  # original name when renamed for uniqueness
    status: str = "pending"  # pending | exists | ok | failed
    id: str = ""
    error: Optional[str] = None
    bytes: int = 0
    seconds: float = 0.0
    unreachable: bool = False

    def public(self) -> dict:
        return asdict(self)


@dataclass
class Plan:
    """What an upload will do, before and after matching it against the device."""

    folders: List[str]  # device folder paths in tree order (parents first)
    items: List[Item]  # ordered by folder, then name
    dropped: List[Dropped] = field(default_factory=list)
    existing_folders: Dict[str, str] = field(default_factory=dict)  # path -> device id, set by resolve()

    @property
    def pending(self) -> List[Item]:
        return [i for i in self.items if i.status == "pending"]

    def items_in(self, folder: str) -> List[Item]:
        return [i for i in self.items if i.folder == folder]

    def public(self) -> dict:
        return {
            "folders": self.folders,
            "folders_existing": sorted(self.existing_folders),
            "items": [i.public() for i in self.items],
            "dropped": [asdict(d) for d in self.dropped],
        }
