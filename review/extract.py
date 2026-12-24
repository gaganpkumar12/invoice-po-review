"""Render every page and retain the OCR model's text, confidence and normalized boxes."""
import csv
from collections import defaultdict
from decimal import Decimal
from io import BytesIO, StringIO
import re
import subprocess

import pypdfium2 as pdfium
from pydantic import BaseModel, Field


class Evidence(BaseModel):
    page: int = Field(ge=1)
    box: tuple[float, float, float, float]
    quote: str
    confidence: float = Field(ge=0, le=100)


class Fact(BaseModel):
    value: str | None
    evidence: list[Evidence]


class Line(BaseModel):
    sku: str
    quantity: int = Field(gt=0)
    unit_cents: int = Field(ge=0)
    evidence: Evidence


class Invoice(BaseModel):
    supplier: Fact
    number: Fact
    po: Fact
    currency: Fact
    total_cents: Fact
    lines: list[Line]
    unparsed: list[Evidence]
    pages: int


def render(doc, index):
    page = doc[index]
    try:
        w, h = page.get_size()
        if min(w, h) <= 0 or max(w, h) > 4000:
            raise ValueError("Unsupported page dimensions")
        bitmap = page.render(scale=min(2.5, 2400 / max(w, h)))
        try:
            return bitmap.to_pil().convert("RGB")
        finally:
            bitmap.close()
    finally:
        page.close()


def ocr(image, page):
    png = BytesIO()
    image.save(png, format="PNG")
    output = subprocess.run(["tesseract","stdin","stdout","--psm","6","-l","eng","tsv"],
                            input=png.getvalue(),capture_output=True,timeout=30,check=True)
    groups = defaultdict(list)
    for word in csv.DictReader(StringIO(output.stdout.decode()), delimiter="\t", quoting=csv.QUOTE_NONE):
        if word["level"] == "5" and word["text"].strip():
            groups[(word["block_num"],word["par_num"],word["line_num"])].append(word)
    for words in groups.values():
        left = min(int(w["left"]) for w in words)
        top = min(int(w["top"]) for w in words)
        right = max(int(w["left"])+int(w["width"]) for w in words)
        bottom = max(int(w["top"])+int(w["height"]) for w in words)
        yield Evidence(page=page,box=(left/image.width,top/image.height,right/image.width,bottom/image.height),
                       quote=" ".join(w["text"] for w in words),
                       confidence=min(max(0,float(w["conf"])) for w in words))


LABELS = {
    "supplier": r"(?:supplier|vendor|billed by)",
    "number": r"(?:invoice (?:number|no\.?|id)|bill no\.?)",
    "po": r"(?:purchase order|order ref|po(?: no\.?)?)",
    "currency": r"(?:currency|currency code)",
    "total_cents": r"(?:grand total|amount due|invoice total|total due)",
}
MONEY = r"\d{1,9}(?:\.\d{2})?"
ROW = re.compile(rf"(?:Item\s+)?([A-Z][A-Z0-9-]*\d[A-Z0-9-]*)\s+(\d{{1,6}})\s+({MONEY})",re.I)


def cents(value):
    return int(Decimal(value) * 100)


def read_fields(pages):
    fields = {name:Fact(value=None,evidence=[]) for name in LABELS}
    lines, uncertain = [], []
    for page in pages:
        inside_table = False
        for evidence in page:
            text = evidence.quote.strip()
            for name, label in LABELS.items():
                match = re.fullmatch(label + r"\s*[:#]\s*(.*)",text,re.I)
                if not match:
                    continue
                value = match[1].strip()
                if name == "total_cents":
                    value = str(cents(value)) if re.fullmatch(MONEY,value) else None
                elif name == "currency":
                    value = value.upper() if re.fullmatch("[A-Za-z]{3}",value) else None
                elif not value:
                    value = None
                fact = fields[name]
                if fact.evidence and value != fact.value:
                    value = None
                fact.value = value
                fact.evidence.append(evidence)
                inside_table = False
                break
            else:
                if re.fullmatch(r"SKU\s+(?:Qty|Units)\s+Unit (?:price|cost)",text,re.I):
                    inside_table = True
                    continue
                item = ROW.fullmatch(text)
                if item and int(item[2]) > 0:
                    lines.append(Line(sku=item[1].upper(),quantity=int(item[2]),
                                      unit_cents=cents(item[3]),evidence=evidence))
                elif inside_table or text.lower().startswith("item "):
                    uncertain.append(evidence)
    return Invoice(**fields,lines=lines,unparsed=uncertain,pages=len(pages))


def extract(pdf):
    doc = pdfium.PdfDocument(pdf)
    try:
        if not 1 <= len(doc) <= 8:
            raise ValueError("Documents must contain 1 to 8 pages")
        return read_fields([list(ocr(render(doc, i),i+1)) for i in range(len(doc))])
    finally:
        doc.close()
