"""The one-command preview host: seed packaging/restore, safe environment, and the demo endpoints (no terminal, no network)."""
import gzip
import hashlib
import http.client
import importlib.util
import json
import sqlite3
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


seedmod = load("build_demo_seed_t", "scripts/build_demo_seed.py")


def tiny_db(path, user_rows=False, secret=False):
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE prices(symbol, date, close, source, fetched_at); CREATE TABLE positions(book, lot_id, symbol); CREATE TABLE settings(key, value); CREATE TABLE watchlist(symbol);"
                      "CREATE TABLE investment_plan(x); CREATE TABLE investment_note(x); CREATE TABLE ledger(x);")
    con.execute("INSERT INTO prices VALUES ('FPT', '2025-07-01', 100.0, 'test', 'now')")
    con.execute("INSERT INTO positions VALUES ('SIM', 'sim-FPT', 'FPT')")
    if user_rows:
        con.execute("INSERT INTO watchlist VALUES ('VCB')")
    if secret:
        con.execute("INSERT INTO prices VALUES ('VCB', '2025-07-01', 60.0, 'consumer_secret=abc', 'now')")
    con.commit()
    con.close()


def test_seed_roundtrip_and_never_overwrites(tmp_path):
    src, seed, target = tmp_path / "src.db", tmp_path / "seed", tmp_path / "data" / "research.db"
    tiny_db(src)
    m = seedmod.build(src, seed)
    assert m["symbols"] == 1 and m["prices_to"] == "2025-07-01" and (seed / "research.db.gz").exists()
    r = seedmod.restore(target, seed)
    assert r["restored"] and hashlib.sha256(target.read_bytes()).hexdigest() == m["sha256_uncompressed"]
    assert sqlite3.connect(target).execute("SELECT count(*) FROM prices").fetchone()[0] == 1
    target.write_bytes(b"my own data")                                          # existing data is kept, whatever it is
    assert not seedmod.restore(target, seed)["restored"] and target.read_bytes() == b"my own data"


def test_seed_refuses_user_rows_and_secrets_and_bad_checksum(tmp_path):
    a, b = tmp_path / "a.db", tmp_path / "b.db"
    tiny_db(a, user_rows=True)
    with pytest.raises(SystemExit, match="user-entered"):
        seedmod.build(a, tmp_path / "s1")
    tiny_db(b, secret=True)
    with pytest.raises(SystemExit, match="secret-looking"):
        seedmod.build(b, tmp_path / "s2")
    ok, seed = tmp_path / "ok.db", tmp_path / "s3"
    tiny_db(ok)
    seedmod.build(ok, seed)
    with gzip.open(seed / "research.db.gz", "wb") as z:
        z.write(b"tampered")
    r = seedmod.restore(tmp_path / "out" / "research.db", seed)
    assert not r["restored"] and "checksum" in r["reason"] and not (tmp_path / "out" / "research.db").exists()
    assert seedmod.restore(tmp_path / "x.db", tmp_path / "no_seed")["missing"]


def test_committed_seed_matches_its_manifest():
    m = json.loads((ROOT / "demo_seed_data" / "MANIFEST.json").read_text(encoding="utf-8"))
    digest = hashlib.sha256()
    with gzip.open(ROOT / "demo_seed_data" / "research.db.gz", "rb") as z:
        for chunk in iter(lambda: z.read(1 << 20), b""):
            digest.update(chunk)
    assert digest.hexdigest() == m["sha256_uncompressed"] and m["bytes_compressed"] < 25_000_000
    assert all(m["rows"].get(t, 0) == 0 for t in seedmod.USER_TABLES)


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AIQ_DEMO_DIR", str(tmp_path / "demo"))
    for k in ("TELEGRAM_BOT_TOKEN", "DISCORD_WEBHOOK_URL", "SSI_DATA_CONSUMER_SECRET", "DRIVE_ROOT_FOLDER_ID"):
        monkeypatch.setenv(k, "real-looking-value")
    monkeypatch.setenv("AIQ_LLM_PROVIDER", "agy")
    mod = load("host_demo_t", "host_demo.py")
    mod.safe_environment()
    mod.INFO["demo_run"] = {"available": False, "reason": "tắt trong kiểm thử"}
    server = mod.bind(mod.make_handler(None), "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield mod, server.server_address[1], tmp_path
    server.shutdown()
    server.server_close()


def call(port, method, path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, headers={"Host": "8000-preview.example.dev", **(headers or {})})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, dict(r.getheaders()), body


def test_demo_host_is_safe_and_serves_without_data_or_keys(host):
    import os
    mod, port, tmp = host
    assert not any(k.startswith(("TELEGRAM_", "DISCORD_", "SSI_", "DRIVE_")) for k in os.environ)                    # real credentials in the environment cannot reach a worker
    assert os.environ["AIQ_LLM_PROVIDER"] == "offline" and os.environ["AIQ_NO_DOTENV"] == "1" and os.environ["AIQ_MARKET_SOURCE"] == "none"
    st, h, b = call(port, "GET", "/")
    assert st == 200 and "Chạy Demo mới từ dữ liệu cũ".encode() in b and b"width=device-width" in b and "frame-ancestors" not in h["Content-Security-Policy"]
    assert call(port, "HEAD", "/")[0] == 200 and json.loads(call(port, "GET", "/healthz")[2]) == {"ok": True, "mode": "PAPER_DEMO"}
    s = json.loads(call(port, "GET", "/api/demo/status")[2])
    assert s["mode"] == "PAPER_DEMO" and s["live_trading_enabled"] is False and s["weeks"] == [] and s["has_prices"] is False and s["running"] is False
    assert call(port, "GET", "/terminal")[0] == 404 and call(port, "GET", "/api/home")[0] == 404                       # no terminal loaded: a clear 404, not a crash
    assert call(port, "POST", "/api/demo/run")[0] == 403                                                               # custom header required
    st, _, b = call(port, "POST", "/api/demo/run", {"X-Requested-With": mod.HEADER})
    assert st == 409 and "tắt trong kiểm thử" in json.loads(b)["error"]
    assert call(port, "POST", "/api/plan", {"X-Requested-With": "model-ck"})[0] == 404


def test_report_endpoint_only_reads_weekly_reports(host):
    mod, port, tmp = host
    d = tmp / "demo" / "vault_mirror" / "03_Weekly_Reviews" / "2025-W23"
    d.mkdir(parents=True)
    (d / "daily_2025-06-02.md").write_text("# Báo cáo cuối ngày", encoding="utf-8")
    (tmp / "demo" / "state.md").write_text("secret", encoding="utf-8")
    st, _, b = call(port, "GET", "/api/demo/report?week=2025-W23&name=daily_2025-06-02.md")
    assert st == 200 and json.loads(b)["markdown"] == "# Báo cáo cuối ngày"
    for q in ("week=2025-W23&name=..%2F..%2Fstate.md", "week=..&name=state.md", "week=2025-W23&name=daily.txt", "week=2025-W23&name=%2Fetc%2Fpasswd.md"):
        assert call(port, "GET", "/api/demo/report?" + q)[0] == 400
    assert call(port, "GET", "/api/demo/report?week=2025-W23&name=missing.md")[0] == 404


def test_demo_replay_overview_without_prices(tmp_path, monkeypatch):
    monkeypatch.setenv("AIQ_DEMO_DIR", str(tmp_path / "demo"))
    monkeypatch.setenv("AIQ_DEMO_RESEARCH_DB", str(tmp_path / "none.db"))
    from workflows import demo_replay
    o = demo_replay.overview()
    assert o["weeks"] == [] and o["has_prices"] is False and o["exhausted"] is False and o["next_week"] is None
    rec = demo_replay.run_week()
    assert rec["state"] == "FAILED" and "Không có dữ liệu giá" in rec["message"]
    assert demo_replay.reset() and not (tmp_path / "demo").exists() and len(list((tmp_path / "demo_history").iterdir())) == 1      # moved aside, never deleted
