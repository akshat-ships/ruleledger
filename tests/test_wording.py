"""Is a rewrite only a wording change? (M48b): a declaration that unlocks a shortcut is checked, never trusted."""

import unittest

from ruleledger.domain.wording import meaning_difference

REFUSED = [
    ('Invoices over ₹5 lakh need CFO approval.', 'Invoices under ₹5 lakh need CFO approval.', '"over" becomes "under"'),
    ('Invoices over Rs 5 lakh need CFO approval.', 'Invoices above Rs 5 lakh need CFO approval.', '"over" becomes "above"'),
    ('Pay within 45 days.', 'Pay within 30 days.', '"45" becomes "30"'),
    ('Invoices over 5 lakh need two approvals.', 'Invoices over 50 lakh need two approvals.', '"5" becomes "50"'),
    ('Invoices over 5 lakh need approval.', 'Invoices over 5 crore need approval.', '"lakh" becomes "crore"'),
    ('Pay in 45 days.', 'Pay in 45 weeks.', '"days" becomes "weeks"'),
    ('Vendors must not be paid before GRN.', 'Vendors must be paid before GRN.', '"not" is dropped'),
    ('Vendors must be paid', 'Vendors must not be paid', '"not" is added'),
    ('Vendors must be paid in 30 days.', 'Vendors most be paid in 30 days.', '"must" becomes "most"'),
    ('Manager and controller approve.', 'Manager or controller approve.', '"and" becomes "or"'),
    ('Payments need two approvals.', 'Payments need one approval.', '"two" becomes "one"'),
    ('Pay within one hour.', 'Pay within four hours.', '"one" becomes "four"'),
    ('Pay half upfront.', 'Pay all upfront.', '"half" becomes "all"'),
    ('Invoices over 5 lakh need CFO sign-off.', 'Invoices over 5 lakh need CEO sign-off.', '"CFO" becomes "CEO"'),
    ('Kestrel invoices need two approvals.', 'Northwind invoices need two approvals.', '"Kestrel" becomes "Northwind"'),
    ('Ask the controller.', 'Ask the AP Controller.', '"AP" is added'),
    ('Invoices need a PO.', 'Invoices need a purchase order.', '"PO" is dropped'),  # strict on purpose
]
ALLOWED = [
    ('Invoices over ₹5,00,000 need CFO aproval.', 'Invoices over ₹5,00,000 need CFO approval.'),
    ('Recieve the goods before paying.', 'Receive the goods before paying.'),
    ('Kestral invoices need approval.', 'Kestrel invoices need approval.'),
    ('Invoices over 5 lack need approval.', 'Invoices over 5 lakh need approval.'),
    ('Northwind price tolerance is 3%.', 'The price tolerance for Northwind is 3%.'),
    ('Invoices need a PO', 'Invoices need a PO.'),
    ("You can't skip the second check.", 'You cannot skip the second check.'),
    ('The tolerance is 3.0%.', 'The tolerance is 3%.'),
    ('price tolerance is 3%. it applies to all vendors.', 'Price tolerance is 3%. It applies to all vendors.'),
    ('Pay in 45 days.', 'Pay in 45 day.'),
]


class WordingTests(unittest.TestCase):
    def test_a_change_of_meaning_is_named(self):
        for old, new, why in REFUSED:
            with self.subTest(old=old, new=new):
                self.assertEqual(meaning_difference(old, new), why)

    def test_spelling_punctuation_and_word_order_are_only_wording(self):
        for old, new in ALLOWED:
            with self.subTest(old=old, new=new):
                self.assertIsNone(meaning_difference(old, new))


if __name__ == '__main__':
    unittest.main()
