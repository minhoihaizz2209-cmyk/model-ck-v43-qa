"""Phase 3: vault sandbox, offline queue and sync, conflict copies, de-duplication, hybrid retrieval, the learner and its overload escalation."""
import datetime as dt
import io
import json

import pytest

from knowledge import daily_learner, news_fetcher as nf
from knowledge.drive_vault import SandboxViolation, Vault, sha256
from knowledge.llm import OfflineClient, TokenBudgetExceeded
from knowledge.rag_index import RagIndex
from knowledge.sync_manager import DriveOffline, LocalFolderDrive, McpBridgeDrive, MockDrive, SyncManager
from orchestrator.outcomes import Deferred, Escalated
from orchestrator.state_store import StateStore
from workflows.context import Context

NOW = dt.datetime(2025, 7, 21, 6, 45)


@pytest.fixture
def kit(cfg, tmp_path, clock):
    clock.set(NOW)
    store, drive = StateStore(cfg["resolved"]["state_db"]), MockDrive()
    vault = Vault(tmp_path / "vault", clock=clock)
    sync = SyncManager(vault, store, drive, clock)
    vault.on_change = sync.enqueue
    return type("Kit", (), {"store": store, "drive": drive, "vault": vault, "sync": sync, "clock": clock, "cfg": cfg, "tmp": tmp_path})


# ---------- sandbox ----------
@pytest.mark.parametrize("bad", ["../outside.txt", "01_Distilled_Research/../../x.md", "/etc/passwd", "C:/Windows/win.ini", "C:\\Windows\\win.ini", "..\\x", "a/./b", "", "a//b", "\\\\server\\share\\x"])
def test_vault_refuses_paths_outside_the_root(kit, bad):
    for op in (lambda: kit.vault.write_text(bad, "x"), lambda: kit.vault.read_text(bad), lambda: kit.vault.archive(bad), lambda: kit.sync.enqueue(bad, "h"), lambda: kit.drive.upload(bad, b"x")):
        with pytest.raises(SandboxViolation):
            op()
    assert not (kit.tmp / "outside.txt").exists() and kit.drive.files == {}


def test_drive_transports_share_the_sandbox_and_cannot_delete(kit):
    local = LocalFolderDrive(kit.tmp / "drive")
    (kit.tmp / "drive").mkdir()
    bridge = McpBridgeDrive(kit.tmp / "bridge", "folder-123")
    for t in (kit.drive, local, bridge):
        assert not any(hasattr(t, name) for name in ("delete", "remove", "trash", "unlink"))
        with pytest.raises(SandboxViolation):
            t.upload("../escape.md", b"x")
        with pytest.raises(SandboxViolation):
            t.move("01_Distilled_Research/macro/a.md", "01_Distilled_Research/macro/b.md")      # a move may only go into _archive/
    assert not (kit.tmp / "escape.md").exists()
    with pytest.raises(DriveOffline):
        McpBridgeDrive(kit.tmp / "b2", "")                                                      # no folder id, no Drive access at all


def test_vault_never_hard_deletes(kit):
    v = kit.vault
    assert not any(hasattr(v, name) for name in ("delete", "remove", "unlink", "rmtree"))
    v.write_text("02_Playbook_Memory/macro_regime.json", '{"regime": "neutral"}')
    kit.clock.advance(seconds=5)
    r = v.write_text("02_Playbook_Memory/macro_regime.json", '{"regime": "risk_on"}')
    assert r["archived"].startswith("_archive/versions/") and v.read_text(r["archived"]) == '{"regime": "neutral"}'       # the old version survives
    with pytest.raises(SandboxViolation):
        v.write_text(r["archived"], "tampered")                                                                           # archives are immutable
    gone = v.archive("02_Playbook_Memory/macro_regime.json", reason="retired")
    assert not v.exists("02_Playbook_Memory/macro_regime.json") and v.read_text(gone) == '{"regime": "risk_on"}'
    v.add_lesson("first lesson")
    v.add_lesson("second lesson")
    assert v.read_text(v.LESSONS).count("lesson") == 2
    with pytest.raises(SandboxViolation):
        v.write_text(v.LESSONS, "rewritten history")                                                                      # append-only
    assert set(p.split("/")[0] for p in v.list(include_archive=True)) <= {"00_Inbox_Raw_News", "01_Distilled_Research", "02_Playbook_Memory", "03_Weekly_Reviews", "04_Escalation_Handoffs", "_archive"}


def test_card_frontmatter_roundtrip(kit):
    front = {"id": "abc123", "date": "2025-07-21", "source": ["CafeF"], "entities": ["Ngân hàng"], "tickers": ["VCB"], "sentiment": 0.4, "confidence": 0.6, "horizon": "weeks", "expiry_date": "2025-08-04"}
    r = kit.vault.write_card("tickers", front, "# VCB tăng trưởng tín dụng\n\nNội dung.")
    assert r["rel_path"] == "01_Distilled_Research/tickers/2025-07-21_abc123.md"
    card = kit.vault.cards("tickers")[0]
    assert card["front"]["tickers"] == ["VCB"] and card["front"]["content_hash"] == sha256("# VCB tăng trưởng tín dụng\n\nNội dung.")
    assert kit.vault.read_text(r["rel_path"]).startswith("---\nid: abc123\n")
    with pytest.raises(ValueError):
        kit.vault.write_card("tickers", {"id": "x"}, "body")


# ---------- offline queue and sync ----------
def test_offline_writes_queue_and_sync_later_exactly_once(kit):
    kit.drive.offline = True
    kit.vault.write_text("03_Weekly_Reviews/2025-W30/daily_2025-07-21.md", "báo cáo")
    kit.vault.write_text("03_Weekly_Reviews/2025-W30/daily_2025-07-21.md", "báo cáo")            # identical rewrite: not queued again
    kit.vault.write_text("02_Playbook_Memory/macro_regime.json", "{}")
    r = kit.sync.sync()
    assert r["offline"] and r["synced"] == 0 and r["pending"] == 2 and kit.drive.files == {}     # local-first: nothing lost, nothing sent
    kit.drive.offline = False
    r = kit.sync.sync()
    assert (r["synced"], r["pending"], r["offline"]) == (2, 0, False)
    assert kit.drive.files["03_Weekly_Reviews/2025-W30/daily_2025-07-21.md"] == "báo cáo".encode()
    uploads = len(kit.drive.ops)
    assert kit.sync.sync()["synced"] == 0 and len(kit.drive.ops) == uploads                      # idempotent: a second drain sends nothing


def test_superseded_queue_rows_send_only_the_latest_content(kit):
    kit.drive.offline = True
    for text in ("v1", "v2", "v3"):
        kit.clock.advance(seconds=2)
        kit.vault.write_text("02_Playbook_Memory/macro_regime.json", text)
    kit.drive.offline = False
    r = kit.sync.sync()
    assert kit.drive.files["02_Playbook_Memory/macro_regime.json"] == b"v3"
    assert [op for op in kit.drive.ops if op[1] == "02_Playbook_Memory/macro_regime.json"] == [("upload", "02_Playbook_Memory/macro_regime.json")]
    assert r["superseded"] == 2 and sum(1 for f in kit.drive.files if f.startswith("_archive/versions/")) == 2      # old versions are archived remotely too


def test_remote_edit_is_never_overwritten_silently(kit):
    rel = "02_Playbook_Memory/macro_regime.json"
    kit.vault.write_text(rel, "ours v1")
    kit.sync.sync()
    kit.drive.files[rel] = b"edited by a human on Drive"
    kit.clock.advance(minutes=5)
    kit.vault.write_text(rel, "ours v2")
    r = kit.sync.sync()
    assert kit.drive.files[rel] == b"edited by a human on Drive"                                 # the remote edit stays in place
    copy = r["conflicts"][0]["conflict_copy"]
    assert copy.startswith("_archive/conflicts/") and kit.drive.files[copy] == b"ours v2" and kit.vault.read_text(copy) == "ours v2"
    assert kit.vault.read_text(rel) == "edited by a human on Drive"                              # and is pulled into the mirror
    kit.clock.advance(minutes=5)
    kit.vault.write_text(rel, "ours v3")                                                         # built on top of the remote edit: a normal update again
    assert kit.sync.sync()["conflicts"] == [] and kit.drive.files[rel] == b"ours v3"


def test_mcp_bridge_manifests_are_scoped_and_confirmed_by_ack(kit):
    bridge = McpBridgeDrive(kit.tmp / "bridge", "folder-123")
    sync = SyncManager(kit.vault, kit.store, bridge, kit.clock)
    kit.vault.on_change = sync.enqueue
    kit.vault.write_text("02_Playbook_Memory/macro_regime.json", "{}")
    assert sync.sync()["sent"] == 1 and sync.pending() == 1                                      # handed over, not yet confirmed
    (manifest,) = [json.loads(p.read_text(encoding="utf-8")) for p in (kit.tmp / "bridge" / "outbox").glob("*.json")]
    assert (manifest["op"], manifest["root_folder_id"], manifest["rel_path"]) == ("create_file", "folder-123", "02_Playbook_Memory/macro_regime.json")
    assert open(manifest["payload"], "rb").read() == b"{}"
    (kit.tmp / "bridge" / "inbox" / "ack_1.json").write_text(json.dumps([{"rel_path": manifest["rel_path"], "sha256": manifest["sha256"], "ok": True}]))
    assert sync.sync()["synced"] == 1 and sync.pending() == 0


def test_without_drive_configured_everything_stays_local(kit):
    sync = SyncManager(kit.vault, kit.store, None, kit.clock)
    kit.vault.on_change = sync.enqueue
    kit.vault.write_text("02_Playbook_Memory/macro_regime.json", "{}")
    assert sync.sync() == {"synced": 0, "sent": 0, "conflicts": [], "failed": 0, "superseded": 0, "offline": False, "configured": False, "pending": 1}


# ---------- intake ----------
RSS = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>NHNN giảm lãi suất điều hành 0,5 điểm phần trăm</title><link>https://example.test/a</link><pubDate>Mon, 21 Jul 2025 01:30:00 GMT</pubDate>
<description><![CDATA[<p>Ngân hàng Nhà nước giảm lãi suất điều hành từ ngày 21/7.</p><script>track()</script><p>Xem thêm: tin khác</p><a href="x">Chia sẻ</a>]]></description></item>
<item><title>VCB báo lãi kỷ lục quý II</title><link>http://insecure.test/b</link><pubDate>Mon, 21 Jul 2025 02:00:00 +0700</pubDate><description>Vietcombank công bố lợi nhuận tăng 18%.</description></item>
<item><title>Không có ngày</title><description>bỏ qua</description></item>
</channel></rss>"""


def article(title, summary="", source="A", when="2025-07-21T06:00:00", category=""):
    return nf.Article(title, summary, "", when, source, category, "", nf.content_hash(title, summary), nf.simhash(title + " " + summary))


def test_parse_strips_boilerplate_and_normalises_time():
    a, b = nf.parse_feed(RSS.encode(), {"source": "T", "category": "vi mo"})
    assert a.summary == "Ngân hàng Nhà nước giảm lãi suất điều hành từ ngày 21/7." and "track" not in a.summary
    assert a.published_at == "2025-07-21T08:30:00" and b.published_at == "2025-07-21T02:00:00"   # stored in Vietnam time
    assert a.url == "https://example.test/a" and b.url == ""                                     # non-https links are dropped
    assert nf.strip_boilerplate("A&amp;B <b>đậm</b><br>Đọc thêm: xyz") == "A&B đậm"


def test_fetch_all_survives_broken_feeds():
    def opener(req, timeout=None):
        if "bad" in req.full_url:
            raise OSError("boom")
        r = io.BytesIO(RSS.encode())
        r.status = 200
        return r
    arts, report = nf.fetch_all([{"url": "https://ok.test/rss", "source": "OK"}, {"url": "https://bad.test/rss", "source": "BAD"}, {"url": "http://plain.test/rss", "source": "HTTP"}], opener=opener, resolve=lambda u: None)
    assert len(arts) == 2 and [("error" in r) for r in report] == [False, True, True]


def test_dedup_exact_near_and_across_runs(kit):
    base = "Ngân hàng Nhà nước quyết định giảm lãi suất điều hành thêm 0,5 điểm phần trăm kể từ ngày 21 tháng 7 nhằm hỗ trợ tăng trưởng tín dụng cho nền kinh tế trong nửa cuối năm"
    a = article("NHNN giảm lãi suất", base)
    exact = article("NHNN GIẢM LÃI SUẤT!", base.upper(), source="B")                             # same story, different casing/punctuation
    near = article("NHNN giảm lãi suất", base + " nay", source="C")                              # one word appended
    other = article("Giá thép tăng mạnh trở lại", "Hòa Phát nâng giá bán thép xây dựng lần thứ ba trong tháng do nhu cầu phục hồi và giá quặng sắt đi lên trên thị trường thế giới")
    assert a.content_hash == exact.content_hash != near.content_hash and nf.hamming(a.simhash, near.simhash) <= 3 < nf.hamming(a.simhash, other.simhash)
    seen = nf.SeenStore(kit.store.con)
    kept, dropped = nf.dedup([a, exact, near, other], seen, NOW)
    assert [k.title for k in kept] == [a.title, other.title] and dropped == {"exact": 1, "near": 1}
    for k in kept:
        seen.add(k, NOW)
    kept, dropped = nf.dedup([a, near, other], seen, NOW + dt.timedelta(hours=12))               # the evening run sees nothing new
    assert kept == [] and dropped == {"exact": 2, "near": 1}


def test_cluster_groups_same_event():
    groups = nf.cluster([article("NHNN giảm lãi suất điều hành", source="A"), article("NHNN giảm lãi suất điều hành lần hai", source="B"), article("Giá dầu thế giới lao dốc")])
    assert sorted(len(g) for g in groups) == [1, 2]


# ---------- retrieval ----------
def test_hybrid_retrieval_bm25_plus_vector(kit):
    rag = RagIndex(":memory:")
    rag.upsert("c1", "p1", "NHNN giảm lãi suất điều hành", "Ngân hàng Nhà nước hạ lãi suất, hỗ trợ nhóm ngân hàng và bất động sản.", "2025-07-18", "2025-08-18", ["VCB", "BID"])
    rag.upsert("c2", "p2", "Giá thép tăng", "Hòa Phát nâng giá bán thép xây dựng, biên lợi nhuận cải thiện.", "2025-07-19", "2025-08-02", ["HPG"])
    rag.upsert("c3", "p3", "Fed giữ nguyên lãi suất", "Cục Dự trữ Liên bang Mỹ chưa cắt giảm, đồng USD mạnh lên gây áp lực tỷ giá.", "2025-07-20", "2025-08-20", [])
    rag.upsert("c4", "p4", "Tin cũ về lãi suất", "Lãi suất huy động tăng nhẹ đầu năm.", "2025-01-05", "2025-01-19", [])
    rag.upsert("c5", "p5", "Tin tương lai về lãi suất", "Lãi suất điều hành sẽ đổi vào tháng 9.", "2025-09-01", "2025-09-30", [])
    hits = rag.search("lai suat dieu hanh", k=5, asof="2025-07-21")                               # query typed without diacritics
    assert hits[0]["doc_id"] == "c1" and hits[0]["bm25_rank"] == 1 and hits[0]["vector_rank"] == 1
    ids = [h["doc_id"] for h in hits]
    assert "c3" in ids and "c2" not in ids
    assert "c4" not in ids and "c5" not in ids                                                    # expired and not-yet-published cards are invisible
    assert "c4" in [h["doc_id"] for h in rag.search("lãi suất", k=5, asof="2025-07-21", include_expired=True)]
    assert [h["doc_id"] for h in rag.search("thép Hòa Phát", asof="2025-07-21", tickers=["HPG"])][0] == "c2"
    assert "c2" not in [h["doc_id"] for h in rag.search("thép", asof="2025-07-21", tickers=["VCB"])]
    only_vector = rag.search("bien loi nhuan cai thien nhe", asof="2025-07-21")
    assert only_vector and only_vector[0]["doc_id"] == "c2"
    assert "NHNN giảm lãi suất điều hành (p1)" in rag.context_for("lãi suất điều hành", asof="2025-07-21", max_chars=300)
    assert rag.upsert("c1", "p1", "x", "y", content_hash="h") and not rag.upsert("c1", "p1", "x", "y", content_hash="h")      # unchanged content is not re-indexed
    assert rag.search("", asof="2025-07-21") == [] and rag.search('"; DROP TABLE docs; --', asof="2025-07-21") == []


# ---------- learner ----------
class FakeLLM:
    name = "fake"

    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def complete(self, prompt, timeout=None):
        self.calls += 1
        return self.reply


def batch(n=3):
    out = [article("NHNN giảm lãi suất điều hành, cổ phiếu ngân hàng VCB tăng", "Ngân hàng Nhà nước giảm lãi suất điều hành 0,5 điểm phần trăm. Cổ phiếu VCB và BID tăng mạnh trong phiên sáng nay.", "CafeF", category="vi mo"),
           article("Giá vàng thế giới lập kỷ lục mới", "Giá vàng giao ngay vượt mốc cũ khi nhà đầu tư tìm nơi trú ẩn an toàn trước rủi ro địa chính trị.", "VnExpress", category="the gioi"),
           article("Khai mạc giải bóng đá trẻ toàn quốc", "Giải đấu quy tụ mười sáu đội bóng đến từ các tỉnh thành trên cả nước và kéo dài hai tuần.", "VnExpress", category="tin chung")]
    return out[:n]


def ctx_for(kit, client):
    c = Context(kit.cfg, kit.store, kit.clock, job="news_learn", transport=kit.drive, llm_client=client)
    c._vault, c._sync = kit.vault, kit.sync
    return c


def test_learner_offline_writes_labelled_extractive_cards_and_syncs(kit):
    ctx = ctx_for(kit, OfflineClient())
    out = daily_learner.run(ctx, NOW, articles=batch())
    assert (out["new"], out["cards"], out["method"]) == (3, 3, "extractive_offline") and ctx.tokens_used == 0
    card = next(c for c in kit.vault.cards() if "VCB" in c["front"]["tickers"])
    assert card["path"].startswith("01_Distilled_Research/tickers/2025-07-21_") and card["front"]["method"] == "extractive_offline"
    assert "KHÔNG qua mô hình ngôn ngữ" in card["body"] and card["front"]["expiry_date"] == "2025-08-04" and card["front"]["sentiment"] > 0
    assert set(daily_learner.CARD_FIELDS if hasattr(daily_learner, "CARD_FIELDS") else kit.vault.cards()[0]["front"]) >= {"id", "date", "source", "entities", "tickers", "sentiment", "confidence", "horizon", "expiry_date", "content_hash"}
    assert kit.vault.list("00_Inbox_Raw_News/2025/07/21") == ["00_Inbox_Raw_News/2025/07/21/raw_0645.jsonl"]
    assert any(f.startswith("01_Distilled_Research/") for f in kit.drive.files) and out["sync"]["pending"] == 0
    assert ctx.rag.search("lãi suất ngân hàng", asof="2025-07-21", tickers=["VCB"])[0]["doc_id"] == card["front"]["id"]
    again = daily_learner.run(ctx, NOW, articles=batch())                                         # same batch in the evening: nothing new, no new cards
    assert (again["new"], again["cards"]) == (0, 0) and len(kit.vault.cards()) == 3


def test_learner_uses_one_tier1_call_and_validates_the_reply(kit):
    reply = json.dumps([{"cluster": 1, "title": "NHNN hạ lãi suất", "key_facts": ["Giảm 0,5 điểm phần trăm"], "sectors": ["Ngân hàng"], "tickers": ["VCB", "FAKE"], "transmission": "Chi phí vốn giảm.",
                         "invalidation": "Lạm phát vượt 4,5%.", "sentiment": 3, "confidence": 0.7, "novelty": 0.8, "horizon": "weeks"}, {"cluster": 2, "title": ""}])
    llm = FakeLLM("Đây là kết quả:\n```json\n" + reply + "\n```")
    ctx = ctx_for(kit, llm)
    out = daily_learner.run(ctx, NOW, articles=batch())
    assert llm.calls == 1 and out["method"] == "tier1_llm" and ctx.tokens_used > 0
    assert kit.store.tokens_used("2025-07-21") == ctx.tokens_used                                 # written to the token ledger
    cards = {c["front"]["method"]: c for c in kit.vault.cards()}
    good = next(c for c in kit.vault.cards() if c["front"]["method"] == "tier1_llm")
    assert good["front"]["tickers"] == ["VCB"] and good["front"]["sentiment"] == 1.0 and "Lạm phát vượt 4,5%" in good["body"]      # unknown ticker dropped, score clamped
    assert "extractive_offline" in cards                                                          # the malformed entries fell back per cluster


def test_data_overload_packs_context_and_escalates(kit):
    kit.cfg["llm"]["max_tier1_tokens_per_run"] = 1600
    llm = FakeLLM("[]")
    ctx = ctx_for(kit, llm)
    flood = [article(f"Sự kiện bất thường số {i} về lãi suất làm rung chuyển thị trường {i * 7919}", f"Diễn biến {i}: " + " ".join(f"từ{i}_{j}" for j in range(60)), f"S{i % 5}") for i in range(40)]
    with pytest.raises(Escalated) as e:
        daily_learner.run(ctx, NOW, articles=flood)
    assert llm.calls == 0 and "vượt trần Tier 1" in str(e.value)                                  # no tokens spent on a batch that cannot fit
    handoff = (kit.tmp / "HANDOFF.md").read_text(encoding="utf-8")
    for heading in ("## 1. Lý do kích hoạt & Mức độ khẩn cấp", "## 2. Trạng thái hệ thống hiện tại", "## 3. Phạm vi lỗi / Khối lượng dữ liệu cần xử lý", "## 4. Những gì Antigravity Pro đã thử & thất bại",
                    "## 5. Lệnh tái hiện lỗi tối thiểu (Minimal Repro Command) & Tiêu chí nghiệm thu (Verification Command)", "## 6. Prompt sẵn dùng cho Anthropic"):
        assert heading in handoff
    packs = kit.vault.list("04_Escalation_Handoffs")
    assert any(p.endswith("/digest.md") for p in packs) and any(p.endswith("/clusters.json") for p in packs) and any("/HANDOFF_20250721_064500.md" in "/" + p for p in packs)
    assert kit.vault.list("00_Inbox_Raw_News")                                                    # the raw batch is kept
    log = (kit.tmp / "logs" / "notifications.log").read_text(encoding="utf-8")
    assert '"severity": "CRITICAL_ESCALATE"' in log


def test_learner_defers_when_every_feed_is_down(kit, monkeypatch):
    ctx = ctx_for(kit, OfflineClient())

    def down(req, timeout=None):
        raise OSError("network unreachable")
    monkeypatch.setattr(nf, "public_host", lambda u: None)
    monkeypatch.setattr(nf.fetch_all, "__defaults__", (down, lambda u: None, 1500, 20))
    with pytest.raises(Deferred, match="every news feed failed"):
        daily_learner.run(ctx, NOW)


def test_token_budget_is_checked_before_the_call(kit):
    ctx = ctx_for(kit, FakeLLM("ok"))
    kit.store.add_tokens(NOW, "agy", "tier1_antigravity", kit.cfg["llm"]["tier1_daily_token_budget"], 0)
    with pytest.raises(TokenBudgetExceeded) as e:
        ctx.llm.complete("xin chào")
    assert e.value.scope == "day" and ctx.llm.client.calls == 0


def test_only_market_relevant_clusters_reach_tier1(kit):
    class Capture(FakeLLM):
        def complete(self, prompt, timeout=None):
            self.prompt = prompt
            return super().complete(prompt, timeout)
    llm = Capture("[]")
    kit.cfg["knowledge"]["max_background_cards"] = 1
    ctx = ctx_for(kit, llm)
    out = daily_learner.run(ctx, NOW, articles=batch())
    assert llm.calls == 1 and "NHNN giảm lãi suất" in llm.prompt and "bóng đá" not in llm.prompt and "Giá vàng" not in llm.prompt      # general news costs no tokens
    assert (out["priority_clusters"], out["clusters"], out["cards"]) == (1, 3, 2)                                                    # background cards are capped; the raw batch keeps everything
    assert len(kit.vault.read_text("00_Inbox_Raw_News/2025/07/21/raw_0645.jsonl").splitlines()) == 3
    quiet = [article("Khai mạc lễ hội hoa xuân", "Lễ hội kéo dài ba ngày với nhiều hoạt động văn hóa nghệ thuật đặc sắc dành cho người dân và du khách.", when="2025-07-21T06:30:00")]
    calls = llm.calls
    assert daily_learner.run(ctx, NOW + dt.timedelta(hours=1), articles=quiet)["method"] == "extractive_offline" and llm.calls == calls      # nothing relevant: no call at all

