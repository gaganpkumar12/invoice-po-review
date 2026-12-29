"""Run after demo/evaluate.py --check against a disposable database only."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import NAMESPACE_URL, uuid5, uuid4
from time import monotonic, sleep
from psycopg.types.json import Jsonb
from review.db import connect
from review.extract import Invoice
from review.rules import lock_order, match_invoice, review_basis
from review.web import app


def missing_receipt_race(template):
    """Create an independent synthetic review before either dependency exists."""
    doc = uuid4()
    po = "TEST-" + str(doc)
    inv = Invoice.model_validate(template["extracted"])
    inv.number.value = str(doc)
    inv.po.value = po
    with connect() as db:
        db.execute("""
            insert into document(id,filename,pdf,state,extracted)
            select %s,'synthetic-race.pdf',pdf,'REVIEW',%s from document where id=%s
            """, (doc, Jsonb(inv.model_dump()), template["id"]))
        basis = review_basis(db, inv)
        assert basis["order_revision"] is None
        db.execute("update document set findings=%s,review_basis=%s where id=%s",
                   (Jsonb(match_invoice(db, doc, inv)), Jsonb(basis), doc))

    path = "/documents/" + str(doc)
    client = app.test_client()
    order = dict(supplier="Atlas Supply", currency="USD", lines={"BOLT42":dict(units=10,unit_cents=1000)})
    assert client.put("/api/orders/" + po, json=order).status_code == 200
    def decide(version):
        return app.test_client().post(path + "/decision", data=dict(
            reviewer="Test", decision="approve", note="Checked", review_version=version))
    assert decide(1).status_code == 409
    assert client.get("/api" + path).get_json()["review_basis"]["receipts"]["BOLT42"] is None
    with ThreadPoolExecutor(1) as pool:
        with connect() as writer:
            lock_order(writer, po)
            writer.execute("insert into receipt(po,sku,units) values(%s,'BOLT42',10)", (po,))
            attempt = pool.submit(decide, 2)
            deadline = monotonic() + 8
            while not writer.execute("""
                select exists(select from pg_stat_activity
                  where pg_backend_pid() = any(pg_blocking_pids(pid))) as blocked
                """).fetchone()["blocked"]:
                assert monotonic() < deadline, "Decision never waited for receipt writer"
                writer.execute("select pg_stat_clear_snapshot()")
                sleep(.02)
        paused = attempt.result(timeout=8)
        assert paused.status_code == 409 and "missing → 10 units" in paused.text
    latest = client.get("/api" + path).get_json()
    assert latest["state"] == "MATCHED" and latest["reviewer"] is None
    assert client.put("/api/orders/" + po, json=order).status_code == 200
    assert decide(3).status_code == 302 and decide(3).status_code == 409
    print("Missing order and concurrent first receipt both invalidated review. One fresh approval committed.")


def main():
    client = app.test_client()
    doc = str(uuid5(NAMESPACE_URL, "ledgerdesk.synthetic.v1/01-clean.pdf"))
    path = "/documents/" + doc
    receipt = "/api/orders/PO-4507/receipts/BOLT42"
    def read():
        return client.get("/api" + path).get_json()

    initial = read()
    missing_receipt_race(initial)
    assert initial["state"] == "MATCHED"
    version = initial["review_version"]
    assert f'name="review_version" value="{version}"' in client.get(path).text
    form = dict(decision="approve", reviewer="Alex", note="verify <quantity>", review_version=version)
    assert client.put(receipt, json={"units": 0}).status_code == 200
    paused = client.post(path + "/decision", data=form)
    assert paused.status_code == 409 and "10 → 0 units" in paused.text
    assert "4 units invoiced against 0 received" in paused.text
    assert "verify &lt;quantity&gt;" in paused.text
    assert client.post(path + "/decision", data=form).status_code == 409
    updated = read()
    assert updated["state"] == "REVIEW" and updated["reviewer"] is None
    assert updated["review_version"] == version + 1
    print("10 → 0 units. Both stale tabs blocked. Draft retained. Four billed against zero received.")
    # Even a change that returns to the same quantity must invalidate the form.
    form.update(review_version=version + 1)
    for units in (10, 0):
        assert client.put(receipt, json={"units": units}).status_code == 200
    assert client.post(path + "/decision", data=form).status_code == 409
    assert read()["review_version"] == version + 2
    assert client.put(receipt, json={"units": 0}).status_code == 200
    assert client.put(receipt.replace("BOLT42", "NUT24"), json={"units": 9}).status_code == 200
    barrier = Barrier(2)
    def race(name):
        other = app.test_client()
        barrier.wait(timeout=5)
        return other.post(path + "/decision", data=dict(form, reviewer=name,
                          review_version=version + 2, decision="reject")).status_code
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(race, ["Anna", "Bob"])) == [302, 409]
    assert read()["state"] == "REJECTED"
    print("Changed and restored quantity blocked. Identical retry and unrelated SKU ignored. One of two reviewers committed.")


if __name__ == "__main__":
    main()
