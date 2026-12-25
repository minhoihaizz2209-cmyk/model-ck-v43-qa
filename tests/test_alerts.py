"""Phase 5: notifier channels, dedup and rate limiting, HANDOFF.md structure, and the daemon surviving an escalation end to end."""
import datetime as dt
import io
import json
import sys

import pytest

from alerts import handoff_generator
from alerts.notifier import Notifier
from knowledge.drive_vault import Vault
from orchestrator.preflight import Preflight
from orchestrator.state_store import StateStore
from workflows.context import build_daemon

NOW = dt.datetime(2025, 7, 21, 10, 0)
HEADINGS = ["## 1. Lý do kích hoạt & Mức độ khẩn cấp", "## 2. Trạng thái hệ thống hiện tại", "## 3. Phạm vi lỗi / Khối lượng dữ liệu cần xử lý", "## 4. Những gì Antigravity Pro đã thử & thất bại",
            "## 5. Lệnh tái hiện lỗi tối thiểu (Minimal Repro Command) & Tiêu chí nghiệm thu (Verification Command)", "## 6. Prompt sẵn dùng cho Anthropic"]


class Wire:
    """Fake HTTP opener recording every outgoing request."""

    def __init__(self, fail=()):
        self.sent, self.fail = [], fail

    def __call__(self, req, timeout=None):
        if any(f in req.full_url for f in self.fail):
            raise OSError(f"cannot reach {req.full_url}")
        self.sent.append((req.full_url, json.loads(req.data)))
        r = io.BytesIO(b"{}")
        r.status = 200
        return r

    def __enter__(self):
        return self


ENV = {"TELEGRAM_BOT_TOKEN": "123:SECRET", "TELEGRAM_CHAT_ID": "42", "DISCORD_WEBHOOK_URL": "https://discord.test/api/webhooks/1/HOOKSECRET"}


def log_lines(cfg):
    return [json.loads(x) for x in open(cfg["resolved"]["notifications_log"], encoding="utf-8").read().splitlines()]


def test_all_channels_and_file_fallback(cfg):
    store, wire = StateStore(cfg["resolved"]["state_db"]), Wire()
    n = Notifier(cfg, store, ENV, wire)
    r = n.send("WARN", "Hoãn tác vụ", "Lý do: mất mạng", now=NOW)
    assert r == {"suppressed": None, "delivered": ["telegram", "discord", "file"], "errors": {}}
    (tg_url, tg), (dc_url, dc) = wire.sent
    assert tg_url == "https://api.telegram.org/bot123:SECRET/sendMessage" and tg["chat_id"] == "42" and "[CẢNH BÁO] Hoãn tác vụ" in tg["text"]
    assert dc_url == ENV["DISCORD_WEBHOOK_URL"] and "Lý do: mất mạng" in dc["content"]
    quiet = Notifier(cfg, store, {}, wire)                                      # nothing configured: the log file is the channel
    assert quiet.send("INFO", "Chỉ ghi file", now=NOW)["delivered"] == ["file"] and len(wire.sent) == 2
    assert [x["title"] for x in log_lines(cfg)] == ["Hoãn tác vụ", "Chỉ ghi file"]
    with pytest.raises(ValueError):
        n.send("DEBUG", "x")


def test_channel_failure_never_raises_and_never_leaks_tokens(cfg):
    store, wire = StateStore(cfg["resolved"]["state_db"]), Wire(fail=("telegram", "discord"))
    r = Notifier(cfg, store, ENV, wire).send("CRITICAL_ESCALATE", "Bộ ngắt mạch đã mở", "module trading", now=NOW)
    assert r["delivered"] == ["file"] and set(r["errors"]) == {"telegram", "discord"}
    raw = open(cfg["resolved"]["notifications_log"], encoding="utf-8").read()
    assert "SECRET" not in raw and "***" in raw and "KHẨN CẤP" not in raw.split('"title"')[0]


def test_dedup_window_and_rate_limit(cfg):
    store, wire = StateStore(cfg["resolved"]["state_db"]), Wire()
    n = Notifier(cfg, store, ENV, wire)
    assert n.send("WARN", "Trùng", "nội dung", now=NOW)["suppressed"] is None
    assert n.send("WARN", "Trùng", "nội dung", now=NOW + dt.timedelta(minutes=10))["suppressed"] == "duplicate"
    assert n.send("CRITICAL_ESCALATE", "Trùng", "nội dung", now=NOW + dt.timedelta(minutes=10))["suppressed"] is None       # another severity is another alert
    assert n.send("WARN", "Trùng", "nội dung", now=NOW + dt.timedelta(minutes=31))["suppressed"] is None                    # window passed
    sent = len(wire.sent)
    results = [n.send("INFO", f"Tin {i}", now=NOW + dt.timedelta(seconds=i))["suppressed"] for i in range(15)]
    assert results == [None] * 12 + ["rate_limit"] * 3 and len(wire.sent) == sent + 24                                      # 12 per hour, 2 channels each
    assert n.send("INFO", "Sau một giờ", now=NOW + dt.timedelta(minutes=61))["suppressed"] is None
    assert sum(1 for x in log_lines(cfg) if x["suppressed"]) == 4                                                           # suppressed alerts are still on file


def test_handoff_has_the_six_sections_with_real_state(cfg, tmp_path):
    store = StateStore(cfg["resolved"]["state_db"])
    store.register_jobs(cfg["jobs"])
    store.create_run(store.job("eod")["job_id"], NOW, NOW, "FAILED", error_summary="boom")
    store.add_tokens(NOW, "agy", "tier1_antigravity", 1200, 300, 60000, "eod")
    vault = Vault(cfg["resolved"]["vault_mirror"], clock=lambda: NOW)
    vault.save_playbook({"version": "v1.2.0"})
    tb = "Traceback (most recent call last):\n" + '  File "C:\\repo\\workflows\\weekly_pipeline.py", line 211, in eod\n    fills = broker.match_session(day)\n' * 3 + "\n".join(f"noise {i}" for i in range(80)) + "\nValueError: bad bar"
    out = handoff_generator.generate(cfg, store, vault, NOW, "Tác vụ eod lỗi 3 lần liên tiếp", "trading", traceback=tb, attempts=["Lần 1: FAILED", "Lần 2: FAILED", "Lần 3: FAILED"],
                                     repro_cmd="python scripts/control.py run-once eod", pack={"context.json": "{}"})
    text = (tmp_path / "HANDOFF.md").read_text(encoding="utf-8")
    assert out["root_path"] == str(tmp_path / "HANDOFF.md") and out["vault_path"] == "04_Escalation_Handoffs/HANDOFF_20250721_100000.md" and vault.read_text(out["vault_path"]) == text
    positions = [text.index(h) for h in HEADINGS]
    assert positions == sorted(positions)                                       # all six, in order
    s = {h: text[a:b] for h, a, b in zip(HEADINGS, positions, positions[1:] + [len(text)])}
    assert "Tác vụ eod lỗi 3 lần liên tiếp" in s[HEADINGS[0]] and "KHẨN CẤP" in s[HEADINGS[0]]
    assert "Git branch" in s[HEADINGS[1]] and "v1.2.0" in s[HEADINGS[1]] and "| eod | trading |" in s[HEADINGS[1]] and "FAILED" in s[HEADINGS[1]] and "1,500 token" in s[HEADINGS[1]]
    assert "weekly_pipeline.py` dòng 211" in s[HEADINGS[2]] and "ValueError: bad bar" in s[HEADINGS[2]] and "04_Escalation_Handoffs/pack_20250721_100000/context.json" in s[HEADINGS[2]]
    assert s[HEADINGS[2]].count("noise") <= 50 and "noise 0\n" not in s[HEADINGS[2]]                                         # only the tail of the log
    assert "1. Lần 1: FAILED" in s[HEADINGS[3]] and "3. Lần 3: FAILED" in s[HEADINGS[3]]
    assert "python scripts/control.py run-once eod" in s[HEADINGS[4]] and "python -m pytest -q" in s[HEADINGS[4]]
    assert "PAPER_DEMO" in s[HEADINGS[5]] and "không bật giao dịch thật" in s[HEADINGS[5]] and "resume trading" in s[HEADINGS[5]]
    assert handoff_generator.compress_traceback("a\na\na\nb") == "a\n    ... (dòng trên lặp lại 2 lần)\nb"
    assert store.get("last_handoff")["module"] == "trading"


def test_three_failures_produce_handoff_and_critical_alert_without_stopping_the_daemon(cfg, clock, tmp_path):
    py, slots = sys.executable, "daily 08:00,09:00,10:00,11:00"
    cfg["jobs"] = [{"name": "broken", "module": "feed", "schedule": slots, "timeout_sec": 30, "command": [py, "-c", "raise ValueError('upstream schema changed')"]},
                   {"name": "healthy", "module": "core", "schedule": slots, "timeout_sec": 30, "command": [py, "-c", "print('ok')"]}]
    store = StateStore(cfg["resolved"]["state_db"])
    d = build_daemon(cfg, clock=clock, store=store, preflight=Preflight(store, cfg, {"network": lambda: True}))
    d.tick()
    for hour in (8, 9, 10, 11):
        clock.set(dt.datetime(2025, 7, 21, hour, 1))
        d.tick()
        assert d.drain()
    assert [r["status"] for r in store.runs(job="broken")][::-1] == ["FAILED", "FAILED", "ESCALATED", "DEFERRED"]
    assert [r["status"] for r in store.runs(job="healthy")] == ["DONE"] * 4
    text = (tmp_path / "HANDOFF.md").read_text(encoding="utf-8")
    assert all(h in text for h in HEADINGS) and "upstream schema changed" in text and "run-once broken" in text
    alerts = log_lines(cfg)
    critical = [a for a in alerts if a["severity"] == "CRITICAL_ESCALATE"]
    assert len(critical) == 1 and "Bộ ngắt mạch đã mở: feed" == critical[0]["title"] and "Chỉ module này bị cô lập" in critical[0]["body"]
    assert sum(1 for a in alerts if a["severity"] == "WARN" and "lỗi lần" in a["title"]) == 2
    assert store.heartbeat("daemon")["status"] == "OK"
