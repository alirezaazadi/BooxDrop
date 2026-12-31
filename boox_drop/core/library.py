"""Operations on the device library, composed from the API layer. This is what the
CLI, the web panel and any future interface share; it knows the device's quirks
(flat storage, asynchronous deletes) so callers do not have to."""

import os
import posixpath
import shutil
import tempfile
import time
from typing import Callable, Dict, List, Optional

from ..device import BooxDropClient, DeviceUnreachable
from .model import Document, Download, DownloadPlan, Folder, Item, Plan, Removal
from .planner import device_safe_name, local_safe_name, package_epub_dir, path_key, scan_local

Progress = Callable[[str, int, int], None]  # (phase, done, total); phase is "zipping" | "uploading"


class LibraryService:
    def __init__(self, client: BooxDropClient):
        self.client = client
        self.root_count = 0  # documents at the library root, as of the last folders() call

    # -- reading ------------------------------------------------------------------

    def folders(self) -> Dict[str, Folder]:
        """Every folder on the device, keyed by path ("Books/Rust"), in tree order. Always fresh."""
        out: Dict[str, Folder] = {}

        def walk(node, parent_id, prefix):
            for child in node.get("children", []):
                lib = child.get("library") or {}
                fid = lib.get("idString")
                if not fid:
                    continue
                name = lib.get("name") or f"?{fid[:6]}"
                path = prefix + name
                out[path] = Folder(fid, name, parent_id, path, int(child.get("bookCount") or 0), lib)
                walk(child, fid, path + "/")

        tree = self.client.library_tree()
        self.root_count = int(tree.get("bookCount") or 0)
        walk(tree, None, "")
        return out

    def documents(self, folder_id: Optional[str] = None) -> List[Document]:
        """Documents directly inside a folder (None = library root)."""
        docs: List[Document] = []
        offset = 0
        while True:
            page = self.client.library_page(folder_id, offset)
            books = page.get("visibleBookList", [])
            libs = page.get("visibleLibraryList", [])
            for b in books:
                meta = b.get("metadata") or {}
                name = b.get("name") or meta.get("name")
                if name:
                    docs.append(Document(name, meta.get("_id") or meta.get("location") or "", folder_id,
                                         int(meta.get("size") or 0)))
            offset += len(books) + len(libs)
            total = page.get("bookCount", 0) + page.get("libraryCount", 0)
            if not (books or libs) or offset >= total:
                return docs

    @staticmethod
    def subtree(folder: Folder, folders: Dict[str, Folder]) -> List[Folder]:
        """The folder and everything below it, parents first."""
        prefix = folder.path + "/"
        return [f for f in folders.values() if f.path == folder.path or f.path.startswith(prefix)]

    def find_document(self, path: str, folders: Optional[Dict[str, Folder]] = None) -> Optional[Document]:
        """Look up a document by "Folder/Sub/name.pdf" (or "name.pdf" at the root)."""
        folder_path, _, name = path.strip("/").rpartition("/")
        folder_id = None
        if folder_path:
            folders = self.folders() if folders is None else folders
            if folder_path not in folders:
                return None
            folder_id = folders[folder_path].id
        return next((d for d in self.documents(folder_id) if d.name == name), None)

    # -- planning against the device -----------------------------------------------

    def resolve(self, plan: Plan, force: bool = False) -> Plan:
        """Match a plan against the device: record which folders already exist and, unless
        `force`, mark documents that are already there as "exists"."""
        device = self.folders()
        plan.existing_folders = {p: device[p].id for p in plan.folders if p in device}
        if force:
            return plan
        for rel in [""] + plan.folders:
            items = [i for i in plan.items_in(rel) if i.status == "pending"]
            if not items or (rel and rel not in plan.existing_folders):
                continue
            names = {d.name for d in self.documents(plan.existing_folders.get(rel))}
            for it in items:
                if it.name in names:
                    it.status = "exists"
        return plan

    # -- writing --------------------------------------------------------------------

    def ensure_folders(self, plan: Plan,
                       on_folder: Optional[Callable[[str, bool], None]] = None) -> Dict[str, Optional[str]]:
        """Create the plan's folders that are missing, parents first. Returns path -> device id
        ("" -> None for the root). on_folder(path, created) is called for every folder."""
        device = self.folders()
        ids: Dict[str, Optional[str]] = {"": None}
        for path in plan.folders:
            created = path not in device
            if created:
                parent_id = ids[posixpath.dirname(path)]
                lib = self.client.create_library(posixpath.basename(path), parent_id)
                device[path] = Folder(lib["idString"], lib.get("name", ""), parent_id, path, lib)
            ids[path] = device[path].id
            if on_folder:
                on_folder(path, created)
        plan.existing_folders = {p: device[p].id for p in plan.folders}
        return ids

    def upload_item(self, item: Item, src: str, folder_id: Optional[str],
                    on_progress: Optional[Progress] = None, workdir: Optional[str] = None) -> Item:
        """Upload one planned item and record the outcome on it. `src` is the local file, or
        the directory for an epub_dir (zipped first, in `workdir`). Never raises: check
        item.status and item.unreachable."""
        tmp = None
        t0 = time.time()
        try:
            if item.kind == "epub_dir":
                fd, tmp = tempfile.mkstemp(suffix=".epub", prefix="boox_", dir=workdir)
                os.close(fd)
                if on_progress:
                    on_progress("zipping", 0, item.size)
                package_epub_dir(src, tmp)
                src = tmp
            size = os.path.getsize(src)
            if on_progress:
                on_progress("uploading", 0, size)
            progress = (lambda sent, total: on_progress("uploading", sent, total)) if on_progress else None
            self.client.upload(src, item.name, folder_id, progress=progress)
            item.status, item.bytes, item.seconds = "ok", size, round(time.time() - t0, 2)
        except DeviceUnreachable as e:
            item.status, item.error, item.unreachable = "failed", str(e), True
        except Exception as e:
            item.status, item.error = "failed", str(e)
        finally:
            if tmp and os.path.exists(tmp):
                os.remove(tmp)
        return item

    def plan_download(self, root: str, force: bool = False, within: Optional[str] = None) -> DownloadPlan:
        device = self.folders()
        if within is not None and within not in device:
            raise KeyError(f"no folder '/{within}' on the device")
        wanted = list(device.values()) if within is None else self.subtree(device[within], device)
        counted = sum(f.doc_count for f in wanted) + (self.root_count if within is None else 0)
        folders: Dict[Optional[str], str] = {None: ""}
        for f in device.values():
            folders[f.id] = posixpath.join(folders[f.parent_id], local_safe_name(f.name))
        wanted_ids: List[Optional[str]] = [f.id for f in wanted]
        if within is None:
            wanted_ids.insert(0, None)
        documents = [(folders[folder_id], doc) for folder_id in wanted_ids
                     for doc in sorted(self.documents(folder_id), key=lambda d: d.name.lower())]
        exact_paths = {path_key(posixpath.join(folder, local_safe_name(doc.name))) for folder, doc in documents}

        scan = scan_local(root)
        synced_as = {path_key(posixpath.join(i.folder, i.name)): i.path for i in scan.items}
        items: List[Download] = []
        taken = set()
        for folder, doc in documents:
            path = posixpath.join(folder, local_safe_name(doc.name))
            renamed = synced_as.get(path_key(posixpath.join(folder, device_safe_name(doc.name))))
            if renamed and (path_key(renamed) == path_key(path) or path_key(renamed) not in exact_paths):
                path = renamed
            item = Download(doc, path)
            full = os.path.join(root, *path.split("/"))
            if path_key(path) in taken:
                item.status, item.error = "failed", "another document has the same folder and name"
            elif os.path.isdir(full) or (not force and os.path.isfile(full) and os.path.getsize(full) == doc.size):
                item.status = "exists"
            taken.add(path_key(path))
            items.append(item)

        known = {path_key(f) for f in folders.values()}
        return DownloadPlan(
            folders=[folders[f.id] for f in wanted], items=items,
            extra=[i.path for i in scan.items if path_key(i.path) not in taken],
            extra_folders=[f for f in reversed(scan.folders) if path_key(f) not in known],
            complete=bool(items) and len(items) >= counted)

    def download_item(self, item: Download, root: str,
                      on_progress: Optional[Callable[[int, int], None]] = None) -> Download:
        dest = os.path.join(root, *item.path.split("/"))
        partial = os.path.join(os.path.dirname(dest), ".booxdrop.part")
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(partial, "wb") as out:
                self.client.download(item.document.location, out, on_progress)
            os.replace(partial, dest)
            item.status = "ok"
        except DeviceUnreachable as e:
            item.status, item.error, item.unreachable = "failed", str(e), True
        except Exception as e:
            item.status, item.error = "failed", str(e)
        finally:
            if os.path.exists(partial):
                os.remove(partial)
        return item

    @staticmethod
    def delete_extra(plan: DownloadPlan, root: str):
        for path in plan.extra:
            full = os.path.join(root, *path.split("/"))
            if os.path.isdir(full):
                shutil.rmtree(full)
            else:
                os.remove(full)
        for path in plan.extra_folders:
            full = os.path.join(root, *path.split("/"))
            if os.path.isdir(full) and not os.listdir(full):
                os.rmdir(full)

    # -- deleting -------------------------------------------------------------------

    def delete_document(self, doc: Document) -> bool:
        return self.client.delete_storage(doc.location)

    def delete_folder(self, folder: Folder, wait: float = 20,
                      on_event: Optional[Callable[[str, str], None]] = None) -> Removal:
        """Delete a folder and everything below it. Documents go first, then folders from
        the deepest level up. The device deletes asynchronously and ignores a folder
        delete that arrives right after its children's, so each level is polled and the
        delete re-issued until the level is gone (or `wait` seconds pass). It can also answer
        HTTP 500 and leave the folder listed without a name, so folders are tracked by id.
        on_event(kind, path) reports "document" and "folder" deletions."""
        result = Removal()
        subtree = self.subtree(folder, self.folders())
        for f in subtree:
            for doc in self.documents(f.id):
                if self.delete_document(doc):
                    result.documents += 1
                if on_event:
                    on_event("document", f"{f.path}/{doc.name}")
        by_depth: Dict[int, List[Folder]] = {}
        for f in subtree:
            by_depth.setdefault(f.path.count("/"), []).append(f)
        for depth in sorted(by_depth, reverse=True):
            pending = by_depth[depth]
            if on_event:
                for f in pending:
                    on_event("folder", f.path)
            deadline = time.time() + wait
            while pending:
                poll = 3.0
                for f in pending:
                    try:
                        self.client.delete_library(f.raw)
                    except RuntimeError as e:
                        self.client.log(f"delete folder /{f.path} failed: {e}")
                        poll = 0.5
                pending = self._still_listed(pending, min(poll, max(0.5, deadline - time.time())))
                if pending and time.time() >= deadline:
                    break
        remaining = {f.id for f in self.folders().values()}
        result.folders = sum(1 for f in subtree if f.id not in remaining)
        result.complete = folder.id not in remaining
        return result

    def _still_listed(self, folders: List[Folder], seconds: float) -> List[Folder]:
        """Poll the tree for up to `seconds`; return the folders the device still lists."""
        deadline = time.time() + seconds
        while True:
            remaining = {f.id for f in self.folders().values()}
            left = [f for f in folders if f.id in remaining]
            if not left or time.time() >= deadline:
                return left
            time.sleep(0.5)
