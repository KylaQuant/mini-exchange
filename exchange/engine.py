"""Order-matching engine: a limit order book with price-time priority.

Prices are stored as integer ticks (1 tick = 0.01) so there are no
floating-point rounding errors. Each side of the book keeps:

* a dict mapping price -> FIFO queue (deque) of resting orders, and
* a heap of prices, so the best price is found in O(log n).

Empty price levels are removed from the dict straight away and dropped
from the heap lazily, the next time the best price is looked up.
"""

from __future__ import annotations

import heapq
import itertools
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

BUY, SELL = "buy", "sell"
LIMIT, MARKET = "limit", "market"
OPEN, PARTIAL, FILLED, CANCELLED = "open", "partially_filled", "filled", "cancelled"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass
class Order:
    id: int
    symbol: str
    side: str            # "buy" or "sell"
    type: str            # "limit" or "market"
    price: int | None    # ticks; None for market orders
    quantity: int
    remaining: int
    status: str = OPEN
    created_at: str = field(default_factory=now_iso)

    @property
    def is_active(self) -> bool:
        return self.status in (OPEN, PARTIAL)


@dataclass
class Trade:
    id: int
    symbol: str
    price: int           # ticks
    quantity: int
    buy_order_id: int
    sell_order_id: int
    aggressor: str       # side of the incoming order that caused the trade
    created_at: str = field(default_factory=now_iso)


class OrderBook:
    """One symbol's order book."""

    def __init__(self, symbol: str):
        self.symbol = symbol
        self.bids: dict[int, deque[Order]] = {}
        self.asks: dict[int, deque[Order]] = {}
        self._bid_heap: list[int] = []   # negated prices, so the max is on top
        self._ask_heap: list[int] = []

    # ---- best prices -------------------------------------------------
    def best_bid(self) -> int | None:
        while self._bid_heap and -self._bid_heap[0] not in self.bids:
            heapq.heappop(self._bid_heap)
        return -self._bid_heap[0] if self._bid_heap else None

    def best_ask(self) -> int | None:
        while self._ask_heap and self._ask_heap[0] not in self.asks:
            heapq.heappop(self._ask_heap)
        return self._ask_heap[0] if self._ask_heap else None

    # ---- resting orders ----------------------------------------------
    def rest(self, order: Order) -> None:
        """Put a limit order on the book without matching it."""
        levels, heap, key = (
            (self.bids, self._bid_heap, -order.price) if order.side == BUY
            else (self.asks, self._ask_heap, order.price)
        )
        if order.price not in levels:
            levels[order.price] = deque()
            heapq.heappush(heap, key)
        levels[order.price].append(order)

    def remove(self, order: Order) -> None:
        levels = self.bids if order.side == BUY else self.asks
        level = levels.get(order.price)
        if level is None:
            return
        level.remove(order)
        if not level:
            del levels[order.price]

    def open_order_count(self) -> int:
        return sum(len(q) for q in self.bids.values()) + sum(len(q) for q in self.asks.values())

    def depth(self, levels: int = 10) -> dict:
        def side(book: dict[int, deque[Order]], reverse: bool) -> list[dict]:
            prices = sorted(book, reverse=reverse)[:levels]
            return [
                {"price": p, "quantity": sum(o.remaining for o in book[p]), "orders": len(book[p])}
                for p in prices
            ]
        return {"bids": side(self.bids, True), "asks": side(self.asks, False)}


class MatchingEngine:
    """Holds one order book per symbol and matches incoming orders."""

    def __init__(self, symbols: list[str], next_order_id: int = 1, next_trade_id: int = 1):
        self.books = {s: OrderBook(s) for s in symbols}
        self.orders: dict[int, Order] = {}
        self._order_ids = itertools.count(next_order_id)
        self._trade_ids = itertools.count(next_trade_id)

    def submit(self, symbol: str, side: str, order_type: str, quantity: int,
               price: int | None = None) -> tuple[Order, list[Trade]]:
        """Match a new order against the book. Returns the order and its trades.

        Limit orders trade at the resting order's price for as long as they
        cross the spread; anything left rests on the book. Market orders take
        whatever liquidity there is; any unfilled remainder is cancelled.
        """
        if symbol not in self.books:
            raise KeyError(symbol)
        if side not in (BUY, SELL):
            raise ValueError("side must be 'buy' or 'sell'")
        if order_type not in (LIMIT, MARKET):
            raise ValueError("type must be 'limit' or 'market'")
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        if order_type == LIMIT and (price is None or price <= 0):
            raise ValueError("limit orders need a positive price")
        if order_type == MARKET and price is not None:
            raise ValueError("market orders take no price")

        book = self.books[symbol]
        order = Order(next(self._order_ids), symbol, side, order_type, price, quantity, quantity)
        self.orders[order.id] = order
        trades: list[Trade] = []

        opposite = book.asks if side == BUY else book.bids
        best = book.best_ask if side == BUY else book.best_bid

        while order.remaining > 0:
            level_price = best()
            if level_price is None:
                break
            if order_type == LIMIT and (level_price > price if side == BUY else level_price < price):
                break
            level = opposite[level_price]
            resting = level[0]
            qty = min(order.remaining, resting.remaining)
            order.remaining -= qty
            resting.remaining -= qty
            trades.append(Trade(
                id=next(self._trade_ids), symbol=symbol, price=level_price, quantity=qty,
                buy_order_id=order.id if side == BUY else resting.id,
                sell_order_id=resting.id if side == BUY else order.id,
                aggressor=side,
            ))
            if resting.remaining == 0:
                resting.status = FILLED
                level.popleft()
                if not level:
                    del opposite[level_price]
            else:
                resting.status = PARTIAL

        if order.remaining == 0:
            order.status = FILLED
        elif order_type == MARKET:
            order.status = CANCELLED          # nothing left to trade against
        else:
            order.status = PARTIAL if order.remaining < quantity else OPEN
            book.rest(order)
        return order, trades

    def cancel(self, order_id: int) -> Order:
        order = self.orders.get(order_id)
        if order is None:
            raise KeyError(order_id)
        if not order.is_active:
            raise ValueError(f"order {order_id} is already {order.status}")
        self.books[order.symbol].remove(order)
        order.status = CANCELLED
        return order

    def restore(self, order: Order) -> None:
        """Re-load a resting order (e.g. from the database) without matching it."""
        self.orders[order.id] = order
        if order.is_active and order.type == LIMIT:
            self.books[order.symbol].rest(order)
