import unittest
from review.extract import Evidence, read_fields
from review.labels import MODEL


def ev(text):
    return Evidence(page=2,box=(.1,.2,.6,.3),quote=text,confidence=98)


class StructuredExtraction(unittest.TestCase):
    def test_conflicting_candidates_abstain_and_keep_both_quotes(self):
        inv = read_fields([[ev("Vendor: West"),ev("Supplier: East")]])
        self.assertIsNone(inv.supplier.value)
        self.assertEqual([e.quote for e in inv.supplier.evidence],["Vendor: West","Supplier: East"])

    def test_unknown_role_and_unreadable_amount(self):
        self.assertIsNone(MODEL.predict("shipping instructions")[0])
        inv = read_fields([[ev("Balance due: O0.??")]])
        self.assertIsNone(inv.total_cents.value)
        self.assertEqual(inv.total_cents.evidence[0].page,2)

    def test_qty_and_minor_units(self):
        inv = read_fields([[ev("SKU  Units  Unit cost"),ev("NUT24  2  9.95"),ev("illegible item")]])
        self.assertEqual(inv.lines[0].unit_cents,995)
        self.assertEqual(inv.lines[0].quantity,2)
        self.assertEqual(len(inv.unparsed),1)
