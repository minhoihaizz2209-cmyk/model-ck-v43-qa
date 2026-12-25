"""Phase 2: price bands, board lots, T+2.5 settlement, fee/tax/slippage arithmetic, risk guardrails and the live-trading lock."""
import datetime as dt
import hashlib
import json

import pytest

from helpers import build_research_db, flat, weekdays
from trading import safety
from trading import vn_market_rules as vn
from trading.broker_base import BrokerInterface, OrderRequest
from trading.market_data import LeakageError, MarketData
from trading.paper_broker import VietnamPaperBroker
from trading.ssi_adapter_stub import SSIConfig, SSIFastConnectBrokerStub

DAYS = weekdays("2025-06-02", "2025-08-01")
WED = "2025-07-23"


def at(day, hhmm):
    return dt.datetime.fromisoformat(f"{day}T{hhmm}:00")


@pytest.fixture
def env(cfg, tmp_path, clock):
    """Broker on synthetic data: AAA flat at 20.0 (rises to 21.0 on Wed 23 Jul), BBB thinly traded."""
    db = build_research_db(tmp_path / "research.db", {
        "AAA": flat(DAYS, overrides={WED: (21.0, 21.2, 20.0, 100_000)}),
        "BBB": flat(DAYS, volume=2_000),
        "CCC": flat(DAYS, overrides={"2025-07-22": (18.6, 20.0, 18.6, 100_000)}),
    })
    md = MarketData(db)

    def make(**over):
        return VietnamPaperBroker(":memory:", md, cfg["paper"] | over, clock=clock)

    def session(broker, day, hhmm, *orders):
        """Place orders on `day` knowing only the previous close, then match against the day's bar."""
        md.set_asof(vn.prev_trading_day(dt.date.fromisoformat(day)).isoformat())
        clock.set(at(day, hhmm))
        results = [broker.place_order(o) for o in orders]
        md.set_asof(day)
        fills = broker.match_session(day)
        broker.mark_to_market(day)
        return results, fills
    return type("Env", (), {"md": md, "make": staticmethod(make), "session": staticmethod(session), "clock": clock})


# ---------- market rules ----------
def test_price_bands_per_exchange():
    assert vn.limits(20.0, "HOSE") == (18.6, 21.4)
    assert vn.limits(20.0, "HNX") == (18.0, 22.0)
    assert vn.limits(20.0, "UPCOM") == (17.0, 23.0)
    assert vn.limits(101.5, "HOSE") == (94.4, 108.6)                      # rounded inward onto the 0.1 tick grid


def test_order_outside_band_is_rejected_or_clamped(env):
    b = env.make()
    (hi, lo, ok), _ = env.session(b, "2025-07-21", "10:00", OrderRequest("AAA", "BUY", 100, "LO", 21.45), OrderRequest("AAA", "BUY", 100, "LO", 18.55), OrderRequest("AAA", "BUY", 100, "LO", 21.4))
    assert hi.status == "REJECTED" and "outside the HOSE band 18.6 to 21.4" in hi.reason
    assert lo.status == "REJECTED" and ok.status == "NEW"
    clamp = env.make(invalid_price="clamp")
    (r,), _ = env.session(clamp, "2025-07-21", "10:00", OrderRequest("AAA", "BUY", 100, "LO", 25.0))
    assert (r.status, r.price) == ("NEW", 21.4)


def test_lot_size_100(env):
    b = env.make()
    res, _ = env.session(b, "2025-07-21", "10:00", *(OrderRequest("AAA", "BUY", q, "LO", 20.0) for q in (150, 99, 0, -100, 200)))
    assert [r.status for r in res] == ["REJECTED"] * 4 + ["NEW"]
    assert "multiple of the 100-share board lot" in res[0].reason
    rd = env.make(odd_lot="round_down")
    (r, small), _ = env.session(rd, "2025-07-21", "10:00", OrderRequest("AAA", "BUY", 250, "LO", 20.0), OrderRequest("AAA", "BUY", 50, "LO", 20.0))
    assert (r.status, r.quantity, small.status) == ("NEW", 200, "REJECTED")


def test_settlement_timestamps():
    assert vn.shares_settle_at(dt.date(2025, 7, 21)) == dt.datetime(2025, 7, 23, 13, 0)            # Mon -> Wed 13:00
    assert vn.shares_settle_at(dt.date(2025, 7, 24)) == dt.datetime(2025, 7, 28, 13, 0)            # Thu -> Mon 13:00 (weekend skipped)
    assert vn.shares_settle_at(dt.date(2025, 7, 24), holidays={"2025-07-28"}) == dt.datetime(2025, 7, 29, 13, 0)
    assert vn.cash_settle_at(dt.date(2025, 7, 23)) == dt.datetime(2025, 7, 25, 0, 0)
    assert [vn.phase(dt.time(*t)) for t in ((8, 50), (9, 5), (10, 0), (12, 0), (13, 0), (14, 35), (14, 50))] == ["PRE_OPEN", "ATO", "CONTINUOUS", "LUNCH", "CONTINUOUS", "ATC", "CLOSED"]


def test_t_plus_2_5_state_transitions_and_fee_tax_math(env):
    b = env.make()
    (buy,), fills = env.session(b, "2025-07-21", "10:00", OrderRequest("AAA", "BUY", 900, "LO", 20.0))
    assert buy.status == "NEW" and len(fills) == 1
    f = fills[0]
    assert (f.quantity, f.price, f.gross, f.fee, f.tax) == (900, 20.0, 18_000_000, 27_000, 0)       # buy fee 0.15%
    assert b.get_account_summary().cash_total == 100_000_000 - 18_027_000
    p = b.get_positions()[0]
    assert (p.total_qty, p.sellable_qty, p.pending_settlement, p.next_settle_at) == (900, 0, 900, "2025-07-23T13:00:00")

    (t1,), _ = env.session(b, "2025-07-22", "10:00", OrderRequest("AAA", "SELL", 900, "LO", 20.0))  # T+1: nothing sellable
    assert t1.status == "REJECTED" and "T+2.5" in t1.reason
    env.md.set_asof("2025-07-22")
    env.clock.set(at(WED, "11:00"))                                                                  # T+2 morning: still locked
    assert b.place_order(OrderRequest("AAA", "SELL", 900, "LO", 20.5)).status == "REJECTED"
    assert b.get_positions()[0].sellable_qty == 0
    env.clock.set(at(WED, "12:59"))
    assert b.get_positions()[0].sellable_qty == 0
    env.clock.set(at(WED, "13:00"))                                                                  # T+2 13:00: released
    p = b.get_positions()[0]
    assert (p.sellable_qty, p.pending_settlement) == (900, 0)
    sell = b.place_order(OrderRequest("AAA", "SELL", 900, "LO", 21.0))
    assert sell.status == "NEW"
    assert b.place_order(OrderRequest("AAA", "SELL", 100, "LO", 21.0)).status == "REJECTED"         # already locked by the open sell order
    env.md.set_asof(WED)
    (s,) = b.match_session(WED)
    assert (s.gross, s.fee, s.tax) == (18_900_000, 28_350, 18_900)                                   # 0.15% fee + 0.10% tax on gross sell value
    assert s.realized_pnl == 18_900_000 - 28_350 - 18_900 - 18_027_000 == 825_750
    env.clock.set(at(WED, "15:00"))
    a = b.get_account_summary()
    assert (a.cash_total, a.cash_pending, a.cash_settled) == (100_825_750, 18_852_750, 81_973_000)  # proceeds wait for T+2
    assert a.nav == 100_825_750 and b.get_positions() == []
    env.clock.set(at("2025-07-25", "09:00"))
    a = b.get_account_summary()
    assert (a.cash_pending, a.cash_settled) == (0, 100_825_750)
    assert b.violations() == []


def test_unsettled_cash_as_buying_power_is_configurable(env):
    for allowed, expected in ((True, 100_825_750), (False, 81_973_000)):
        env.clock.set(at("2025-07-18", "09:00"))                                  # the account is opened (and funded) before the first session
        b = env.make(buy_with_unsettled_cash=allowed)
        env.session(b, "2025-07-21", "10:00", OrderRequest("AAA", "BUY", 900, "LO", 20.0))
        env.session(b, WED, "13:30", OrderRequest("AAA", "SELL", 900, "LO", 21.0))
        env.clock.set(at(WED, "15:00"))
        assert b.get_account_summary().buying_power == expected


def test_slippage_scales_with_order_size_and_partial_fill(env):
    assert vn.slippage_bps(1_000, 100_000) == 6 and vn.slippage_bps(10_000, 100_000) == 15 and vn.slippage_bps(10 ** 9, 100_000) == 100
    b = env.make()
    (liquid, thin), fills = env.session(b, "2025-07-21", "14:35", OrderRequest("AAA", "BUY", 500, "ATC"), OrderRequest("BBB", "BUY", 500, "ATC"))
    assert liquid.status == thin.status == "NEW"
    a, t = fills
    assert (a.quantity, a.price, a.slippage_cost) == (500, 20.05, 25_000)        # 5.5 bps on 20.00 rounds up to the next 0.05 tick
    assert (t.quantity, t.price, t.slippage_cost) == (200, 20.1, 20_000)         # 30 bps; fill capped at 10% of the 2,000-share session
    o = b.get_order_status(thin.order_id)
    assert (o["status"], o["filled_qty"]) == ("PARTIAL", 200) and "expired" in o["reason"]


def test_limit_not_reached_and_ato_without_open_expire(env):
    b = env.make()
    (far, ato, late_ato), fills = env.session(b, "2025-07-21", "08:50", OrderRequest("AAA", "BUY", 100, "LO", 19.0), OrderRequest("AAA", "BUY", 100, "ATO"), OrderRequest("AAA", "BUY", 100, "ATO"))
    assert fills == []
    assert b.get_order_status(far.order_id)["reason"] == "price not reached"
    assert b.get_order_status(ato.order_id)["reason"] == "no open price in the data source"       # never invent an opening price
    env.clock.set(at("2025-07-22", "10:00"))
    assert "does not accept ATO" in b.place_order(OrderRequest("AAA", "BUY", 100, "ATO")).reason
    env.clock.set(at("2025-07-22", "15:00"))
    assert "CLOSED" in b.place_order(OrderRequest("AAA", "BUY", 100, "LO", 20.0)).reason
    env.clock.set(at("2025-07-26", "10:00"))
    assert b.place_order(OrderRequest("AAA", "BUY", 100, "LO", 20.0)).reason == "not a trading day"
    c = b.place_order(OrderRequest("AAA", "BUY", 100, "LO", 20.0))
    assert b.cancel_order(c.order_id).status == "REJECTED"


def test_risk_guardrails(env):
    b = env.make()
    (short, big, ok, more), _ = env.session(b, "2025-07-21", "10:00", OrderRequest("AAA", "SELL", 100, "LO", 20.0), OrderRequest("AAA", "BUY", 1000, "LO", 20.0),
                                            OrderRequest("AAA", "BUY", 500, "LO", 20.0), OrderRequest("AAA", "BUY", 500, "LO", 20.0))
    assert "short selling is not allowed" in short.reason
    assert "exceed 20% of NAV" in big.reason                                     # 20,030,000 > 20% of 100,000,000
    assert ok.status == "NEW" and "exceed 20% of NAV" in more.reason             # the open order counts towards the limit
    (r,), _ = env.session(env.make(cash_reserve_floor=0.9), "2025-07-21", "10:00", OrderRequest("AAA", "BUY", 900, "LO", 20.0))
    assert "cash reserve floor" in r.reason
    (r,), _ = env.session(env.make(max_position_weight=2.0, cash_reserve_floor=0.0), "2025-07-21", "10:00", OrderRequest("AAA", "BUY", 6000, "LO", 20.0))
    assert "insufficient buying power" in r.reason


def test_daily_drawdown_stop_blocks_new_buys(env):
    b = env.make(max_daily_drawdown=0.01)
    env.session(b, "2025-07-21", "10:00", OrderRequest("CCC", "BUY", 900, "LO", 20.0))
    _, _ = env.session(b, "2025-07-22", "10:00")                                 # CCC closes at the floor: NAV -1.29%
    assert b.nav_history()[-1]["daily_return"] < -0.01
    (r,), _ = env.session(b, WED, "10:00", OrderRequest("AAA", "BUY", 100, "LO", 20.0))
    assert r.status == "REJECTED" and "daily drawdown stop" in r.reason


def test_ledger_reconciles(env):
    b = env.make()
    env.md.set_asof("2025-07-18")
    env.clock.set(at("2025-07-21", "10:00"))
    assert b.place_order(OrderRequest("AAA", "BUY", 900, "LO", 20.0)).status == "NEW"
    assert "does not accept ATC" in b.place_order(OrderRequest("BBB", "BUY", 500, "ATC")).reason      # ATC orders exist only in the closing auction
    env.clock.set(at("2025-07-21", "14:35"))
    assert b.place_order(OrderRequest("BBB", "BUY", 500, "ATC")).status == "NEW"
    env.md.set_asof("2025-07-21")
    assert len(b.match_session("2025-07-21")) == 2
    env.session(b, WED, "13:30", OrderRequest("AAA", "SELL", 500, "LO", 21.0))
    env.clock.set(at(WED, "15:00"))
    fills, acct = b.get_trade_history(), b.get_account_summary()
    cash = 100_000_000 - sum(f.gross + f.fee for f in fills if f.side == "BUY") + sum(f.gross - f.fee - f.tax for f in fills if f.side == "SELL")
    assert acct.cash_total == cash
    assert acct.nav == cash + sum(p.market_value for p in b.get_positions()) == b.nav_history()[-1]["nav"]
    assert {p.symbol: p.total_qty for p in b.get_positions()} == {"AAA": 400, "BBB": 200}
    assert isinstance(b, BrokerInterface) and b.mode == "PAPER_DEMO" and b.violations() == []


def test_market_data_refuses_to_look_ahead(env):
    env.md.set_asof("2025-07-21")
    assert env.md.bar("AAA", "2025-07-21")["close"] == 20.0
    assert env.md.last_close("AAA") == ("2025-07-21", 20.0)
    assert env.md.history("AAA", "2025-07-21", 3)[-1][0] == "2025-07-21"
    for call in (lambda: env.md.bar("AAA", "2025-07-22"), lambda: env.md.history("AAA", WED, 5), lambda: env.md.index_close(WED), lambda: env.md.ref_price("AAA", "2025-07-24")):
        with pytest.raises(LeakageError):
            call()
    assert env.md.violations == 4
    assert env.md.ref_price("AAA", "2025-07-22") == 20.0                          # tomorrow's reference price is today's close: allowed


# ---------- live-trading lock ----------
def unlock_material(tmp_path, ready=True):
    keys = {"LIVE_UNLOCK_KEY_OWNER": "owner-secret", "LIVE_UNLOCK_KEY_RISK": "risk-secret"}
    unlock = tmp_path / "live_unlock.json"
    unlock.write_text(json.dumps({k: hashlib.sha256(v.encode()).hexdigest() for k, v in keys.items()}))
    card = tmp_path / "scorecard.json"
    card.write_text(json.dumps({"generated_at": dt.datetime.now().isoformat(), "READY_FOR_SSI_INTEGRATION": ready}))
    return keys, unlock, card


SSI_ENV = {"SSI_TRADING_CONSUMER_ID": "x", "SSI_TRADING_CONSUMER_SECRET": "x", "SSI_TRADING_ACCOUNT": "x", "SSI_TRADING_PRIVATE_KEY_PATH": "x", "SSI_TRADING_TWO_FACTOR_TYPE": "PIN"}


def test_safety_constants_are_locked():
    assert safety.TRADING_MODE == "PAPER_DEMO" and safety.LIVE_TRADING_ENABLED is False


def test_live_stub_refuses_even_with_every_flag_key_and_scorecard(tmp_path):
    keys, unlock, card = unlock_material(tmp_path)
    env = keys | SSI_ENV | {"LIVE_TRADING_ENABLED": "true", "TRADING_MODE": "LIVE", "SSI_TRADING_EXECUTION_ENABLED": "true"}
    ok, reasons = safety.live_unlock_status(card, env, unlock)
    assert not ok and len(reasons) == 1 and "code lock" in reasons[0]             # env flags cannot lift the code lock
    stub = SSIFastConnectBrokerStub(card, env=env, unlock_file=unlock)
    assert isinstance(stub, BrokerInterface)
    calls = (lambda: stub.place_order(OrderRequest("AAA", "BUY", 100, "LO", 20.0)), stub.get_account_summary, stub.get_positions, lambda: stub.get_quote("AAA"),
             lambda: stub.cancel_order("1"), lambda: stub.get_order_status("1"), stub.get_trade_history)
    for call in calls:
        with pytest.raises(safety.LiveTradingLockedError):
            call()


def test_unlock_needs_code_change_both_keys_and_ready_scorecard(tmp_path, monkeypatch):
    monkeypatch.setattr(safety, "TRADING_MODE", "LIVE")
    monkeypatch.setattr(safety, "LIVE_TRADING_ENABLED", True)
    keys, unlock, card = unlock_material(tmp_path)
    order = OrderRequest("AAA", "BUY", 100, "LO", 20.0)
    for missing in keys:                                                          # one key alone is never enough
        ok, reasons = safety.live_unlock_status(card, {k: v for k, v in keys.items() if k != missing}, unlock)
        assert not ok and missing in reasons[0]
    assert not safety.live_unlock_status(card, keys | {"LIVE_UNLOCK_KEY_RISK": "wrong"}, unlock)[0]
    _, _, not_ready = unlock_material(tmp_path / "..", ready=False) if False else unlock_material(tmp_path, ready=False)
    with pytest.raises(safety.LiveTradingLockedError, match="READY_FOR_SSI_INTEGRATION"):
        SSIFastConnectBrokerStub(not_ready, env=keys | SSI_ENV, unlock_file=unlock).place_order(order)
    _, _, card = unlock_material(tmp_path)
    stale = json.loads(card.read_text()) | {"generated_at": "2020-01-01T00:00:00"}
    card.write_text(json.dumps(stale))
    assert "days old" in safety.live_unlock_status(card, keys, unlock)[1][0]
    _, _, card = unlock_material(tmp_path)
    assert safety.live_unlock_status(card, keys, unlock) == (True, [])
    with pytest.raises(safety.LiveTradingLockedError, match="configuration incomplete"):
        SSIFastConnectBrokerStub(card, config=SSIConfig(), env=keys, unlock_file=unlock).place_order(order)
    with pytest.raises(NotImplementedError):                                      # every gate open: still no transport, so nothing can be sent
        SSIFastConnectBrokerStub(card, env=keys | SSI_ENV, unlock_file=unlock).place_order(order)
