"""Cart navigation and load retries, with a fake page (no browser, no site)."""

import contextlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ht_cart import kroger, scrape
from tests.test_parse import CART, PRODUCTS, SAVINGS


class _FakePage:
    def __init__(self, errors):
        self.errors = list(errors)
        self.gotos = []

    def goto(self, url, wait_until=None):
        self.gotos.append(url)
        if self.errors:
            raise self.errors.pop(0)

    def wait_for_load_state(self, state, timeout=None):
        pass


ABORTED = Exception("Page.goto: NS_BINDING_ABORTED")


class GotoCartTests(unittest.TestCase):
    def test_retries_once_when_aborted(self):
        page, responses = _FakePage([ABORTED]), ["stale"]
        scrape._goto_cart(page, responses)
        self.assertEqual(len(page.gotos), 2)
        self.assertEqual(responses, [])

    def test_second_abort_is_raised(self):
        page = _FakePage([ABORTED, ABORTED])
        with self.assertRaisesRegex(Exception, "NS_BINDING_ABORTED"):
            scrape._goto_cart(page, [])
        self.assertEqual(len(page.gotos), 2)

    def test_other_errors_are_not_retried(self):
        page = _FakePage([Exception("Page.goto: Timeout 35000ms exceeded")])
        with self.assertRaisesRegex(Exception, "Timeout"):
            scrape._goto_cart(page, [])
        self.assertEqual(len(page.gotos), 1)


class _Request:
    method = "GET"


class _Response:
    request = _Request()

    def __init__(self, url, status=200, body=None, ctype="application/json"):
        self.url, self.status, self._body = url, status, body
        self.headers = {"content-type": ctype}

    def json(self):
        return self._body

    def text(self):
        return self._body if isinstance(self._body, str) else json.dumps(self._body)


def _ok(cap):
    return _Response(cap["url"], body=cap["body"])


BLOCKED = _Response(PRODUCTS["url"], 403, "<html>Access Denied</html>", "text/html")
EMPTY = _Response(CART["url"], body={"data": {"carts": [{"type": "ACTIVE"}]}})


class _CartPage(_FakePage):
    """Each /cart load fires the next list of responses."""

    url = "https://www.harristeeter.com/cart"

    def __init__(self, loads):
        super().__init__([])
        self.loads, self.handlers, self.mouse = list(loads), {}, mock.Mock()

    def on(self, event, handler):
        self.handlers[event] = handler

    def goto(self, url, wait_until=None):
        super().goto(url)
        if url.endswith(".com/cart"):
            for r in self.loads.pop(0):
                self.handlers["response"](r)

    def screenshot(self, path=None, full_page=False):
        pass

    def content(self):
        return "<html></html>"


class RunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        (self.data / "cart.json").write_text('"last good"')

    def run_with(self, *loads):
        self.page = _CartPage(loads)
        with (
            mock.patch.object(scrape, "DATA_DIR", self.data),
            mock.patch.object(scrape, "_creds"),
            mock.patch.object(scrape.time, "sleep"),
            mock.patch.object(
                scrape, "Browser", lambda _: contextlib.nullcontext(self.page)
            ),
        ):
            return scrape.run()

    def saved(self):
        return json.loads((self.data / "cart.json").read_text())

    def test_good_load_is_saved_without_reload(self):
        self.run_with([_ok(CART), _ok(PRODUCTS), _ok(SAVINGS)])
        self.assertEqual(len(scrape.history.buy_again(self.data)), 5)
        self.assertEqual(self.page.loads, [])
        self.assertEqual(len(self.saved()["items"]), 5)

    def test_missing_details_reloads_once_and_recovers(self):
        self.run_with([_ok(CART), BLOCKED], [_ok(CART), _ok(PRODUCTS)])
        self.assertEqual(self.saved()["missing_details"], 0)

    def test_blocked_details_fail_and_keep_last_cart(self):
        with self.assertRaisesRegex(scrape.ScrapeError, "product details.*403"):
            self.run_with([_ok(CART), BLOCKED], [_ok(CART), BLOCKED])
        self.assertEqual(self.saved(), "last good")
        (log,) = self.data.glob("captures/*/failed-requests.json")
        self.assertIn("Access Denied", json.loads(log.read_text())[0]["body"])

    def test_api_fills_in_blocked_details_without_reload(self):
        found = {i["id"]: i for i in PRODUCTS["body"]["data"]["products"]}
        with (
            mock.patch.object(kroger, "configured", return_value=True),
            mock.patch.object(kroger, "location_id", return_value="09700123"),
            mock.patch.object(kroger, "products", return_value=found) as api,
        ):
            self.run_with([_ok(CART), BLOCKED])
        self.assertEqual(len(api.call_args.args[0]), 5)
        self.assertEqual(self.saved()["missing_details"], 0)
        self.assertIn("Shelf prices only", self.saved()["warnings"][0])

    def test_api_error_is_reported(self):
        err = kroger.KrogerError("Kroger API answered 401")
        with (
            mock.patch.object(kroger, "configured", return_value=True),
            mock.patch.object(kroger, "location_id", return_value="09700123"),
            mock.patch.object(kroger, "products", side_effect=err),
            self.assertRaisesRegex(scrape.ScrapeError, "403.*answered 401"),
        ):
            self.run_with([_ok(CART), BLOCKED], [_ok(CART), BLOCKED])
        self.assertEqual(self.saved(), "last good")

    def test_cart_that_did_not_load_fails(self):
        with self.assertRaisesRegex(scrape.ScrapeError, "did not return the cart"):
            self.run_with([], [])
        self.assertEqual(self.saved(), "last good")

    def test_empty_cart_is_not_a_failure(self):
        self.run_with([EMPTY])
        self.assertEqual(self.saved()["items"], [])


if __name__ == "__main__":
    unittest.main()
