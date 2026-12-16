import pytest

from exchange.engine import (
    BUY, CANCELLED, FILLED, LIMIT, MARKET, OPEN, PARTIAL, SELL, MatchingEngine,
)


@pytest.fixture
def engine():
    return MatchingEngine(["ACME"])


def test_limit_order_rests_when_nothing_to_match(engine):
    order, trades = engine.submit("ACME", BUY, LIMIT, 10, price=10000)
    assert trades == []
    assert order.status == OPEN
    assert engine.books["ACME"].best_bid() == 10000


def test_no_trade_when_prices_do_not_cross(engine):
    engine.submit("ACME", SELL, LIMIT, 10, price=10100)
    order, trades = engine.submit("ACME", BUY, LIMIT, 10, price=10000)
    assert trades == []
    book = engine.books["ACME"]
    assert (book.best_bid(), book.best_ask()) == (10000, 10100)


def test_crossing_order_trades_at_resting_price(engine):
    engine.submit("ACME", SELL, LIMIT, 10, price=10000)
    order, trades = engine.submit("ACME", BUY, LIMIT, 10, price=10200)
    assert len(trades) == 1
    assert trades[0].price == 10000        # buyer gets the better, resting price
    assert order.status == FILLED


def test_better_price_fills_first(engine):
    engine.submit("ACME", SELL, LIMIT, 5, price=10100)
    cheap, _ = engine.submit("ACME", SELL, LIMIT, 5, price=10000)
    _, trades = engine.submit("ACME", BUY, LIMIT, 5, price=10100)
    assert trades[0].sell_order_id == cheap.id
    assert trades[0].price == 10000


def test_same_price_fills_in_time_order(engine):
    first, _ = engine.submit("ACME", SELL, LIMIT, 5, price=10000)
    second, _ = engine.submit("ACME", SELL, LIMIT, 5, price=10000)
    _, trades = engine.submit("ACME", BUY, LIMIT, 5, price=10000)
    assert trades[0].sell_order_id == first.id
    assert first.status == FILLED and second.status == OPEN


def test_partial_fill_leaves_remainder_on_book(engine):
    engine.submit("ACME", SELL, LIMIT, 4, price=10000)
    order, trades = engine.submit("ACME", BUY, LIMIT, 10, price=10000)
    assert sum(t.quantity for t in trades) == 4
    assert order.status == PARTIAL and order.remaining == 6
    assert engine.books["ACME"].best_bid() == 10000
    assert engine.books["ACME"].best_ask() is None


def test_resting_order_partially_filled(engine):
    resting, _ = engine.submit("ACME", SELL, LIMIT, 10, price=10000)
    engine.submit("ACME", BUY, LIMIT, 3, price=10000)
    assert resting.status == PARTIAL and resting.remaining == 7


def test_market_order_sweeps_levels_and_cancels_rest(engine):
    engine.submit("ACME", SELL, LIMIT, 5, price=10000)
    engine.submit("ACME", SELL, LIMIT, 5, price=10100)
    order, trades = engine.submit("ACME", BUY, MARKET, 15)
    assert [(t.price, t.quantity) for t in trades] == [(10000, 5), (10100, 5)]
    assert order.status == CANCELLED and order.remaining == 5
    assert engine.books["ACME"].best_ask() is None
    assert engine.books["ACME"].best_bid() is None   # market orders never rest


def test_market_sell_hits_best_bid(engine):
    engine.submit("ACME", BUY, LIMIT, 5, price=9900)
    engine.submit("ACME", BUY, LIMIT, 5, price=10000)
    _, trades = engine.submit("ACME", SELL, MARKET, 5)
    assert trades[0].price == 10000


def test_cancel_removes_order_from_book(engine):
    order, _ = engine.submit("ACME", BUY, LIMIT, 10, price=10000)
    engine.cancel(order.id)
    assert order.status == CANCELLED
    assert engine.books["ACME"].best_bid() is None


def test_cannot_cancel_filled_order(engine):
    engine.submit("ACME", SELL, LIMIT, 5, price=10000)
    order, _ = engine.submit("ACME", BUY, LIMIT, 5, price=10000)
    with pytest.raises(ValueError):
        engine.cancel(order.id)


def test_cancel_unknown_order(engine):
    with pytest.raises(KeyError):
        engine.cancel(999)


def test_depth_aggregates_each_price_level(engine):
    engine.submit("ACME", BUY, LIMIT, 5, price=10000)
    engine.submit("ACME", BUY, LIMIT, 7, price=10000)
    engine.submit("ACME", BUY, LIMIT, 1, price=9900)
    engine.submit("ACME", SELL, LIMIT, 2, price=10100)
    depth = engine.books["ACME"].depth()
    assert depth["bids"] == [
        {"price": 10000, "quantity": 12, "orders": 2},
        {"price": 9900, "quantity": 1, "orders": 1},
    ]
    assert depth["asks"] == [{"price": 10100, "quantity": 2, "orders": 1}]


@pytest.mark.parametrize("kwargs", [
    dict(side="hold", order_type=LIMIT, quantity=1, price=100),
    dict(side=BUY, order_type="stop", quantity=1, price=100),
    dict(side=BUY, order_type=LIMIT, quantity=0, price=100),
    dict(side=BUY, order_type=LIMIT, quantity=1, price=None),
    dict(side=BUY, order_type=MARKET, quantity=1, price=100),
])
def test_invalid_orders_rejected(engine, kwargs):
    with pytest.raises(ValueError):
        engine.submit("ACME", **kwargs)


def test_unknown_symbol(engine):
    with pytest.raises(KeyError):
        engine.submit("NOPE", BUY, LIMIT, 1, price=100)


def test_heap_skips_emptied_levels(engine):
    a, _ = engine.submit("ACME", BUY, LIMIT, 1, price=10100)
    engine.submit("ACME", BUY, LIMIT, 1, price=10000)
    engine.cancel(a.id)
    assert engine.books["ACME"].best_bid() == 10000


def test_readme_example(engine):
    first, _ = engine.submit("ACME", SELL, LIMIT, 5, price=10000)
    second, _ = engine.submit("ACME", SELL, LIMIT, 5, price=10000)
    cheaper, _ = engine.submit("ACME", SELL, LIMIT, 5, price=9950)
    _, trades = engine.submit("ACME", BUY, LIMIT, 8, price=10000)
    assert [(t.sell_order_id, t.price, t.quantity) for t in trades] == [
        (cheaper.id, 9950, 5), (first.id, 10000, 3)]
    assert second.remaining == 5
