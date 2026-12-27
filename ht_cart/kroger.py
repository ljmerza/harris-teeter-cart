"""Product details from Kroger's public API (developer.kroger.com), used when
the site refuses its own product request (Akamai 403, seen 2026-12-27).

Stdlib only. Products are returned in the shape the site uses, so parse.py has
one code path. API shape as seen 2026-12-27 (GET /v1/products):

  data[]  productId (gtin13), description, brand, categories[],
          images[]{perspective, sizes[]{size, url}},
          items[0].{size, price{regular, promo, expirationDate.value}},
          aisleLocations[]{number, description, side, bayNumber, shelfNumber}

Prices and aisles only come back with filter.locationId (division + store).
"""

import base64
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime
from urllib.parse import urlencode

API = "https://api.kroger.com/v1"
BATCH = 50


class KrogerError(Exception):
    """The API could not be used. The message is safe to show on the page."""


def configured():
    return bool(
        os.environ.get("KROGER_CLIENT_ID") and os.environ.get("KROGER_CLIENT_SECRET")
    )


def location_id(captures):
    """The selected store ('09700123'), from the store and division the cart page
    puts on its own requests, else the profile's preferred store."""
    for cap in reversed(captures):
        url = cap.get("url") or ""
        store = re.search(r"filter\.store=(\d{5})(?!\d)", url)
        division = re.search(r"filter\.division=(\d{3})(?!\d)", url)
        if store and division:
            return division[1] + store[1]
    for cap in captures:
        if "/customer-profile/v1/profile" not in (cap.get("url") or ""):
            continue
        profile = ((cap.get("body") or {}).get("data") or {}).get("profile") or {}
        for banner in profile.get("bannerSpecificDetails") or []:
            loc = (banner.get("preferredStore") or {}).get("locationId")
            if loc:
                return loc
    return None


def _call(path, headers, data=None):
    req = urllib.request.Request(
        API + path, data=data, headers={"Accept": "application/json", **headers}
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        with e:
            raise KrogerError(f"Kroger API answered {e.code}") from None
    except (OSError, ValueError) as e:
        raise KrogerError(f"Kroger API failed: {type(e).__name__}") from None


def _token():
    pair = f"{os.environ['KROGER_CLIENT_ID']}:{os.environ['KROGER_CLIENT_SECRET']}"
    body = _call(
        "/connect/oauth2/token",
        {
            "Authorization": "Basic " + base64.b64encode(pair.encode()).decode(),
            "Content-Type": "application/x-www-form-urlencoded",
        },
        urlencode(
            {"grant_type": "client_credentials", "scope": "product.compact"}
        ).encode(),
    )
    return body["access_token"]


def _dollars(v):
    # promo is missing or 0 when the item isn't on sale
    return {"defaultDescription": f"${v:.2f}"} if v else None


def _promo(price):
    """The sale price plus `endsOn`, its last day in local time (the site's own
    shape has no end date that we know of). Year 9999 means no end."""
    promo = _dollars(price.get("promo"))
    if promo:
        try:
            end = datetime.fromisoformat(price["expirationDate"]["value"])
        except (KeyError, TypeError, ValueError):
            return promo
        if end.year < 9999:
            promo["endsOn"] = end.astimezone().date().isoformat()
    return promo


def to_site_shape(p):
    item = (p.get("items") or [{}])[0]
    price = item.get("price") or {}
    return {
        "id": p.get("productId"),
        "item": {
            "description": p.get("description"),
            "brand": {"name": p.get("brand")},
            "customerFacingSize": item.get("size"),
            "images": [
                {"perspective": img.get("perspective"), **size}
                for img in p.get("images") or []
                for size in img.get("sizes") or []
            ],
            "familyTree": {"department": {"name": (p.get("categories") or [None])[0]}},
        },
        "price": {
            "storePrices": {
                "regular": _dollars(price.get("regular")),
                "promo": _promo(price),
            }
        },
        "location": {
            "locations": [
                {
                    "aisle": {
                        "number": loc.get("number"),
                        "description": loc.get("description"),
                        "side": loc.get("side"),
                    },
                    "bayInAisle": loc.get("bayNumber"),
                    "physicalShelfNumber": loc.get("shelfNumber"),
                }
                for loc in p.get("aisleLocations") or []
            ]
        },
    }


def products(gtins, location):
    """gtin13 -> product in the site's shape. Unknown items are left out."""
    auth = {"Authorization": f"Bearer {_token()}"}
    out = {}
    for i in range(0, len(gtins), BATCH):
        query = urlencode(
            {
                "filter.productId": ",".join(gtins[i : i + BATCH]),
                "filter.locationId": location,
                "filter.limit": BATCH,
            }
        )
        for p in _call(f"/products?{query}", auth).get("data") or []:
            if p.get("productId"):
                out[p["productId"]] = to_site_shape(p)
    return out
