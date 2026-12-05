"""Indian indices, USD/INR, Salesforce and IBJA bullion benchmarks."""
from datetime import date, time

from core import fmt

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
IBJA_URL = "https://api.dharun.dev/v1/bullion"

INSTRUMENTS = [
    {"symbol": "^NSEI", "name": "Nifty 50", "kind": "index"},
    {"symbol": "^BSESN", "name": "Sensex", "kind": "index"},
    {"symbol": "INR=X", "name": "USD / INR", "kind": "fx"},
    {"symbol": "CRM", "name": "Salesforce (NYSE)", "kind": "us_stock"},
]


def _spark(values):
    return fmt.sparkline(values, 280, 56)


def _yahoo(ctx, inst):
    if ctx.demo:
        raw = ctx.fixture(
            f"yahoo_{inst['symbol'].strip('^').replace('=', '_')}.json"
        )
    else:
        raw = ctx.get_json(
            CHART.format(symbol=inst["symbol"]),
            params={"range": "1mo", "interval": "1d"},
            headers={"Accept": "application/json"},
            retries=1,
        )

    res = raw["chart"]["result"][0]
    closes = [
        c for c in res["indicators"]["quote"][0]["close"]
        if c is not None
    ]
    if not closes:
        raise ValueError("No historical prices returned")

    price = res["meta"].get("regularMarketPrice") or closes[-1]
    prev = closes[-2] if len(closes) >= 2 else (
        res["meta"].get("chartPreviousClose") or closes[-1]
    )
    change = price - prev
    pct = change / prev * 100 if prev else 0

    decimals = 4 if inst["kind"] == "fx" else 2
    currency = (
        "₹" if inst["kind"] == "fx"
        else "$" if inst["kind"] == "us_stock"
        else ""
    )

    return {
        "name": inst["name"],
        "value": currency + fmt.indian(price, decimals),
        "change": ("+" if change >= 0 else "−")
                  + fmt.indian(abs(change), decimals),
        "pct": f"{'+' if pct >= 0 else '−'}{abs(pct):.2f}%",
        "up": change >= 0,
        "unit": "USD" if inst["kind"] == "us_stock" else "",
        "expiry": "",
        "spark_svg": _spark(closes[-22:]),
    }


def _ibja_rates(ctx):
    headers = {"Accept": "application/json"}

    raw = ctx.get_json(
        IBJA_URL,
        headers=headers,
        retries=1,
    )

    payload = raw.get("data") or {}
    rate_date = date.fromisoformat(str(payload["date"]))
    rates = payload.get("rates") or []

    def select_rate(metal):
        candidates = [
            r for r in rates
            if str(r.get("metal", "")).lower() == metal
            and str(r.get("purity", "")) == "999"
        ]

        if not candidates:
            raise RuntimeError(
                f"IBJA did not return a 999-purity {metal} rate"
            )

        candidates.sort(
            key=lambda r: (
                1 if str(r.get("session", "")).upper() == "PM" else 0
            )
        )
        return candidates[-1]

    def fetch_history(metal):
        history_raw = ctx.get_json(
            IBJA_URL + "/history",
            params={
                "metal": metal,
                "purity": "999",
                "days": 30,
            },
            headers=headers,
            retries=1,
        )

        history_payload = history_raw.get("data") or {}
        observations = history_payload.get("rates") or []

        observations.sort(
            key=lambda r: (
                str(r.get("date", "")),
                1 if str(r.get("session", "")).upper() == "PM" else 0,
            )
        )

        return [
            float(r["rupees"])
            for r in observations
            if r.get("rupees") is not None
        ]

    gold = select_rate("gold")
    silver = select_rate("silver")

    return {
        "date": rate_date,
        "session": str(
            gold.get("session") or silver.get("session") or "latest"
        ).upper(),
        "gold": gold,
        "silver": silver,
        "history_gold": fetch_history("gold"),
        "history_silver": fetch_history("silver"),
    }


def _ibja_row(metal, rate, rate_date, history):
    price = float(rate["rupees"])
    change = float(rate.get("change") or 0)
    previous = price - change
    pct = change / previous * 100 if previous > 0 else 0

    if metal == "gold":
        label, unit = "IBJA Gold 999", "₹ / 10 g"
    else:
        label, unit = "IBJA Silver 999", "₹ / kg"

    session = str(rate.get("session") or "Latest").upper()

    return {
        "name": label,
        "value": "₹" + fmt.indian(price, 0),
        "change": ("+" if change >= 0 else "−")
                  + fmt.indian(abs(change), 0),
        "pct": f"{'+' if pct >= 0 else '−'}{abs(pct):.2f}%",
        "up": change >= 0,
        "unit": unit,
        "expiry": (
            f"IBJA {session} · {rate_date.strftime('%d %b %Y')}"
        ),
        "spark_svg": _spark(history or [price]),
    }


def fetch(ctx):
    rows, errors = [], []

    for inst in INSTRUMENTS:
        try:
            rows.append(_yahoo(ctx, inst))
        except Exception as e:
            errors.append(inst["name"])
            ctx.log(f"markets: {inst['name']} unavailable: {e}")

    ibja_date = None
    bullion = None

    try:
        bullion = _ibja_rates(ctx)
        ibja_date = bullion["date"]
        rows.append(_ibja_row("gold", bullion["gold"], ibja_date, bullion["history_gold"]))
        rows.append(_ibja_row("silver", bullion["silver"], ibja_date, bullion["history_silver"]))
    except Exception as e:
        errors.extend(["IBJA Gold", "IBJA Silver"])
        ctx.log(f"markets: IBJA bullion unavailable: {e}")

    now = ctx.now
    open_now = (
        now.weekday() < 5
        and time(9, 15) <= now.time() <= time(15, 30)
    )

    if ibja_date is not None:
        ibja_session = (
            next(
                (r.get("session") for r in rows if r["name"] == "IBJA Gold 999"),
                None,
            )
            or "latest"
        ).upper()
        if ibja_date == now.date():
            session = f"IBJA {ibja_session} · today"
        else:
            session = (
                f"IBJA latest · {ibja_session} · "
                f"{ibja_date.strftime('%d %b %Y')}"
            )
    else:
        session = "Market open" if open_now else "Last close"

    return {
        "available": bool(rows),
        "rows": rows,
        "missing": errors,
        "session": session,
    }


def tile(data):
    rows = data["rows"]
    first = rows[0]
    rest = [
        f"{r['name']} {r['value']} {r['pct']}"
        for r in rows[1:]
    ]

    return {
        "heading": f"{first['name']} · {data['session']}",
        "value": first["value"],
        "suffix": first["pct"],
        "sub": rest[0] if rest else None,
        "context": rest[1] if len(rest) > 1 else None,
    }
