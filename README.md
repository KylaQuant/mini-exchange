# Mini Exchange

![tests](https://github.com/KylaQuant/mini-exchange/actions/workflows/tests.yml/badge.svg)

A simulated stock exchange: an order-matching engine with a REST API, a SQLite database and a live web page. Buy and sell orders are matched the way real exchanges do it, by **price, then time**.

**Live demo:** _link added after deployment_ · **API docs:** `/docs` on the live site

Fictional companies (ACME, ZETA), simulated prices, no real money.

## What it does

- **Limit orders** trade at the best available prices for as long as they cross the spread; whatever is left rests on the order book.
- **Market orders** take whatever liquidity is available; any unfilled remainder is cancelled.
- **Partial fills** on both sides, **cancels**, and a live **order book** (best bid, best ask, spread, depth) and **trade history** per symbol.
- Every order and trade is stored in SQLite, and the order book is **rebuilt from the database** after a restart.

### Example: price-time priority

| Resting sell orders | Incoming order | Result |
|---|---|---|
| #1 sell 5 @ 100.00 (first), #2 sell 5 @ 100.00 (second), #3 sell 5 @ 99.50 | buy 8 @ 100.00 | 5 @ 99.50 from #3 (best price first), then 3 @ 100.00 from #1 (earlier order first); #2 is untouched |

The buyer pays the resting order's price, never more than their limit.

## Architecture

```mermaid
flowchart LR
    B[Web page] -- HTTP / JSON --> A[FastAPI REST API]
    A -- one order at a time --> E[Matching engine<br/>order books in memory]
    A -- every change --> S[(SQLite<br/>orders, trades)]
    S -- rebuild after restart --> E
```

| Layer | File | Job |
|---|---|---|
| Matching engine | `exchange/engine.py` | Order book and matching logic; no web or database code, so it is easy to test |
| Storage | `exchange/storage.py` | SQL schema, saving orders and trades in one transaction, loading open orders |
| API | `exchange/api.py` | Validation, HTTP endpoints, locking, demo data |
| Web page | `exchange/static/index.html` | Order book ladder, order form, trade tape (plain HTML and JavaScript) |

## API

| Method | Endpoint | What it does |
|---|---|---|
| `POST` | `/api/orders` | Place an order: `{"symbol": "ACME", "side": "buy", "type": "limit", "price": 100.25, "quantity": 10}`. Returns the order and any trades. |
| `GET` | `/api/orders/{id}` | Look up an order |
| `DELETE` | `/api/orders/{id}` | Cancel a resting order (`409` if it's already filled or cancelled) |
| `GET` | `/api/book/{symbol}?depth=10` | Order book: price levels, best bid and ask, spread |
| `GET` | `/api/trades/{symbol}?limit=50` | Most recent trades |
| `GET` | `/api/symbols` | Symbols you can trade |
| `GET` | `/api/health` | Health check |

Interactive docs (Swagger UI) are generated automatically at `/docs`.

## Design decisions

- **Prices are integers.** Prices are stored in ticks of 0.01, so there are no floating-point rounding errors, and the API rejects prices finer than one cent.
- **Fast best-price lookup.** Each side of the book keeps a heap of price levels (best price in O(log n)) and a first-in-first-out queue of orders at each price (time priority). Empty levels are dropped from the heap lazily.
- **One order matched at a time.** A lock makes each match-and-save atomic, so two requests can't fill the same resting order.
- **The database is the record, memory is the working copy.** Finished orders are removed from memory and kept only in SQLite, so memory grows with open orders, not with history.
- **Input validation** with Pydantic: limit orders need a price, market orders must not have one, quantities and prices must be positive.
- **Demo guard rails:** fictional symbols, a cap of 2,000 open orders per symbol, and a demo book seeded on first start.

## Tests

38 automated tests (`pytest`) run on every push with GitHub Actions:

- **Engine:** price priority, time priority at the same price, partial fills on both sides, market orders sweeping several price levels, cancels, depth aggregation, invalid orders.
- **API:** every endpoint, validation errors (`422`), unknown symbols (`404`), cancel conflicts (`409`), and that the book survives a restart from the database.

## Run it yourself

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest                                   # run the tests
uvicorn exchange.main:app --reload       # then open http://127.0.0.1:8000
```

With Docker:

```bash
docker build -t mini-exchange .
docker run -p 8000:8000 mini-exchange
```

## Deployment

Deployed on Render's free tier as a Python web service:

- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn exchange.main:app --host 0.0.0.0 --port $PORT`

On the free tier the service sleeps after 15 minutes without traffic, so the first visit can take up to a minute, and its disk is temporary, so the exchange resets to the demo book when it restarts.

## Limitations and next steps

- No user accounts or authentication, so there is no self-trade prevention and anyone can cancel any order.
- One process with an in-memory book; scaling out would need a single matching process per symbol behind a queue.
- The web page polls every few seconds; a WebSocket feed would push updates instantly.
- Only limit and market orders; stop orders and time-in-force options (IOC, FOK) are natural additions.
- SQLite on Render's free tier is temporary; a hosted PostgreSQL database would make history permanent.

## Project structure

```
exchange/
  engine.py        matching engine
  storage.py       SQLite storage
  api.py           FastAPI app
  main.py          entry point
  static/index.html
tests/
  test_engine.py
  test_api.py
.github/workflows/tests.yml
Dockerfile
pyproject.toml     pytest settings
requirements.txt
requirements-dev.txt
```

## Author

Mikaela Sowah · MSc Computer Science, Queen Mary University of London · [GitHub](https://github.com/KylaQuant)
