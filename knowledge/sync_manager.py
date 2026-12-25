"""Local-first sync of the vault mirror to Google Drive, scoped to ONE folder (DRIVE_ROOT_FOLDER_ID).

The daemon is plain Python and cannot call MCP tools itself, so three transports implement the same small port:
- McpBridgeDrive: writes operation manifests to an outbox; an agent session that has the Drive MCP tools (mcp drive/*) executes them and
  writes acknowledgements back (see docs/DRIVE_BRIDGE.md). Operations name only create/update/move-to-archive, always under the root id.
- LocalFolderDrive: a folder on disk that something else syncs (for example Google Drive for desktop pointed at AI_Quant_Brain/).
- MockDrive: in-memory, for tests and the simulation.
No transport exposes a delete, and every path goes through the same sandbox check as the vault.

Conflict rule (content hashes, not clocks): if the remote file differs from both the local file and the hash we last synced, someone edited it
remotely. The remote version stays in place and is pulled into the mirror; our version is kept as a conflict copy under _archive/conflicts/.
"""
import abc
import json
import os
from pathlib import Path

from .drive_vault import SandboxViolation, clean_rel, sha256

MAX_ATTEMPTS = 5


class DriveOffline(Exception):
    """The transport cannot reach Drive right now; the queue stays intact and is retried later."""


class DriveSyncAdapter(abc.ABC):
    """Port for anything that can hold the vault remotely. Paths are vault-relative; implementations must refuse anything else."""
    confirms_immediately = True

    @abc.abstractmethod
    def stat(self, rel): ...                    # -> {"hash": sha256} or None when the file does not exist remotely

    @abc.abstractmethod
    def download(self, rel): ...                # -> bytes

    @abc.abstractmethod
    def upload(self, rel, data): ...            # create or update

    @abc.abstractmethod
    def move(self, rel, new_rel): ...           # soft-archive only: new_rel must be under _archive/

    def acknowledgements(self):
        return []


def _guard_move(rel, new_rel):
    rel, new_rel = clean_rel(rel), clean_rel(new_rel)
    if not new_rel.startswith("_archive/"):
        raise SandboxViolation("remote files may only be moved into _archive/")
    return rel, new_rel


class MockDrive(DriveSyncAdapter):
    def __init__(self, root_id="mock-root"):
        self.root_id, self.files, self.offline, self.ops = root_id, {}, False, []

    def _check(self, rel):
        if self.offline:
            raise DriveOffline("mock drive is offline")
        return clean_rel(rel)

    def stat(self, rel):
        rel = self._check(rel)
        return {"hash": sha256(self.files[rel])} if rel in self.files else None

    def download(self, rel):
        return self.files[self._check(rel)]

    def upload(self, rel, data):
        rel = self._check(rel)
        self.ops.append(("upload", rel))
        self.files[rel] = bytes(data)

    def move(self, rel, new_rel):
        self._check(rel)
        rel, new_rel = _guard_move(rel, new_rel)
        self.ops.append(("move", rel, new_rel))
        if rel in self.files:
            self.files[new_rel] = self.files.pop(rel)


class LocalFolderDrive(DriveSyncAdapter):
    def __init__(self, folder):
        self.root = Path(folder).resolve()

    def _path(self, rel):
        if not self.root.is_dir():
            raise DriveOffline(f"Drive folder {self.root} is not available")
        target = (self.root / clean_rel(rel)).resolve()
        if self.root not in target.parents:
            raise SandboxViolation(f"path escapes the Drive root: {rel!r}")
        return target

    def stat(self, rel):
        p = self._path(rel)
        return {"hash": sha256(p.read_bytes())} if p.is_file() else None

    def download(self, rel):
        return self._path(rel).read_bytes()

    def upload(self, rel, data):
        p = self._path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)

    def move(self, rel, new_rel):
        rel, new_rel = _guard_move(rel, new_rel)
        src, dest = self._path(rel), self._path(new_rel)
        if src.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            src.replace(dest)


class McpBridgeDrive(DriveSyncAdapter):
    """File bridge to an agent session holding the Drive MCP tools. Uploads are confirmed only when the agent acknowledges them."""
    confirms_immediately = False

    def __init__(self, bridge_dir, root_folder_id):
        if not root_folder_id:
            raise DriveOffline("DRIVE_ROOT_FOLDER_ID is not set")
        self.dir, self.root_id = Path(bridge_dir), root_folder_id
        for d in ("outbox", "inbox", "done"):
            (self.dir / d).mkdir(parents=True, exist_ok=True)

    def _remote_index(self):
        f = self.dir / "inbox" / "remote_index.json"            # {"rel/path": {"hash": sha256, "file_id": "..."}} written by the bridge agent
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _emit(self, op, rel, **extra):
        name = sha256(f"{op}|{rel}|{extra.get('sha256', extra.get('new_rel_path', ''))}")[:24]
        manifest = {"op": op, "root_folder_id": self.root_id, "rel_path": rel, "op_id": name, **extra}
        (self.dir / "outbox" / f"{name}.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        return name

    def stat(self, rel):
        return self._remote_index().get(clean_rel(rel))

    def download(self, rel):
        f = self.dir / "inbox" / "files" / clean_rel(rel)
        if not f.is_file():
            raise DriveOffline(f"remote copy of {rel} has not been delivered by the bridge agent yet")
        return f.read_bytes()

    def upload(self, rel, data):
        rel = clean_rel(rel)
        payload = self.dir / "outbox" / "payload" / sha256(data)
        payload.parent.mkdir(parents=True, exist_ok=True)
        payload.write_bytes(data)
        known = self._remote_index().get(rel) or {}
        self._emit("update_file" if known.get("file_id") else "create_file", rel, sha256=sha256(data), payload=str(payload), file_id=known.get("file_id"))

    def move(self, rel, new_rel):
        rel, new_rel = _guard_move(rel, new_rel)
        self._emit("move_to_archive", rel, new_rel_path=new_rel)

    def acknowledgements(self):
        """Yield {"rel_path", "sha256", "ok", "error"} from inbox/ack_*.json, moving each processed ack file to done/."""
        out = []
        for f in sorted((self.dir / "inbox").glob("ack_*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                out += data if isinstance(data, list) else [data]
            except (OSError, ValueError):
                continue
            os.replace(f, self.dir / "done" / f.name)
        return out


def transport_from_env(cfg, env=None):
    """Pick the transport from .env. Returns None when Drive is not configured: the vault then simply stays local with its queue growing."""
    env = os.environ if env is None else env
    mode = (env.get("DRIVE_SYNC_MODE") or "").lower()
    if mode == "local_folder" and env.get("DRIVE_LOCAL_FOLDER"):
        return LocalFolderDrive(env["DRIVE_LOCAL_FOLDER"])
    if mode == "mcp_bridge" and env.get("DRIVE_ROOT_FOLDER_ID"):
        return McpBridgeDrive(Path(cfg["resolved"]["state_db"]).parent / "drive_bridge", env["DRIVE_ROOT_FOLDER_ID"])
    return None


class SyncManager:
    def __init__(self, vault, store, transport=None, clock=None):
        self.vault, self.store, self.transport = vault, store, transport
        self.clock = clock or vault.clock

    def enqueue(self, rel, content_hash, op="UPSERT"):
        """Idempotent: the same (path, hash, op) is queued once however often it is reported."""
        self.store.con.execute("INSERT OR IGNORE INTO pending_sync_queue (rel_path, content_hash, op, enqueued_at) VALUES (?,?,?,?)", (clean_rel(rel), content_hash, op, self.clock().isoformat()))

    def pending(self):
        return self.store.con.execute("SELECT count(*) FROM pending_sync_queue WHERE status IN ('PENDING', 'SENT')").fetchone()[0]

    def _done(self, item_id, status, error=None):
        self.store.con.execute("UPDATE pending_sync_queue SET status=?, synced_at=?, last_error=? WHERE id=?", (status, self.clock().isoformat(), error, item_id))

    def _remember(self, rel, content_hash):
        self.store.con.execute("INSERT INTO sync_state VALUES (?,?,?) ON CONFLICT(rel_path) DO UPDATE SET synced_hash=excluded.synced_hash, synced_at=excluded.synced_at", (rel, content_hash, self.clock().isoformat()))

    def _last_synced(self, rel):
        r = self.store.con.execute("SELECT synced_hash FROM sync_state WHERE rel_path=?", (rel,)).fetchone()
        return r[0] if r else None

    def sync(self, limit=500):
        """Drain the queue. Safe to call any time: offline leaves everything queued, a re-run never duplicates work."""
        out = {"synced": 0, "sent": 0, "conflicts": [], "failed": 0, "superseded": 0, "offline": False, "configured": self.transport is not None}
        if self.transport is None:
            return out | {"pending": self.pending()}
        for ack in self.transport.acknowledgements():
            row = self.store.con.execute("SELECT id FROM pending_sync_queue WHERE rel_path=? AND content_hash=? AND status='SENT'", (ack.get("rel_path"), ack.get("sha256"))).fetchone()
            if row and ack.get("ok"):
                self._done(row[0], "SYNCED")
                self._remember(ack["rel_path"], ack["sha256"])
                out["synced"] += 1
            elif row:
                self.store.con.execute("UPDATE pending_sync_queue SET status='PENDING', attempts=attempts+1, last_error=? WHERE id=?", (str(ack.get("error"))[:500], row[0]))
        for item in self.store.con.execute("SELECT * FROM pending_sync_queue WHERE status='PENDING' ORDER BY id LIMIT ?", (limit,)).fetchall():
            rel = item["rel_path"]
            try:
                if item["op"] == "ARCHIVE":
                    archived = next((r for r in self.vault.list("_archive", "*", include_archive=True) if r.endswith("/" + rel)), None)
                    if archived and self.transport.stat(rel):
                        self.transport.move(rel, archived)
                    self._done(item["id"], "SYNCED")
                    continue
                local = self.vault.hash(rel)
                if local != item["content_hash"]:                 # the file changed again (a newer queue row covers it) or was archived
                    self._done(item["id"], "SUPERSEDED")
                    out["superseded"] += 1
                    continue
                remote, last = self.transport.stat(rel), self._last_synced(rel)
                if remote and remote["hash"] == local:
                    pass                                          # already there: nothing to send
                elif remote is None or remote["hash"] == last:
                    self.transport.upload(rel, self.vault.read_bytes(rel))
                    if not self.transport.confirms_immediately:
                        self.store.con.execute("UPDATE pending_sync_queue SET status='SENT' WHERE id=?", (item["id"],))
                        out["sent"] += 1
                        continue
                else:                                             # remote was edited by someone else: keep theirs, park ours
                    theirs = self.transport.download(rel)
                    copy = f"_archive/conflicts/{self.clock():%Y%m%d_%H%M%S}/{rel}"
                    self.vault.write_bytes(copy, self.vault.read_bytes(rel), sync=False)
                    self.transport.upload(copy, self.vault.read_bytes(copy))
                    self.vault.path(rel).write_bytes(theirs)
                    self._remember(rel, sha256(theirs))
                    self._done(item["id"], "CONFLICT", f"remote edit kept; local version saved as {copy}")
                    out["conflicts"].append({"rel_path": rel, "conflict_copy": copy})
                    continue
                self._done(item["id"], "SYNCED")
                self._remember(rel, local)
                out["synced"] += 1
            except DriveOffline as e:
                out["offline"], out["offline_reason"] = True, str(e)
                break
            except SandboxViolation:
                raise
            except Exception as e:                                # one bad file never blocks the rest of the queue
                attempts = item["attempts"] + 1
                self.store.con.execute("UPDATE pending_sync_queue SET attempts=?, last_error=?, status=? WHERE id=?",
                                       (attempts, f"{type(e).__name__}: {e}"[:500], "FAILED" if attempts >= MAX_ATTEMPTS else "PENDING", item["id"]))
                out["failed"] += 1
        return out | {"pending": self.pending()}
