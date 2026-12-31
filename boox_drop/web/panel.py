"""Upload sessions and library operations behind the panel's routes. No HTTP here:
the server hands in parsed requests and sends back what these methods return."""

import atexit
import os
import posixpath
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Union

from ..core import Download, DownloadPlan, Item, LibraryService, Plan, fmt_size, plan_entries
from ..device import BooxDropClient, discover


class NoDevice(Exception):
    pass


@dataclass
class Session:
    """One upload or download: its plan, the files staged for it, and the running log."""

    id: str
    plan: Union[Plan, DownloadPlan]
    staging: str
    force: bool = False
    archive_name: str = ""
    state: str = "planned"  # planned | running | done
    created: float = field(default_factory=time.time)
    started: Optional[float] = None
    finished: Optional[float] = None
    allowed: Set[str] = field(default_factory=set)  # local paths the browser may stage
    folder_ids: Dict[str, Optional[str]] = field(default_factory=dict)
    folders_created: int = 0
    folders_merged: int = 0
    log: List[str] = field(default_factory=list)
    current: Optional[dict] = None
    waiting: Optional[dict] = None

    @property
    def archive(self) -> str:
        return os.path.join(self.staging, "library.zip")

    def item(self, item_id) -> Union[Item, Download, None]:
        return next((i for i in self.plan.items if i.id == item_id), None)

    def note(self, msg):
        self.log.append(f"{time.strftime('%H:%M:%S')}  {msg}")


class Panel:
    def __init__(self, device_url=None, wait_seconds=120):
        self.wait_seconds = wait_seconds
        self.client = None
        self.service = None
        self.probe = None   # status checks only; never waits for the device
        self.sessions: Dict[str, Session] = {}
        self.active: Optional[Session] = None
        self.lock = threading.Lock()
        self._status_cache = (0, None)
        self.searching = False
        if device_url:
            self.attach(device_url)
        else:
            self.searching = True
            threading.Thread(target=self._discover_loop, daemon=True).start()
        atexit.register(self.cleanup_all)

    def attach(self, url):
        client = BooxDropClient(url, wait_seconds=self.wait_seconds)
        client.on_log = self._client_log
        client.on_status = self._client_status
        self.probe = BooxDropClient(url)
        self.client = client
        self.service = LibraryService(client)

    def _discover_loop(self):
        while self.client is None:
            url = discover()
            if url:
                self.attach(url)
                print(f"Found BOOX Drop at {url}")
                break
            time.sleep(5)
        self.searching = False

    def _require_service(self) -> LibraryService:
        if self.service is None:
            raise NoDevice("no BOOX Drop device found yet")
        return self.service

    def _client_log(self, msg):
        if self.active:
            self.active.note(f"[debug] {msg}")

    def _client_status(self, state, seconds_left):
        s = self.active
        if not s:
            return
        s.waiting = {"state": state, "seconds_left": round(seconds_left)}
        if state == "waiting":
            s.note(f"Device not reachable; waiting up to {int(seconds_left)}s for it to wake up")
        elif state == "reconnected":
            s.note("Device reconnected")
        elif state == "gave_up":
            s.note("Device did not come back in time")

    def device_status(self):
        if self.probe is None:
            return {"url": None, "connected": False, "searching": self.searching, "device": {}}
        now = time.time()
        ts, cached = self._status_cache
        if cached and now - ts < 1.5:
            return cached
        st = {"url": self.probe.base_url, "connected": False, "searching": False, "device": {}}
        if self.probe.tcp_alive(timeout=1.5):
            try:
                st["device"] = self.probe.device_info(attempts=1)
                st["connected"] = bool(st["device"])
            except Exception as e:
                st["error"] = str(e)
        self._status_cache = (now, st)
        return st

    def build_plan(self, entries, force=False):
        service = self._require_service()
        plan = service.resolve(plan_entries(entries), force)
        allowed = set()
        for i, it in enumerate(plan.items):
            it.id = str(i)
            if it.status == "pending":
                allowed.update(it.members if it.kind == "epub_dir" else [it.path])

        s = self._open_session(plan, force=force, allowed=allowed)
        s.note(f"Plan: {len(plan.folders)} folder(s), {len(plan.items)} document(s), "
               f"{sum(1 for i in plan.items if i.status == 'exists')} already on device, "
               f"{len(plan.dropped)} file(s) left out")
        for it in plan.items:
            if it.name != it.local_name:
                why = "duplicate name" if it.dup_of else "characters the device rejects"
                s.note(f"Rename ({why}): /{it.folder}/{it.local_name} -> {it.name}")
        return self.public_plan(s)

    def _open_session(self, plan, **options) -> Session:
        with self.lock:
            for old in list(self.sessions.values()):
                if old.state != "running":
                    self._cleanup(old)
            s = Session(uuid.uuid4().hex[:12], plan, staging=tempfile.mkdtemp(prefix="boox_web_"), **options)
            self.sessions[s.id] = s
        return s

    @staticmethod
    def public_plan(s: Session):
        return {"session": s.id, "force": s.force, **s.plan.public()}

    def start(self, s: Session):
        service = self._require_service()
        s.state = "running"
        s.started = time.time()
        self.active = s

        def on_folder(path, created):
            if created:
                s.folders_created += 1
                s.note(f"Folder /{path}: created")
            else:
                s.folders_merged += 1
                s.note(f"Folder /{path}: exists, merging")

        s.note("Creating folders on the device")
        s.folder_ids = service.ensure_folders(s.plan, on_folder)
        s.waiting = None
        return {"created": s.folders_created, "merged": s.folders_merged}

    def stage(self, s: Session, path, rfile, length):
        path = posixpath.normpath(path.replace("\\", "/")).strip("/")
        if path not in s.allowed:
            while length > 0:  # drain so the client gets a clean 400
                length -= len(rfile.read(min(1 << 20, length)) or b"\0")
            raise ValueError(f"'{path}' is not part of this upload plan")
        dest = os.path.join(s.staging, *path.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        remaining = length
        with open(dest, "wb") as out:
            while remaining > 0:
                chunk = rfile.read(min(1 << 20, remaining))
                if not chunk:
                    break
                out.write(chunk)
                remaining -= len(chunk)
        if remaining:
            os.remove(dest)
            raise ValueError(f"incomplete upload for '{path}'")

    def upload(self, s: Session, item_id):
        service = self._require_service()
        it = s.item(item_id)
        if not it:
            raise ValueError("unknown item")
        if it.status != "pending":
            return it.public()
        staged = os.path.join(s.staging, *it.path.split("/"))
        label = f"/{it.folder}/{it.name}" if it.folder else f"/{it.name}"
        s.waiting = None
        try:
            if it.kind == "epub_dir":
                missing = [m for m in it.members if not os.path.isfile(os.path.join(s.staging, *m.split("/")))]
                if missing:
                    raise RuntimeError(f"{len(missing)} file(s) of the EPUB folder were not received")
            elif not os.path.isfile(staged):
                raise RuntimeError("file was not received")

            def on_progress(phase, done, total):
                s.current = {"id": it.id, "name": it.name, "phase": phase, "sent": done, "total": total}

            service.upload_item(it, staged, s.folder_ids.get(it.folder), on_progress, workdir=s.staging)
            if it.status == "ok":
                s.note(f"Uploaded {label} ({fmt_size(it.bytes)}, {fmt_size(it.bytes / max(it.seconds, 0.01))}/s)")
            elif it.unreachable:
                s.note(f"FAILED {label}: device unreachable ({it.error})")
            else:
                s.note(f"FAILED {label}: {it.error}")
        except Exception as e:
            it.status, it.error = "failed", str(e)
            s.note(f"FAILED {label}: {e}")
        finally:
            s.current = None
            if os.path.isdir(staged):
                shutil.rmtree(staged, ignore_errors=True)
            elif os.path.isfile(staged):
                os.remove(staged)
        return it.public()

    def progress(self, s: Session, since):
        return {"state": s.state, "current": s.current, "waiting": s.waiting,
                "log": s.log[since:], "next": len(s.log)}

    def finish(self, s: Session):
        if isinstance(s.plan, DownloadPlan):
            return self.finish_download(s)
        if s.state != "done":
            s.state = "done"
            s.finished = time.time()
            if self.active is s:
                self.active = None
            s.note("Session finished")
        self._cleanup(s)
        return self.report(s)

    def report(self, s: Session):
        items = s.plan.items
        ok = [i for i in items if i.status == "ok"]
        failed = [i for i in items if i.status == "failed"]
        started = s.started or s.created
        finished = s.finished or time.time()
        return {
            "uploaded": len(ok), "bytes": sum(i.bytes for i in ok),
            "skipped": sum(1 for i in items if i.status == "exists"),
            "not_attempted": sum(1 for i in items if i.status == "pending"),
            "failed": [i.public() for i in failed],
            "dropped": s.plan.public()["dropped"],
            "renamed": [{"folder": i.folder, "from": i.local_name, "to": i.name,
                         "reason": "duplicate name" if i.dup_of else "invalid characters"}
                        for i in items if i.name != i.local_name],
            "skipped_items": [i.public() for i in items if i.status == "exists"],
            "folders_created": s.folders_created, "folders_merged": s.folders_merged,
            "folders_total": len(s.plan.folders), "seconds": round(finished - started, 1),
            "log": s.log, "stopped_early": any(i.status == "pending" for i in items),
        }

    def build_download(self, folder=None):
        service = self._require_service()
        for old in list(self.sessions.values()):
            if isinstance(old.plan, DownloadPlan) and not old.current:
                self.discard(old)
        with tempfile.TemporaryDirectory(prefix="boox_web_") as empty:
            plan = service.plan_download(empty, within=folder)
        for i, it in enumerate(plan.items):
            it.id = str(i)
        sizes = [it.document.size for it in plan.pending]
        needed = sum(sizes) + max(sizes, default=0)
        free = shutil.disk_usage(tempfile.gettempdir()).free
        if needed > free:
            raise ValueError(f"the computer running the panel needs {fmt_size(needed)} of free space "
                             f"for this download and has {fmt_size(free)}")
        s = self._open_session(plan, archive_name=f"{posixpath.basename(folder or '') or 'boox-library'}.zip")
        with zipfile.ZipFile(s.archive, "w") as zf:
            for path in plan.folders:
                zf.writestr(path + "/", b"")
        s.state, s.started, self.active = "running", time.time(), s
        s.note(f"Download: {len(plan.folders)} folder(s), {len(plan.items)} document(s), {fmt_size(sum(sizes))}")
        return {"session": s.id, "folders": plan.folders, "items": [self._public_download(i) for i in plan.items]}

    @staticmethod
    def _public_download(it: Download):
        folder, name = posixpath.split(it.path)
        return {"id": it.id, "folder": folder, "name": name, "size": it.document.size, "status": it.status,
                "error": it.error, "unreachable": it.unreachable}

    def fetch(self, s: Session, item_id):
        service = self._require_service()
        it = s.item(item_id)
        if not isinstance(it, Download):
            raise ValueError("unknown item")
        if it.status != "pending":
            return self._public_download(it)
        s.waiting = None
        name = posixpath.basename(it.path)
        root = os.path.join(s.staging, "files")
        staged = os.path.join(root, *it.path.split("/"))

        def on_progress(done, total):
            s.current = {"id": it.id, "name": name, "phase": "downloading", "sent": done, "total": total}

        on_progress(0, it.document.size)
        try:
            service.download_item(it, root, on_progress)
            if it.status == "ok":
                with zipfile.ZipFile(s.archive, "a") as zf:
                    zf.write(staged, it.path)
        except Exception as e:
            it.status, it.error = "failed", str(e)
        finally:
            s.current = None
            shutil.rmtree(root, ignore_errors=True)
        s.note(f"Downloaded /{it.path} ({fmt_size(it.document.size)})" if it.status == "ok"
               else f"FAILED /{it.path}: {it.error}")
        return self._public_download(it)

    def finish_download(self, s: Session):
        if s.state != "done":
            s.state, s.finished = "done", time.time()
            if self.active is s:
                self.active = None
            s.note("Session finished")
        items = s.plan.items
        ok = [i for i in items if i.status == "ok"]
        waiting = sum(1 for i in items if i.status == "pending")
        return {"downloaded": len(ok), "bytes": sum(i.document.size for i in ok), "not_attempted": waiting,
                "failed": [self._public_download(i) for i in items if i.status == "failed"],
                "folders_total": len(s.plan.folders), "seconds": round(s.finished - s.started, 1),
                "log": s.log, "stopped_early": waiting > 0}

    def discard(self, s: Session):
        s.state = "done"
        if self.active is s:
            self.active = None
        self._cleanup(s)

    def _cleanup(self, s: Session):
        shutil.rmtree(s.staging, ignore_errors=True)
        if s.state != "running":
            self.sessions.pop(s.id, None)

    def cleanup_all(self):
        for s in list(self.sessions.values()):
            shutil.rmtree(s.staging, ignore_errors=True)

    # -- library browsing and deletion --------------------------------------------

    def library(self):
        service = self._require_service()
        folders = service.folders()
        return {"folders": [f.public() for f in folders.values()], "root_count": service.root_count,
                "documents": service.root_count + sum(f.doc_count for f in folders.values())}

    def library_documents(self, folder_id):
        return [d.public() for d in self._require_service().documents(folder_id or None)]

    def library_delete(self, body):
        service = self._require_service()
        folders = service.folders()
        if body.get("folder") is not None:
            path = str(body["folder"]).strip("/")
            if path not in folders:
                raise KeyError(f"no folder '/{path}' on the device")
            result = service.delete_folder(folders[path])
            return {"kind": "folder", "path": path, **result.public()}
        if body.get("document") is not None:
            path = str(body["document"]).strip("/")
            doc = service.find_document(path, folders)
            if doc is None:
                raise KeyError(f"no document '/{path}' on the device")
            ok = service.delete_document(doc)
            return {"kind": "document", "path": path, "folders": 0, "documents": int(ok), "complete": ok}
        raise ValueError("say what to delete: {\"folder\": path} or {\"document\": path}")
