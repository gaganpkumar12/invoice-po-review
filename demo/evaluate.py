"""Submit labeled PDFs through HTTP and score the asynchronous worker's stored results."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import time
from urllib.request import Request, urlopen
from uuid import NAMESPACE_URL, uuid5, uuid4

HERE = Path(__file__).resolve().parent
BASE = os.getenv("REVIEW_URL","http://127.0.0.1:8000")


def call(path, method="GET", body=None, headers=None):
    req = Request(BASE+path, data=body, method=method, headers=headers or {})
    with urlopen(req,timeout=20) as res:
        return json.load(res)


def put(path,body):
    call(path,"PUT",json.dumps(body).encode(),{"Content-Type":"application/json"})


def upload(filename):
    boundary = uuid4().hex
    pdf = (HERE/"corpus"/filename).read_bytes()
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="pdf"; filename="{filename}"\r\n'
            'Content-Type: application/pdf\r\n\r\n').encode() + pdf + f"\r\n--{boundary}--\r\n".encode()
    headers = {"Content-Type":"multipart/form-data; boundary="+boundary,
               "Idempotency-Key":str(uuid5(NAMESPACE_URL,"ledgerdesk.synthetic.v1/"+filename))}
    return call("/api/documents","POST",body,headers)["id"]


def evaluate():
    for po, received in (("PO-4507",10),("PO-4510",3)):
        put("/api/orders/"+po,dict(supplier="Atlas Supply",currency="USD",
                                   lines={"BOLT42":{"units":10,"unit_cents":1000},"NUT24":{"units":10,"unit_cents":250}}))
        for sku, units in (("BOLT42",received),("NUT24",10)):
            put(f"/api/orders/{po}/receipts/{sku}",{"units":units})
    correct, missed, extra = Counter(), [], []
    required, expected = 0, 0
    gold = json.loads((HERE/"labels.json").read_text())
    for label in gold:
        doc_id = upload(label["file"])
        for _ in range(320):
            doc = call("/api/documents/"+doc_id)
            if doc["state"] not in ("QUEUED","PROCESSING"):
                break
            time.sleep(.5)
        if not doc["extracted"]:
            raise RuntimeError(f"{label['file']}: {doc['state']} {doc['failure']}")
        inv = doc["extracted"]
        for page in range(1,inv["pages"]+1):
            with urlopen(f"{BASE}/documents/{doc_id}/page/{page}.png",timeout=30) as preview:
                assert preview.read(8) == b"\x89PNG\r\n\x1a\n", "Evidence preview missing"
        for name, value in label["fields"].items():
            if name == "lines":
                actual = [{k:line[k] for k in ("sku","quantity","unit_cents")} for line in inv[name]]
            else:
                actual = inv[name]["value"]
            correct[name] += actual == value
        found = {f["code"] for f in doc["findings"]}
        target = set(label["findings"])
        missed.extend([label["file"],code] for code in sorted(target-found))
        extra.extend([label["file"],code] for code in sorted(found-target))
        required += bool(found)
        expected += len(target)
    return dict(invoices=len(gold),field_accuracy={k:{"correct":v,"total":len(gold),"percent":round(100*v/len(gold),1)}
                    for k,v in correct.items()},expected_findings=expected,missed_mismatches=missed,
                additional_findings=extra,required_review=required)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check",action="store_true",help="Fail the demo on missed labels or field regressions")
    args = parser.parse_args()
    report = evaluate()
    print(json.dumps(report,indent=2))
    if args.check and (report["missed_mismatches"] or any(m["correct"]!=m["total"] for m in report["field_accuracy"].values())):
        raise SystemExit(1)
