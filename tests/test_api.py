import pytest
from fastapi.testclient import TestClient

from exchange.api import create_app


@pytest.fixture
def db(tmp_path):
    return str(tmp_path / "test.db")


@pytest.fixture
def client(db):
    return TestClient(create_app(db, seed=False))


def order(client, **body):
    r = client.post("/api/orders", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_home_page(client):
    r = client.get("/")
    assert r.status_code == 200 and "Mini Exchange" in r.text


def test_resting_order_shows_in_book(client):
    order(client, symbol="ACME", side="buy", type="limit", price=99.5, quantity=10)
    book = client.get("/api/book/ACME").json()
    assert book["bids"] == [{"price": 99.5, "quantity": 10, "orders": 1}]
    assert book["best_bid"] == 99.5 and book["best_ask"] is None and book["spread"] is None


def test_crossing_orders_trade(client):
    sell = order(client, symbol="ACME", side="sell", type="limit", price=100, quantity=10)
    res = order(client, symbol="ACME", side="buy", type="limit", price=101, quantity=4)
    assert res["order"]["status"] == "filled"
    assert [(t["price"], t["quantity"]) for t in res["trades"]] == [(100.0, 4)]
    assert client.get(f"/api/orders/{sell['order']['id']}").json()["remaining"] == 6
    trades = client.get("/api/trades/ACME").json()
    assert len(trades) == 1 and trades[0]["aggressor"] == "buy"


def test_market_order(client):
    order(client, symbol="ZETA", side="sell", type="limit", price=42.5, quantity=5)
    res = order(client, symbol="ZETA", side="buy", type="market", quantity=8)
    assert res["order"]["filled"] == 5 and res["order"]["status"] == "cancelled"


def test_spread(client):
    order(client, symbol="ACME", side="buy", type="limit", price=99.9, quantity=1)
    order(client, symbol="ACME", side="sell", type="limit", price=100.1, quantity=1)
    assert client.get("/api/book/ACME").json()["spread"] == 0.2


def test_cancel(client):
    o = order(client, symbol="ACME", side="buy", type="limit", price=99, quantity=10)["order"]
    r = client.delete(f"/api/orders/{o['id']}")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert client.get("/api/book/ACME").json()["bids"] == []
    assert client.delete(f"/api/orders/{o['id']}").status_code == 409
    assert client.delete("/api/orders/12345").status_code == 404


@pytest.mark.parametrize("body", [
    dict(symbol="ACME", side="buy", type="limit", quantity=1),                  # limit without price
    dict(symbol="ACME", side="buy", type="market", price=10, quantity=1),       # market with price
    dict(symbol="ACME", side="buy", type="limit", price=10, quantity=0),        # zero quantity
    dict(symbol="ACME", side="buy", type="limit", price=-1, quantity=1),        # negative price
    dict(symbol="ACME", side="buy", type="limit", price=10.001, quantity=1),    # finer than 1 cent
    dict(symbol="ACME", side="hold", type="limit", price=10, quantity=1),       # bad side
])
def test_validation(client, body):
    assert client.post("/api/orders", json=body).status_code == 422


def test_unknown_symbol(client):
    r = client.post("/api/orders", json=dict(symbol="NOPE", side="buy", type="limit", price=1, quantity=1))
    assert r.status_code == 404
    assert client.get("/api/book/NOPE").status_code == 404


def test_lowercase_symbol_accepted(client):
    order(client, symbol="acme", side="buy", type="limit", price=10, quantity=1)
    assert client.get("/api/book/acme").json()["symbol"] == "ACME"


def test_book_survives_restart(db):
    first = TestClient(create_app(db, seed=False))
    order(first, symbol="ACME", side="sell", type="limit", price=100, quantity=10)
    order(first, symbol="ACME", side="buy", type="limit", price=100, quantity=3)

    second = TestClient(create_app(db, seed=False))      # a fresh process reading the same database
    book = second.get("/api/book/ACME").json()
    assert book["asks"] == [{"price": 100.0, "quantity": 7, "orders": 1}]
    res = order(second, symbol="ACME", side="buy", type="limit", price=100, quantity=7)
    assert res["order"]["status"] == "filled"
    ids = [t["id"] for t in second.get("/api/trades/ACME").json()]
    assert len(ids) == len(set(ids)) == 2                  # trade ids keep counting up after restart


def test_demo_seed(db):
    c = TestClient(create_app(db, seed=True))
    for symbol in ("ACME", "ZETA"):
        book = c.get(f"/api/book/{symbol}").json()
        assert book["bids"] and book["asks"]
        assert book["best_bid"] < book["best_ask"]
        assert c.get(f"/api/trades/{symbol}").json()
