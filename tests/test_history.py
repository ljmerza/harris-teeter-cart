"""History database and its pages (no browser, no site, no API)."""

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from ht_cart import history, kroger, scrape, web

MON, WED = date(2026, 12, 21), date(2026, 12, 23)
NEXT = date(2026, 12, 28)


def _item(upc="1", name="Juice", price="$4.00", was="$5.79", ends="2026-12-29"):
    return {
        "upc": upc,
        "name": name,
        "brand": "Simply",
        "size": "52 fl oz",
        "image": None,
        "quantity": 1,
        "price": price,
        "regular_price": was,
        "sale_ends": ends,
    }


def _cart(*items):
    return {"items": list(items), "location_id": "09700123"}


def _product(upc, regular, promo=None):
    price = {"regular": regular, "promo": promo}
    return kroger.to_site_shape({"productId": upc, "items": [{"price": price}]})


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for p in (
            mock.patch.object(scrape, "DATA_DIR", self.dir),
            mock.patch.object(kroger, "configured", return_value=True),
        ):
            p.start()
            self.addCleanup(p.stop)

    def test_same_week_counts_once(self):
        for day in (MON, WED, NEXT):
            history.record_cart(self.dir, _cart(_item()), day)
        (i,) = history.buy_again(self.dir, NEXT)
        self.assertEqual((i["weeks"], i["last_week"]), (2, "2026-12-28"))

    def test_items_without_details_are_skipped(self):
        history.record_cart(self.dir, _cart(_item(upc="9", name="9")), MON)
        self.assertEqual(history.buy_again(self.dir, MON), [])

    def test_sale_is_over_after_its_last_day(self):
        history.record_cart(self.dir, _cart(_item()), MON)
        sale = [
            history.buy_again(self.dir, d)[0]["on_sale"]
            for d in (date(2026, 12, 29), date(2026, 12, 30))
        ]
        self.assertEqual(sale, [True, False])

    def test_daily_check_runs_once_and_finds_a_new_low(self):
        history.record_cart(self.dir, _cart(_item()), MON)
        found = {"1": _product("1", 5.79, 3.50)}
        with mock.patch.object(kroger, "products", return_value=found) as api:
            self.assertEqual(history.check_prices(self.dir, WED), 1)
            self.assertIsNone(history.check_prices(self.dir, WED))
        api.assert_called_once_with(["1"], "09700123")
        (i,) = history.buy_again(self.dir, WED)
        self.assertEqual((i["price"], i["on_sale"], i["lowest"]), (3.5, True, True))

    def test_failed_check_is_retried(self):
        history.record_cart(self.dir, _cart(_item()), MON)
        err = kroger.KrogerError("Kroger API answered 500")
        with mock.patch.object(kroger, "products", side_effect=[err, {}]) as api:
            with self.assertRaises(kroger.KrogerError):
                history.check_prices(self.dir, WED)
            history.check_prices(self.dir, WED)
        self.assertEqual(api.call_count, 2)

    def test_no_check_before_the_first_cart(self):
        with mock.patch.object(kroger, "products") as api:
            self.assertIsNone(history.check_prices(self.dir, WED))
        api.assert_not_called()

    def test_price_changes_merge_equal_days(self):
        for day, price in ((MON, "$4.00"), (WED, "$4.00"), (NEXT, "$3.50")):
            history.record_cart(self.dir, _cart(_item(price=price)), day)
        _, runs = history.price_changes(self.dir, "1")
        self.assertEqual(
            [(r["first"], r["last"], r["price"]) for r in runs],
            [("2026-12-28", "2026-12-28", 3.5), ("2026-12-21", "2026-12-23", 4.0)],
        )

    def test_pages(self):
        self.assertIn("Nothing yet", web._render_buy_again())
        sale = _item(ends=None)
        plain = _item(upc="2", name="Milk <1 gal>", price="$3.59", was=None, ends=None)
        history.record_cart(self.dir, _cart(sale, plain), MON)
        page = web._render_buy_again()
        self.assertLess(page.index("On sale now"), page.index("Juice"))
        self.assertLess(page.index("Everything else"), page.index("Milk &lt;1 gal&gt;"))
        self.assertIn("in 1 cart (week of Dec 21", page)
        history.record_cart(self.dir, _cart(sale), NEXT)
        self.assertIn("in 2 carts (latest: week of Dec 28", web._render_buy_again())
        self.assertIn("$5.79", web._render_item("1"))
        self.assertIsNone(web._render_item("nope"))


if __name__ == "__main__":
    unittest.main()
