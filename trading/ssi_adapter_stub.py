"""SSIFastConnectBrokerStub: the Month-2 plug-in point. INACTIVE. STATUS: UNVERIFIED_OR_OFFLINE.

What is here: the same BrokerInterface as the paper broker, the configuration schema, the neutral data contracts and the live-trading guard.
What is deliberately NOT here: any SSI order endpoint, header or payload field. SSI publishes no sandbox for the V2 trading API, orders need an
RSA-SHA256 signature, and nothing was ever tested with real credentials, so writing those details now would be guessing (see SSI_INTEGRATION_REPORT.md).
Month-2 work is confined to SSITransport below: strategy, risk, scheduler and reports already talk to BrokerInterface only.
"""
import dataclasses as dc
import os
from typing import Optional, Protocol

from . import safety
from .broker_base import AccountSummary, BrokerInterface, OrderRequest, OrderResult, Quote

TRADING_BASE_URL = "https://fc-tradeapi.ssi.com.vn"       # verified against SSI documentation only (SSI_INTEGRATION_REPORT.md), never called


@dc.dataclass(frozen=True)
class SSIConfig:
    """Everything the live adapter will need. Values come from .env; the private key stays in a file outside the repository."""
    consumer_id: str = ""
    consumer_secret: str = ""
    account: str = ""
    private_key_path: str = ""
    two_factor_type: str = ""          # PIN or OTP, as chosen in the SSI account
    base_url: str = TRADING_BASE_URL

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        return cls(env.get("SSI_TRADING_CONSUMER_ID", ""), env.get("SSI_TRADING_CONSUMER_SECRET", ""), env.get("SSI_TRADING_ACCOUNT", ""),
                   env.get("SSI_TRADING_PRIVATE_KEY_PATH", ""), env.get("SSI_TRADING_TWO_FACTOR_TYPE", ""))

    def missing(self):
        return [f.name for f in dc.fields(self) if not getattr(self, f.name)]


@dc.dataclass(frozen=True)
class SSIOrderEnvelope:
    """Neutral order contract handed to the transport. The transport maps it to SSI's request schema once that schema is verified."""
    request_id: str
    account: str
    symbol: str
    side: str
    order_type: str
    quantity: int
    price: Optional[float]             # thousand VND; the transport converts units


class SSITransport(Protocol):
    """The only thing left to implement in Month 2 (authentication, request signing, HTTP)."""

    def account_summary(self, account: str) -> AccountSummary: ...
    def positions(self, account: str) -> list: ...
    def quote(self, symbol: str) -> Quote: ...
    def submit(self, order: SSIOrderEnvelope) -> OrderResult: ...
    def cancel(self, account: str, order_id: str) -> OrderResult: ...
    def order_status(self, account: str, order_id: str) -> dict: ...
    def trades(self, account: str, since) -> list: ...


class SSIFastConnectBrokerStub(BrokerInterface):
    mode = "LIVE_SSI_LOCKED"

    def __init__(self, scorecard_path, config=None, transport=None, env=None, unlock_file=None):
        self.scorecard_path, self.config, self.transport, self.env, self.unlock_file = scorecard_path, config or SSIConfig.from_env(env), transport, env, unlock_file
        self._seq = 0

    def _guard(self):
        """Every call passes here first: code lock, two unlock keys and the 30-day scorecard must all hold."""
        safety.require_live(self.scorecard_path, self.env, self.unlock_file)
        if self.config.missing():
            raise safety.LiveTradingLockedError("SSI trading configuration incomplete: " + ", ".join(self.config.missing()))
        if self.transport is None:
            raise NotImplementedError("SSI transport is not implemented yet (Month-2 work: implement SSITransport and pass it in)")
        return self.transport

    def market_data_hook(self):
        """Read-only price data needs no trading unlock: it is the existing, separately-keyed SSI Data client (v43.ssi.market_data)."""
        from v43.ssi.market_data import MarketData
        return MarketData()

    def get_account_summary(self):
        return self._guard().account_summary(self.config.account)

    def get_positions(self):
        return self._guard().positions(self.config.account)

    def get_quote(self, symbol):
        return self._guard().quote(symbol)

    def place_order(self, request: OrderRequest):
        transport = self._guard()
        self._seq += 1
        return transport.submit(SSIOrderEnvelope(f"{os.getpid()}-{self._seq}", self.config.account, request.symbol, request.side, request.order_type, int(request.quantity), request.price))

    def cancel_order(self, order_id):
        return self._guard().cancel(self.config.account, order_id)

    def get_order_status(self, order_id):
        return self._guard().order_status(self.config.account, order_id)

    def get_trade_history(self, since=None):
        return self._guard().trades(self.config.account, since)
