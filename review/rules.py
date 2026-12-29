from collections import Counter
from .extract import LABELS


def match_invoice(db, doc_id, inv):
    findings = []
    def flag(code, message, evidence):
        findings.append(dict(code=code,message=message,evidence=[e.model_dump() for e in evidence]))

    for name in LABELS:
        fact = getattr(inv,name)
        if fact.value is None:
            flag("MISSING_FIELD", "Read " + name.replace("_"," ") + " from the original invoice.", fact.evidence)
        elif any(e.confidence < 55 or (e.role_score is not None and e.role_score < .78) for e in fact.evidence):
            flag("LOW_CONFIDENCE","Confirm " + name.replace("_"," ") + " against the scan.",fact.evidence)
    for e in inv.unparsed:
        flag("UNREADABLE_LINE","Inspect the unrecognized line.",[e])
    if not inv.lines:
        flag("NO_LINES","No invoice lines could be read.",[])
    for line in inv.lines:
        if line.evidence.confidence < 55:
            flag("LOW_CONFIDENCE","Check the invoice line against the scan.",[line.evidence])
    if inv.supplier.value and inv.number.value:
        key = tuple(" ".join(x.upper().split()) for x in (inv.supplier.value,inv.number.value))
        first = db.execute("""
            insert into invoice_identity values(%s,%s,%s) on conflict do nothing returning first_document
            """,(*key,doc_id)).fetchone()
        if first is None:
            prior = db.execute("select first_document from invoice_identity where supplier=%s and number=%s",key).fetchone()
            if prior["first_document"] != doc_id:
                flag("DUPLICATE","Supplier and invoice number already seen on " + str(prior["first_document"]),inv.number.evidence)
    if inv.total_cents.value is not None and inv.lines:
        subtotal = sum(line.quantity*line.unit_cents for line in inv.lines)
        if subtotal != int(inv.total_cents.value):
            flag("TOTAL","Line extensions sum to " + str(subtotal) + " minor units.",inv.total_cents.evidence)
    po = db.execute("select * from purchase_order where id=%s",(inv.po.value,)).fetchone()
    if not po:
        flag("UNKNOWN_PO","No matching purchase order.",inv.po.evidence)
        return findings
    for field in ("supplier","currency"):
        fact = getattr(inv,field)
        if fact.value and fact.value.casefold() != po[field].casefold():
            flag("PO_"+field.upper(),"Purchase order specifies " + po[field] + ".",fact.evidence)
    received = {r["sku"]:r["units"] for r in db.execute("select * from receipt where po=%s",(po["id"],))}
    quantities = Counter()
    for line in inv.lines:
        quantities[line.sku] += line.quantity
        order_line = po["lines"].get(line.sku)
        if order_line is None:
            flag("UNKNOWN_SKU","SKU absent from purchase order.",[line.evidence])
        elif line.unit_cents != order_line["unit_cents"]:
            flag("PRICE",f"PO unit price is {order_line['unit_cents']} minor units.",[line.evidence])
    for sku, qty in quantities.items():
        evidence = [l.evidence for l in inv.lines if l.sku==sku]
        if sku in po["lines"] and qty > po["lines"][sku]["units"]:
            flag("ORDER_QUANTITY",f"{qty} units invoiced against {po['lines'][sku]['units']} ordered.",evidence)
        if qty > received.get(sku,0):
            flag("RECEIPT_QUANTITY",f"{qty} units invoiced against {received.get(sku,0)} received.",evidence)
    return findings


def lock_order(db, po):
    # Lock the key even if no order or receipt exists yet. All API writers participate.
    if po is not None:
        db.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))", (po,))


def review_basis(db, inv):
    po = inv.po.value
    lock_order(db, po)
    order = db.execute("select revision from purchase_order where id=%s", (po,)).fetchone()
    receipts = {line.sku: None for line in inv.lines}
    for row in db.execute("select sku,units,revision from receipt where po=%s", (po,)):
        if row["sku"] in receipts:
            receipts[row["sku"]] = dict(units=row["units"], revision=row["revision"])
    return dict(order_revision=order["revision"] if order else None, receipts=receipts)
