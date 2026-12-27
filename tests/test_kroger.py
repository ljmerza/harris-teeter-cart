"""Kroger API client, with the network call faked."""

import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

from ht_cart import kroger, parse
from tests.test_parse import CART

SALE = {
    "regular": 3.59,
    "promo": 3,
    "expirationDate": {"value": "2026-12-30T16:00:00Z", "timezone": "Z"},
}
# Trimmed copy of a real /v1/products entry (2026-12-27).
MILK = {
    "productId": "0007203673805",
    "description": "Harris Teeter 2% Reduced Fat Milk",
    "brand": "Harris Teeter",
    "categories": ["Dairy"],
    "images": [
        {"perspective": "front", "sizes": [{"size": "medium", "url": "m/milk"}]}
    ],
    "items": [{"size": "1 gal", "price": SALE}],
    "aisleLocations": [
        {
            "number": "60",
            "description": "DAIRY",
            "side": "B",
            "bayNumber": "02",
            "shelfNumber": "3",
        }
    ],
}
CHICKEN = {
    "productId": "0020898900000",
    "description": "Chicken",
    "categories": ["Meat & Seafood"],
    "items": [{"size": "1 lb", "price": {"regular": 6.99, "promo": 0}}],
    "aisleLocations": [],
}


class KrogerTests(unittest.TestCase):
    def test_builds_the_same_item_as_the_site(self):
        extra = {MILK["productId"]: kroger.to_site_shape(MILK)}
        items = {i["upc"]: i for i in parse.build([CART], extra)["items"]}
        milk = items["0007203673805"]
        self.assertEqual(milk["name"], "Harris Teeter 2% Reduced Fat Milk")
        self.assertEqual((milk["price"], milk["regular_price"]), ("$3.00", "$3.59"))
        self.assertEqual((milk["size"], milk["image"]), ("1 gal", "m/milk"))
        self.assertEqual(parse.aisle_label(milk), "Dairy")
        self.assertEqual(milk["location"]["bay"], "02")

    def test_sale_end_date(self):
        extra = {MILK["productId"]: kroger.to_site_shape(MILK)}
        items = {i["upc"]: i for i in parse.build([CART], extra)["items"]}
        self.assertEqual(items["0007203673805"]["sale_ends"], "2026-12-30")
        forever = {**SALE, "expirationDate": {"value": "9999-12-31T00:00:00Z"}}
        self.assertNotIn("endsOn", kroger._promo(forever))
        self.assertIsNone(kroger._promo({"regular": 3.59}))

    def test_rough_total(self):
        items = [
            {"price": "$2.49", "quantity": 2},
            {"price": "2 For $8.00", "quantity": 1},
            {"price": None, "quantity": 1},
        ]
        self.assertEqual(parse.rough_total(items), ("$4.98", 2))

    def test_no_sale_and_no_aisle(self):
        p = kroger.to_site_shape(CHICKEN)
        self.assertEqual(parse._price(p), ("$6.99", None))
        self.assertEqual(p["location"]["locations"], [])

    def test_location_from_page_requests_then_profile(self):
        page = {"url": "https://x/a?filter.store=00123&filter.division=097"}
        profile = {
            "url": "https://x/atlas/v1/customer-profile/v1/profile",
            "body": {
                "data": {
                    "profile": {
                        "bannerSpecificDetails": [
                            {"preferredStore": {"locationId": "09700999"}}
                        ]
                    }
                }
            },
        }
        self.assertEqual(kroger.location_id([page, profile]), "09700123")
        self.assertEqual(kroger.location_id([profile]), "09700999")
        self.assertIsNone(kroger.location_id([CART]))

    def test_large_carts_are_split(self):
        gtins = [f"{n:013d}" for n in range(60)]
        sizes = []

        def call(path, headers, data=None):
            q = parse_qs(urlparse(path).query)
            ids = q["filter.productId"][0].split(",")
            sizes.append(len(ids))
            return {"data": [{"productId": i} for i in ids]}

        with (
            mock.patch.object(kroger, "_token", return_value="t"),
            mock.patch.object(kroger, "_call", call),
        ):
            self.assertEqual(sorted(kroger.products(gtins, "09700123")), gtins)
        self.assertEqual(sizes, [50, 10])


if __name__ == "__main__":
    unittest.main()
