"""Shared runtime context for jobs: settings, state store, vault, sync, retrieval, Tier-1 client, notifier, market data and the paper broker.

Everything heavy is created lazily, so a job only pays for what it touches. Tests and the simulation inject fakes through the constructor.
"""
import os
from pathlib import Path

from alerts import handoff_generator
from alerts.notifier import Notifier
from knowledge import llm as llm_mod
from knowledge.drive_vault import Vault
from knowledge.rag_index import RagIndex, load_embedder
from knowledge.sync_manager import SyncManager, transport_from_env
from orchestrator import settings
from orchestrator.outcomes import Escalated
from orchestrator.state_store import StateStore

_UNSET = object()


class Context:
    def __init__(self, cfg=None, store=None, clock=None, job=None, run_id=0, transport=_UNSET, llm_client=None, notifier=None, market=None, env=None):
        self.cfg = cfg or settings.load()
        self.store = store or StateStore(self.cfg["resolved"]["state_db"])
        self.clock, self.job, self.run_id, self.env = clock or settings.now, job, run_id, os.environ if env is None else env
        self._transport, self._llm_client, self._notifier, self._market = transport, llm_client, notifier, market
        self._vault = self._sync = self._rag = self._llm = self._broker = None

    @classmethod
    def build(cls, job=None, run_id=0):
        return cls(job=job, run_id=run_id)

    def now(self):
        return self.clock()

    @property
    def holidays(self):
        return settings.holidays()

    @property
    def vault(self):
        if self._vault is None:
            self._vault = Vault(self.cfg["resolved"]["vault_mirror"], clock=self.clock)
            self._sync = SyncManager(self._vault, self.store, transport_from_env(self.cfg, self.env) if self._transport is _UNSET else self._transport, self.clock)
            self._vault.on_change = self._sync.enqueue
        return self._vault

    @property
    def sync(self):
        self.vault
        return self._sync

    @property
    def rag(self):
        if self._rag is None:
            self._rag = RagIndex(Path(self.cfg["resolved"]["state_db"]).parent / "rag_index.db", load_embedder(self.cfg["knowledge"].get("embedding_model")))
        return self._rag

    @property
    def llm(self):
        if self._llm is None:
            self._llm = llm_mod.Tier1(self._llm_client or llm_mod.make_client(self.cfg, self.env), self.store, self.cfg, self.job, self.clock)
        return self._llm

    @property
    def tokens_used(self):
        return self._llm.used if self._llm else 0

    @property
    def notifier(self):
        if self._notifier is None:
            self._notifier = Notifier(self.cfg, self.store, self.env, clock=self.clock)
        return self._notifier

    @property
    def market(self):
        if self._market is None:
            from trading.market_data import MarketData
            self._market = MarketData(self.cfg["resolved"]["research_db"], self.cfg["resolved"]["market_db"])
        return self._market

    @property
    def broker(self):
        if self._broker is None:
            from trading.paper_broker import VietnamPaperBroker
            self._broker = VietnamPaperBroker(self.cfg["resolved"]["paper_db"], self.market, self.cfg["paper"], self.holidays, self.clock, self.market.calendar())
        return self._broker

    def notify(self, severity, title, body="", dedup_key=None):
        return self.notifier.send(severity, title, body, now=self.now(), dedup_key=dedup_key)

    def escalate(self, reason, module, urgency="CRITICAL", **kw):
        """Write HANDOFF.md (root + vault), send the CRITICAL_ESCALATE alert, and return the Escalated exception for the caller to raise."""
        h = handoff_generator.generate(self.cfg, self.store, self.vault, self.now(), reason, module, urgency, **kw)
        self.notify("CRITICAL_ESCALATE", f"Module {module} cần chuyển giao Tier 2",
                    f"Lý do: {reason}\nHệ thống đã tạm dừng riêng module này, các module khác vẫn chạy.\nHồ sơ: HANDOFF.md và {h['vault_path']}", dedup_key=f"handoff:{module}:{reason}")
        return Escalated(reason, h["root_path"])

    def close(self):
        for obj in (self._rag, self._broker):
            if obj is not None:
                obj.close()
        self.store.close()


def build_daemon(cfg=None, clock=None, **kw):
    """The production daemon: notifier attached, and a three-strike trip writes HANDOFF.md and sends the critical alert."""
    from orchestrator.daemon import Daemon
    cfg = cfg or settings.load()
    store = kw.pop("store", None) or StateStore(cfg["resolved"]["state_db"])
    ctx = Context(cfg, store, clock or settings.now, transport=kw.pop("transport", _UNSET), notifier=kw.pop("notifier", None))

    def on_escalate(module, job, run_id, error, now):
        attempts = [f"Lần {r['attempt']} lúc {r['started_at']}: {r['status']}" for r in reversed(store.runs(job=job["name"], limit=cfg["orchestrator"]["breaker_threshold"]))]
        h = handoff_generator.generate(cfg, store, ctx.vault, now, f"Tác vụ {job['name']} lỗi {cfg['orchestrator']['breaker_threshold']} lần liên tiếp, bộ ngắt mạch của module {module} đã mở", module,
                                       traceback=error, attempts=attempts, repro_cmd=f"python scripts/control.py run-once {job['name']}")
        ctx.notifier.send("CRITICAL_ESCALATE", f"Bộ ngắt mạch đã mở: {module}", f"Tác vụ {job['name']} lỗi liên tiếp. Chỉ module này bị cô lập, phần còn lại vẫn chạy.\nHồ sơ: HANDOFF.md và {h['vault_path']}",
                          now=now, dedup_key=f"breaker:{module}:{now.date()}")

    return Daemon(cfg, store, clock or settings.now, notifier=ctx.notifier, on_escalate=on_escalate, **kw)
