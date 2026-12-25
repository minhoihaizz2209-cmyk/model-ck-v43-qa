"""Broker port (hexagonal architecture). Strategy, risk, scheduler and reports depend only on this interface and these data contracts.

Units everywhere: prices in thousand VND (as on Vietnamese price boards), money in VND, quantities in shares.
"""
import abc
import dataclasses as dc
import datetime as dt
from typing import Optional

SIDES = ("BUY", "SELL")
ORDER_TYPES = ("LO", "ATO", "ATC")
ORDER_STATUSES = ("NEW", "PARTIAL", "FILLED", "CANCELLED", "REJECTED", "EXPIRED")


class BrokerError(Exception):
    pass


@dc.dataclass(frozen=True)
class OrderRequest:
    symbol: str
    side: str                      # BUY | SELL
    quantity: int
    order_type: str = "LO"         # LO needs price; ATO / ATC take the auction price
    price: Optional[float] = None  # thousand VND
    tag: Optional[str] = None      # free text linking the order to a signal or forecast


@dc.dataclass(frozen=True)
class OrderResult:
    order_id: Optional[str]
    status: str                    # NEW | REJECTED ...
    reason: Optional[str] = None
    quantity: int = 0
    price: Optional[float] = None


@dc.dataclass(frozen=True)
class Quote:
    symbol: str
    exchange: str
    reference: float
    ceiling: float
    floor: float
    last: float
    as_of: str                     # session date of `last`
    is_stale: bool


@dc.dataclass(frozen=True)
class Position:
    symbol: str
    total_qty: int
    sellable_qty: int
    pending_settlement: int
    avg_price: float
    market_price: Optional[float]
    market_value: int
    unrealized_pnl: int
    next_settle_at: Optional[str]


@dc.dataclass(frozen=True)
class AccountSummary:
    mode: str
    cash_total: int
    cash_settled: int
    cash_pending: int
    buying_power: int
    market_value: int
    nav: int
    as_of: str


@dc.dataclass(frozen=True)
class Fill:
    order_id: str
    trade_date: str
    symbol: str
    side: str
    quantity: int
    price: float
    gross: int
    fee: int
    tax: int
    slippage_cost: int
    realized_pnl: Optional[int]


class BrokerInterface(abc.ABC):
    mode = "ABSTRACT"

    @abc.abstractmethod
    def get_account_summary(self) -> AccountSummary: ...

    @abc.abstractmethod
    def get_positions(self) -> list: ...

    @abc.abstractmethod
    def get_quote(self, symbol: str) -> Quote: ...

    @abc.abstractmethod
    def place_order(self, request: OrderRequest) -> OrderResult: ...

    @abc.abstractmethod
    def cancel_order(self, order_id: str) -> OrderResult: ...

    @abc.abstractmethod
    def get_order_status(self, order_id: str) -> dict: ...

    @abc.abstractmethod
    def get_trade_history(self, since: Optional[dt.date] = None) -> list: ...
