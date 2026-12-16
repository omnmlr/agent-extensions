"""Independent expected behavior. The Express case intentionally starts red."""

import unittest

from pricing import quote
from quote_form import QuoteForm


class QuoteAcceptance(unittest.TestCase):
    def test_independent_pricing_rule(self):
        self.assertEqual(quote("Ground", 2), 800)
        self.assertEqual(quote("Express", 2), 2000)

    def test_selected_service_and_price(self):
        for selected, expected in (("Ground", ("Ground", 800)), ("Express", ("Express", 2000))):
            with self.subTest(selected=selected):
                form = QuoteForm()
                form.select(selected)
                form.submit()
                self.assertEqual(form.result, expected)


if __name__ == "__main__":
    unittest.main()
