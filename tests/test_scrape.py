"""Cart navigation retry, with a fake page (no browser, no site)."""

import unittest

from ht_cart import scrape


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


if __name__ == "__main__":
    unittest.main()
