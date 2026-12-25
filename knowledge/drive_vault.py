"""The knowledge vault: a local mirror of the Drive folder AI_Quant_Brain/ with a hard sandbox.

Guarantees enforced here, not by convention:
- every path resolves inside the vault root (absolute paths, drive letters, `..` and symlink escapes are refused);
- there is no delete operation at all: a file leaves its place only by being moved into _archive/;
- overwriting a file first archives the previous version; files under _archive/ are immutable; lessons_learned.md is append-only.
"""
import datetime as dt
import hashlib
import re
from pathlib import Path, PurePosixPath

import yaml

ROOT_NAME = "AI_Quant_Brain"
SECTIONS = ("macro", "sectors", "tickers", "general_news")
TREE = ["00_Inbox_Raw_News", *(f"01_Distilled_Research/{s}" for s in SECTIONS), "02_Playbook_Memory", "03_Weekly_Reviews", "04_Escalation_Handoffs", "_archive", "_archive/conflicts"]
APPEND_ONLY = ("02_Playbook_Memory/lessons_learned.md",)
CARD_FIELDS = ("id", "date", "source", "entities", "tickers", "sentiment", "confidence", "horizon", "expiry_date", "content_hash")


class SandboxViolation(PermissionError):
    """An operation tried to touch something outside the vault, or to destroy vault content."""


def sha256(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def clean_rel(rel):
    """Normalise a vault-relative path or raise. The same check guards the local mirror and every Drive transport."""
    s = str(rel).replace("\\", "/")
    p = PurePosixPath(s)
    if not s or s.startswith("/") or re.match(r"^[A-Za-z]:", s) or any(part in ("..", ".", "") for part in s.split("/")) or "\x00" in s:
        raise SandboxViolation(f"path escapes the vault sandbox: {rel!r}")
    return str(p)


class Vault:
    def __init__(self, mirror_root, on_change=None, clock=None):
        """on_change(rel_path, content_hash, op): called after every write or archive so the sync queue learns about it."""
        self.root = Path(mirror_root).resolve()
        self.on_change, self.clock = on_change, clock or (lambda: dt.datetime.now().replace(microsecond=0))
        self.ensure_tree()

    def ensure_tree(self):
        for d in TREE:
            (self.root / d).mkdir(parents=True, exist_ok=True)

    # ---- sandbox
    def path(self, rel):
        target = (self.root / clean_rel(rel)).resolve()
        if target != self.root and self.root not in target.parents:
            raise SandboxViolation(f"path escapes the vault sandbox: {rel!r}")
        return target

    # ---- reads
    def exists(self, rel):
        return self.path(rel).is_file()

    def read_text(self, rel):
        return self.path(rel).read_text(encoding="utf-8")

    def read_bytes(self, rel):
        return self.path(rel).read_bytes()

    def hash(self, rel):
        return sha256(self.read_bytes(rel)) if self.exists(rel) else None

    def list(self, rel_dir="", pattern="*", include_archive=False):
        base = self.path(rel_dir) if rel_dir else self.root
        out = [p.relative_to(self.root).as_posix() for p in base.rglob(pattern) if p.is_file()]
        return sorted(r for r in out if include_archive or not r.startswith("_archive/"))

    # ---- writes (never destructive)
    def _stamp(self):
        return self.clock().strftime("%Y%m%d_%H%M%S")

    def _archive_copy(self, rel, folder="versions"):
        src = self.path(rel)
        base = f"_archive/{folder}/{self._stamp()}"
        dest, n = f"{base}/{rel}", 1
        while self.path(dest).exists():                       # two versions archived within one second keep both
            n += 1
            dest = f"{base}_{n}/{rel}"
        self.path(dest).parent.mkdir(parents=True, exist_ok=True)
        self.path(dest).write_bytes(src.read_bytes())
        return dest

    def write_bytes(self, rel, data, sync=True):
        rel, target = clean_rel(rel), self.path(rel)
        new_hash = sha256(data)
        if target.exists():
            old = target.read_bytes()
            if sha256(old) == new_hash:
                return {"rel_path": rel, "content_hash": new_hash, "changed": False, "archived": None}
            if rel.startswith("_archive/"):
                raise SandboxViolation(f"archived files are immutable: {rel}")
            if rel in APPEND_ONLY and not data.startswith(old):
                raise SandboxViolation(f"{rel} is append-only")
            archived = None if rel in APPEND_ONLY else self._archive_copy(rel)
        else:
            archived = None
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)                                   # atomic swap: readers never see a half-written file
        if sync and self.on_change:
            self.on_change(rel, new_hash, "UPSERT")
            if archived:
                self.on_change(archived, self.hash(archived), "UPSERT")
        return {"rel_path": rel, "content_hash": new_hash, "changed": True, "archived": archived}

    def write_text(self, rel, text, sync=True):
        return self.write_bytes(rel, text.encode("utf-8"), sync)

    def append_text(self, rel, text):
        old = self.read_text(rel) if self.exists(rel) else ""
        return self.write_text(rel, old + ("" if not old or old.endswith("\n") else "\n") + text)

    def archive(self, rel, reason="archived"):
        """Soft-archive: move the file under _archive/. This is the only way content leaves its place."""
        rel = clean_rel(rel)
        if rel.startswith("_archive/"):
            raise SandboxViolation("already archived")
        dest = self._archive_copy(rel, folder=reason)
        self.path(rel).replace(self.path(dest))
        if self.on_change:
            self.on_change(dest, self.hash(dest), "UPSERT")
            self.on_change(rel, "", "ARCHIVE")
        return dest

    # ---- layout helpers
    def inbox_path(self, now, name):
        return f"00_Inbox_Raw_News/{now:%Y/%m/%d}/{name}"

    @staticmethod
    def week_of(day):
        y, w, _ = day.isocalendar()
        return f"{y}-W{w:02d}"

    def weekly_path(self, day, name):
        return f"03_Weekly_Reviews/{self.week_of(day)}/{name}"

    # ---- knowledge cards (Markdown with YAML frontmatter)
    def write_card(self, section, front, body):
        if section not in SECTIONS:
            raise ValueError(f"unknown research section {section!r}")
        front = dict(front)
        front["content_hash"] = sha256(body.strip())
        missing = [k for k in CARD_FIELDS if k not in front]
        if missing:
            raise ValueError(f"card is missing frontmatter fields: {missing}")
        text = "---\n" + yaml.safe_dump(front, allow_unicode=True, sort_keys=False, default_flow_style=None, width=1000) + "---\n\n" + body.strip() + "\n"
        return self.write_text(f"01_Distilled_Research/{section}/{front['date']}_{front['id']}.md", text)

    @staticmethod
    def parse_card(text):
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
        if not m:
            return {}, text
        return yaml.safe_load(m.group(1)) or {}, m.group(2).strip()

    def cards(self, section=None):
        out = []
        for rel in self.list("01_Distilled_Research" + (f"/{section}" if section else ""), "*.md"):
            front, body = self.parse_card(self.read_text(rel))
            if front.get("id"):
                out.append({"path": rel, "front": front, "body": body})
        return out

    # ---- playbook memory
    PLAYBOOK = "02_Playbook_Memory/strategy_playbook.yaml"
    LESSONS = "02_Playbook_Memory/lessons_learned.md"
    REGIME = "02_Playbook_Memory/macro_regime.json"

    def playbook(self):
        return yaml.safe_load(self.read_text(self.PLAYBOOK)) if self.exists(self.PLAYBOOK) else None

    def save_playbook(self, playbook):
        return self.write_text(self.PLAYBOOK, yaml.safe_dump(playbook, allow_unicode=True, sort_keys=False))

    def add_lesson(self, text, now=None):
        now = now or self.clock()
        return self.append_text(self.LESSONS, f"- {now:%Y-%m-%d %H:%M} | {text.strip()}\n")
