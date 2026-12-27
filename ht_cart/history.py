"""What was in past carts and what it cost, in data/history.db (SQLite).

Every good refresh records the cart; web.py also checks today's prices of those
items once a day through Kroger's API (never harristeeter.com). An item counts as
bought once per calendar week it was in a synced cart: the app can't see real
purchases, and re-syncing the same cart must not inflate the count."""

import logging
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta

from . import kroger, parse

log = logging.getLogger(__name__)

SCHEMA = """
create table if not exists item(upc text primary key, name text, brand text,
  size text, image text);
create table if not exists bought(upc text, week text, quantity real,
  primary key(upc, week));
create table if not exists price(upc text, day text, price real, regular real,
  sale_ends text, primary key(upc, day));
create table if not exists meta(key text primary key, value text);
"""


def _open(data_dir):
    db = sqlite3.connect(data_dir / "history.db", timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return closing(db)


def _dollars(text):
    """'$2.49' -> 2.49. Other price text ('2 For $8.00') has no single price."""
    m = re.fullmatch(r"\$(\d+\.\d\d)", text or "")
    return float(m[1]) if m else None


def _set_meta(db, key, value):
    db.execute("insert or replace into meta values(?,?)", (key, value))


def _get_meta(db, key):
    row = db.execute("select value from meta where key=?", (key,)).fetchone()
    return row and row["value"]


def _save_price(db, upc, fields, day):
    price = _dollars(fields.get("price"))
    if price is not None:
        db.execute(
            "insert or replace into price values(?,?,?,?,?)",
            (
                upc,
                day.isoformat(),
                price,
                _dollars(fields.get("regular_price")),
                fields.get("sale_ends"),
            ),
        )


def record_cart(data_dir, result, today=None):
    """Add a freshly synced cart. Items without details are skipped."""
    today = today or date.today()
    week = (today - timedelta(days=today.weekday())).isoformat()
    with _open(data_dir) as db, db:
        if result.get("location_id"):
            _set_meta(db, "location_id", result["location_id"])
        for i in result["items"]:
            if i["name"] == i["upc"]:
                continue
            db.execute(
                "insert or replace into item values(?,?,?,?,?)",
                (i["upc"], i["name"], i["brand"], i["size"], i["image"]),
            )
            db.execute(
                "insert into bought values(?,?,?) on conflict(upc, week) "
                "do update set quantity=max(quantity, excluded.quantity)",
                (i["upc"], week, i["quantity"]),
            )
            _save_price(db, i["upc"], i, today)


def check_prices(data_dir, today=None):
    """Record today's price of every known item, once a day. Returns how many
    were priced, or None if there was nothing to do."""
    today = today or date.today()
    if not kroger.configured():
        return None
    with _open(data_dir) as db:
        location = _get_meta(db, "location_id")
        upcs = [r["upc"] for r in db.execute("select upc from item order by upc")]
        if not (location and upcs) or _get_meta(db, "checked") == today.isoformat():
            return None
    found = kroger.products(upcs, location)
    with _open(data_dir) as db, db:
        for upc, product in found.items():
            _save_price(db, upc, parse.product_fields(product), today)
        _set_meta(db, "checked", today.isoformat())
    log.info("price check: %d of %d items", len(found), len(upcs))
    return len(found)


def buy_again(data_dir, today=None):
    """Known items, most often bought first, each with its latest price."""
    today = today or date.today()
    with _open(data_dir) as db:
        rows = db.execute(
            """select item.*, count(*) weeks, max(bought.week) last_week,
                 (select min(price) from price p where p.upc=item.upc) low,
                 (select max(price) from price p where p.upc=item.upc) high
               from item join bought using(upc) group by item.upc
               order by weeks desc, last_week desc, name collate nocase"""
        ).fetchall()
        latest = {
            r["upc"]: r
            for r in db.execute(
                """select * from price p where day=
                     (select max(day) from price q where q.upc=p.upc)"""
            )
        }
    out = []
    for r in rows:
        p = latest.get(r["upc"])
        ends = p and p["sale_ends"]
        out.append(
            {
                **dict(r),
                "price": p and p["price"],
                "regular": p and p["regular"],
                "sale_ends": ends,
                "priced_on": p and p["day"],
                "on_sale": bool(
                    p and p["regular"] and not (ends and ends < today.isoformat())
                ),
                "lowest": bool(p and p["price"] == r["low"] < r["high"]),
            }
        )
    return out


def price_changes(data_dir, upc):
    """(item, [{first, last, price, regular}]) newest first, with runs of days at
    the same price merged. (None, []) for an unknown item."""
    with _open(data_dir) as db:
        item = db.execute("select * from item where upc=?", (upc,)).fetchone()
        rows = db.execute(
            "select * from price where upc=? order by day", (upc,)
        ).fetchall()
    runs = []
    for r in rows:
        if runs and (runs[-1]["price"], runs[-1]["regular"]) == (
            r["price"],
            r["regular"],
        ):
            runs[-1]["last"] = r["day"]
        else:
            runs.append(
                {
                    "first": r["day"],
                    "last": r["day"],
                    "price": r["price"],
                    "regular": r["regular"],
                }
            )
    return (dict(item) if item else None), runs[::-1]
