"""Build demo_seed_data/ from the local research database, so a fresh clone (for example on a cloud preview) has data to run on.

  python scripts/build_demo_seed.py

What goes in: a compacted, gzip-compressed copy of data/research.db (historical prices, sealed replay forecasts, agent outputs, memory).
What never goes in: anything from .env, logs, the V5 state or paper ledger, the knowledge vault, and rows of user-entered tables other than
the built-in simulated book. The copy is scanned for secret-looking strings and the build fails if any is found.
"""
import datetime as dt
import gzip
import hashlib
import json
import re
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "demo_seed_data"
USER_TABLES = ("investment_plan", "investment_note", "ledger", "settings", "watchlist")          # typed in by the user: must be empty in a public seed
SECRET = re.compile(rb"(?i)(consumer[_ ]?secret|private[_ ]?key|BEGIN [A-Z ]*PRIVATE|api[_-]?key\s*[=:]|bot[0-9]{6,}:[A-Za-z0-9_-]{20,}|discord(app)?\.com/api/webhooks|password\s*[=:]|Bearer [A-Za-z0-9._-]{20,})")


def build(source=ROOT / "data" / "research.db", out=SEED):
    source, out = Path(source), Path(out)
    if not source.exists():
        raise SystemExit(f"{source} not found: nothing to build the seed from")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="seed_build_") as tmp:
        copy = Path(tmp) / "research.db"
        src = sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)
        src.execute("VACUUM INTO ?", (str(copy),))
        src.close()
        con = sqlite3.connect(copy)
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {t: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables}
        dirty = {t: counts[t] for t in USER_TABLES if counts.get(t)}
        books = [r[0] for r in con.execute("SELECT DISTINCT book FROM positions")] if "positions" in tables else []
        price_range = con.execute("SELECT min(date), max(date), count(DISTINCT symbol) FROM prices").fetchone()
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        con.close()
        if dirty or set(books) - {"SIM"}:
            raise SystemExit(f"refusing to publish user-entered rows: {dirty or books}. Build the seed from a database without them.")
        if ok != "ok":
            raise SystemExit(f"integrity check failed: {ok}")
        raw = copy.read_bytes()
        hit = SECRET.search(raw)
        if hit:
            raise SystemExit(f"secret-looking text in the database near byte {hit.start()}: {hit.group(0)[:20]!r}. Seed not written.")
        target = out / "research.db.gz"
        with open(target, "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", compresslevel=9, mtime=0) as z:      # mtime=0: same input gives the same file
            z.write(raw)
    manifest = {"file": "research.db.gz", "restores_to": "data/research.db", "sha256_uncompressed": hashlib.sha256(raw).hexdigest(), "bytes_uncompressed": len(raw), "bytes_compressed": target.stat().st_size,
                "built_at": dt.datetime.now().isoformat(timespec="seconds"), "data_kind": "RESEARCH (historical, not realtime)", "symbols": price_range[2], "prices_from": price_range[0], "prices_to": price_range[1],
                "rows": counts, "excluded": [".env and every credential", "logs/", "V5 state, paper ledger and knowledge vault (data/system_state.db, data/paper_ledger.db, data/vault_mirror/)", *USER_TABLES]}
    (out / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return manifest


def restore(target, seed=SEED):
    """Unpack the seed to `target` if (and only if) nothing is there yet. Returns a short status dict; never overwrites existing data."""
    target, gz = Path(target), Path(seed) / "research.db.gz"
    if target.exists() and target.stat().st_size > 0:
        return {"restored": False, "reason": "existing data kept", "path": str(target)}
    if not gz.exists():
        return {"restored": False, "reason": f"{gz.name} not found in {Path(seed).name}/", "path": str(target), "missing": True}
    manifest = json.loads((Path(seed) / "MANIFEST.json").read_text(encoding="utf-8"))
    target.parent.mkdir(parents=True, exist_ok=True)
    part, digest = target.with_name(target.name + ".part"), hashlib.sha256()
    with gzip.open(gz, "rb") as z, open(part, "wb") as f:
        for chunk in iter(lambda: z.read(1 << 20), b""):
            digest.update(chunk)
            f.write(chunk)
    if digest.hexdigest() != manifest["sha256_uncompressed"]:
        part.unlink()
        return {"restored": False, "reason": "seed checksum does not match MANIFEST.json", "path": str(target), "missing": True}
    shutil.move(str(part), str(target))
    return {"restored": True, "reason": "copied from demo_seed_data/", "path": str(target), "prices_to": manifest["prices_to"]}


if __name__ == "__main__":
    m = build()
    print(f"demo_seed_data/research.db.gz: {m['bytes_compressed'] / 1e6:.1f} MB (from {m['bytes_uncompressed'] / 1e6:.1f} MB), {m['symbols']} symbols, prices {m['prices_from']}..{m['prices_to']}")
    sys.exit(0)
