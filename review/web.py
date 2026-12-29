from io import BytesIO
from uuid import uuid4, UUID

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, url_for
from PIL import ImageDraw
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, ValidationError
import pypdfium2 as pdfium

from .db import connect
from .extract import render, Invoice
from .rules import lock_order, match_invoice, review_basis

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024


class OrderLine(BaseModel):
    units: int = Field(gt=0)
    unit_cents: int = Field(ge=0)


class Order(BaseModel):
    supplier: str = Field(min_length=1,max_length=200)
    currency: str = Field(pattern="^[A-Z]{3}$")
    lines: dict[str,OrderLine] = Field(min_length=1)


class Receipt(BaseModel):
    units: int = Field(ge=0)


@app.errorhandler(ValidationError)
def invalid(error):
    return jsonify(error=str(error)), 400


@app.put("/api/orders/<po>")
def order(po):
    payload = Order.model_validate(request.get_json())
    with connect() as db:
        lock_order(db, po)
        db.execute("""
            insert into purchase_order(id,supplier,currency,lines) values(%s,%s,%s,%s) on conflict(id) do update set
            supplier=excluded.supplier,currency=excluded.currency,lines=excluded.lines,
            revision=purchase_order.revision+1
            where (purchase_order.supplier,purchase_order.currency,purchase_order.lines)
                  is distinct from (excluded.supplier,excluded.currency,excluded.lines)
            """,(po,payload.supplier,payload.currency,Jsonb(payload.model_dump()["lines"])))
    return {"id":po}


@app.put("/api/orders/<po>/receipts/<sku>")
def receipt(po,sku):
    units = Receipt.model_validate(request.get_json()).units
    with connect() as db:
        lock_order(db, po)
        row = db.execute("select lines from purchase_order where id=%s",(po,)).fetchone()
        if row is None or sku not in row["lines"]:
            abort(404)
        db.execute("""
            insert into receipt(po,sku,units) values(%s,%s,%s) on conflict(po,sku)
            do update set units=excluded.units,revision=receipt.revision+1
            where receipt.units is distinct from excluded.units
            """,(po,sku,units))
    return {"sku":sku,"received":units}


@app.post("/documents")
@app.post("/api/documents")
def upload():
    file = request.files.get("pdf")
    if not file:
        abort(400,"Choose a PDF")
    pdf = file.read()
    if not pdf.startswith(b"%PDF-"):
        abort(400,"PDF header required")
    key = request.headers.get("Idempotency-Key")
    try:
        doc_id = UUID(key) if key else uuid4()
    except ValueError:
        abort(400,"Idempotency-Key must be a UUID")
    with connect() as db:
        new = db.execute("insert into document(id,filename,pdf) values(%s,%s,%s) on conflict do nothing returning id",
                         (doc_id,(file.filename or "invoice.pdf")[:180],pdf)).fetchone()
        if new is None and not db.execute("select pdf=%s as same from document where id=%s",(pdf,doc_id)).fetchone()["same"]:
            abort(409,"Upload key already used for another PDF")
    if request.path.startswith("/api"):
        return {"id":str(doc_id)},202
    return redirect(url_for("detail",doc_id=doc_id))


def document(doc_id):
    with connect() as db:
        row = db.execute("""
            select id,filename,state,attempts,created_at,extracted,findings,failure,decision_note,reviewer,review_version,review_basis
            from document where id=%s
            """,(doc_id,)).fetchone()
    return row or abort(404)


@app.get("/api/documents/<uuid:doc_id>")
def status(doc_id):
    return document(doc_id)


@app.get("/")
def queue():
    with connect() as db:
        rows = db.execute("""
            select id,filename,state,created_at,extracted->'number'->>'value' as number,
            extracted->'supplier'->>'value' as supplier,jsonb_array_length(findings) as flags
            from document order by (state='REVIEW') desc,created_at desc limit 200
            """).fetchall()
    return render_template("queue.html",rows=rows)


@app.get("/documents/<uuid:doc_id>")
def detail(doc_id):
    return render_template("detail.html",doc=document(doc_id))


@app.get("/documents/<uuid:doc_id>/page/<int:page>.png")
def preview(doc_id,page):
    with connect() as db:
        row = db.execute("select pdf,extracted,findings from document where id=%s",(doc_id,)).fetchone()
    if not row or not row["extracted"] or not 1<=page<=row["extracted"]["pages"]:
        abort(404)
    doc = pdfium.PdfDocument(bytes(row["pdf"]))
    try:
        img = render(doc,page-1).convert("RGB")
    finally:
        doc.close()
    overlay = ImageDraw.Draw(img,"RGBA")
    for finding in row["findings"]:
        for ev in finding["evidence"]:
            if ev["page"] == page:
                l,t,r,b = ev["box"]
                overlay.rectangle((l*img.width,t*img.height,r*img.width,b*img.height),
                                  fill=(255,186,42,75),outline=(190,102,12,230),width=2)
    img.thumbnail((1100,1500))
    buf = BytesIO()
    img.save(buf,format="PNG")
    buf.seek(0)
    return send_file(buf,mimetype="image/png",max_age=0)


@app.post("/documents/<uuid:doc_id>/decision")
def decide(doc_id):
    state = {"approve":"APPROVED","reject":"REJECTED"}.get(request.form.get("decision"))
    who = request.form.get("reviewer","").strip()
    note = request.form.get("note","").strip()
    if not state or not 1<=len(who)<=160 or not 1<=len(note)<=2000:
        abort(400,"Decision, reviewer and reason required")
    with connect() as db:
        row = db.execute("""
            select id,extracted,review_version,review_basis from document
            where id=%s and state in ('REVIEW','MATCHED') for update
            """, (doc_id,)).fetchone()
        if not row:
            abort(409,"Document is unavailable for decision")
        inv = Invoice.model_validate(row["extracted"])
        basis = review_basis(db, inv)
        previous = row["review_basis"]
        if previous != basis:
            findings = match_invoice(db, doc_id, inv)
            db.execute("""
                update document set state=%s,findings=%s,review_basis=%s,review_version=review_version+1
                where id=%s
                """, ("REVIEW" if findings else "MATCHED", Jsonb(findings), Jsonb(basis), doc_id))
        elif request.form.get("review_version", type=int) == row["review_version"]:
            db.execute("""
                update document set state=%s,reviewer=%s,decision_note=%s,decided_at=now() where id=%s
                """, (state, who, note, doc_id))
            return redirect(url_for("detail",doc_id=doc_id))
    # Commit the refresh even when rejecting the submitted decision.
    return render_template("detail.html", doc=document(doc_id), stale=True,
                           previous=previous, draft=note, who=who), 409
