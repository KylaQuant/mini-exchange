"""REST API for the mini exchange (FastAPI).

Run locally:  uvicorn exchange.main:app --reload
Docs:         http://127.0.0.1:8000/docs
"""

from __future__ import annotations

import os
import threading
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator

from .engine import LIMIT, MARKET, MatchingEngine, Order, Trade
from .storage import Storage

SYMBOLS = ["ACME", "ZETA"]          # fictional companies; all prices are simulated
MAX_OPEN_ORDERS_PER_SYMBOL = 2000    # keeps the public demo from being flooded
STATIC = Path(__file__).parent / "static"


# ---- request / response models ------------------------------------------
class OrderIn(BaseModel):
    symbol: str = Field(examples=["ACME"])
    side: Literal["buy", "sell"]
    type: Literal["limit", "market"] = "limit"
    price: Decimal | None = Field(default=None, gt=0, le=1_000_000, decimal_places=2,
                                  description="Required for limit orders, omitted for market orders")
    quantity: int = Field(gt=0, le=1_000_000)

    @model_validator(mode="after")
    def price_matches_type(self):
        if self.type == LIMIT and self.price is None:
            raise ValueError("limit orders need a price")
        if self.type == MARKET and self.price is not None:
            raise ValueError("market orders take no price")
        return self


class OrderOut(BaseModel):
    id: int
    symbol: str
    side: str
    type: str
    price: float | None
    quantity: int
    filled: int
    remaining: int
    status: str
    created_at: str


class TradeOut(BaseModel):
    id: int
    symbol: str
    price: float
    quantity: int
    buy_order_id: int
    sell_order_id: int
    aggressor: str
    created_at: str


class OrderResult(BaseModel):
    order: OrderOut
    trades: list[TradeOut]


class Level(BaseModel):
    price: float
    quantity: int
    orders: int


class BookOut(BaseModel):
    symbol: str
    bids: list[Level]
    asks: list[Level]
    best_bid: float | None
    best_ask: float | None
    spread: float | None


def to_price(ticks: int | None) -> float | None:
    return None if ticks is None else ticks / 100


def order_out(o: Order) -> OrderOut:
    return OrderOut(id=o.id, symbol=o.symbol, side=o.side, type=o.type, price=to_price(o.price),
                    quantity=o.quantity, filled=o.quantity - o.remaining, remaining=o.remaining,
                    status=o.status, created_at=o.created_at)


def trade_out(t: Trade) -> TradeOut:
    return TradeOut(id=t.id, symbol=t.symbol, price=to_price(t.price), quantity=t.quantity,
                    buy_order_id=t.buy_order_id, sell_order_id=t.sell_order_id,
                    aggressor=t.aggressor, created_at=t.created_at)


# ---- app ----------------------------------------------------------------
def create_app(db_path: str | None = None, seed: bool = True) -> FastAPI:
    db_path = db_path or os.environ.get("EXCHANGE_DB", "exchange.db")
    storage = Storage(db_path)
    next_order, next_trade = storage.next_ids()
    engine = MatchingEngine(SYMBOLS, next_order_id=next_order, next_trade_id=next_trade)
    for order in storage.open_orders():           # rebuild the book after a restart
        engine.restore(order)
    lock = threading.Lock()                       # one order is matched at a time

    def place(symbol: str, side: str, order_type: str, quantity: int, price_ticks: int | None):
        with lock:
            book = engine.books[symbol]
            if order_type == LIMIT and book.open_order_count() >= MAX_OPEN_ORDERS_PER_SYMBOL:
                raise HTTPException(429, "order book is full in this demo, try a market order")
            order, trades = engine.submit(symbol, side, order_type, quantity, price_ticks)
            touched = {order.id: order}
            for t in trades:
                for oid in (t.buy_order_id, t.sell_order_id):
                    touched[oid] = engine.orders[oid]
            storage.save(list(touched.values()), trades)
            for o in touched.values():            # finished orders live on in the database only
                if not o.is_active:
                    engine.orders.pop(o.id, None)
            return order, trades

    if seed and storage.count_orders() == 0:
        seed_demo_book(place)

    app = FastAPI(
        title="Mini Exchange",
        version="1.0.0",
        description="A simulated stock exchange: a limit order book with price-time priority. "
                    "Fictional symbols, simulated prices, no real money.",
    )

    def check_symbol(symbol: str) -> str:
        symbol = symbol.upper()
        if symbol not in engine.books:
            raise HTTPException(404, f"unknown symbol '{symbol}'; try one of {SYMBOLS}")
        return symbol

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/symbols")
    def symbols() -> list[str]:
        return SYMBOLS

    @app.post("/api/orders", status_code=201)
    def submit_order(body: OrderIn) -> OrderResult:
        symbol = check_symbol(body.symbol)
        ticks = None if body.price is None else int(body.price * 100)
        order, trades = place(symbol, body.side, body.type, body.quantity, ticks)
        return OrderResult(order=order_out(order), trades=[trade_out(t) for t in trades])

    @app.get("/api/orders/{order_id}")
    def get_order(order_id: int) -> OrderOut:
        with lock:
            order = engine.orders.get(order_id) or storage.get_order(order_id)
        if order is None:
            raise HTTPException(404, "order not found")
        return order_out(order)

    @app.delete("/api/orders/{order_id}")
    def cancel_order(order_id: int) -> OrderOut:
        with lock:
            if order_id not in engine.orders:
                stored = storage.get_order(order_id)
                if stored is None:
                    raise HTTPException(404, "order not found")
                raise HTTPException(409, f"order {order_id} is already {stored.status}")
            order = engine.cancel(order_id)
            storage.save([order], [])
            engine.orders.pop(order_id, None)
        return order_out(order)

    @app.get("/api/book/{symbol}")
    def book(symbol: str, depth: int = Query(10, ge=1, le=50)) -> BookOut:
        symbol = check_symbol(symbol)
        with lock:
            b = engine.books[symbol]
            d, bid, ask = b.depth(depth), b.best_bid(), b.best_ask()
        def level(x: dict) -> Level:
            return Level(price=x["price"] / 100, quantity=x["quantity"], orders=x["orders"])
        return BookOut(symbol=symbol, bids=[level(x) for x in d["bids"]], asks=[level(x) for x in d["asks"]],
                       best_bid=to_price(bid), best_ask=to_price(ask),
                       spread=None if bid is None or ask is None else round((ask - bid) / 100, 2))

    @app.get("/api/trades/{symbol}")
    def trades(symbol: str, limit: int = Query(50, ge=1, le=200)) -> list[TradeOut]:
        symbol = check_symbol(symbol)
        with lock:
            rows = storage.recent_trades(symbol, limit)
        return [trade_out(t) for t in rows]

    return app


def seed_demo_book(place) -> None:
    """Give a fresh exchange some resting orders and a few trades, so the demo isn't empty."""
    mids = {"ACME": 10000, "ZETA": 4250}          # ticks: 100.00 and 42.50
    for symbol, mid in mids.items():
        step = max(mid // 1000, 1) * 5
        for i in range(1, 7):
            qty = 20 * i + (i * 37) % 50
            place(symbol, "buy", LIMIT, qty, mid - i * step)
            place(symbol, "sell", LIMIT, qty + 10, mid + i * step)
        place(symbol, "buy", MARKET, 25, None)
        place(symbol, "sell", MARKET, 15, None)
        place(symbol, "buy", LIMIT, 30, mid + step)

