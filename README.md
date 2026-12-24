# Purchase order and invoice review

A local accounts-payable workbench for scanned invoices. Upload a PDF, inspect the extracted fields and source pages, compare charges with purchase orders and receipts, and record the reviewer’s decision. The demo includes eight image-only PDFs, two layouts and a two-page invoice.

### Run the workbench

Requires Docker Compose. From the repository root:

```sh
docker compose up -d --build
docker compose exec -T web python demo/evaluate.py --check
```

Open **http://localhost:8083**. Select **INV-7003** in the inbox to inspect a partial delivery. Its flagged quantity links to the source page with the matching row highlighted. The decision form records the reviewer, reason, decision and time. A matched invoice still requires a person to approve payment. No money is moved.

Use `REVIEW_PORT` to change the host port. The evaluator seeds synthetic orders and receipts, uploads each PDF through the HTTP API, waits for the worker, checks previews, then compares predictions against independently stored labels. Stable upload keys let you reopen the same cases and repeat the report. Use a fresh Compose project and database for a new model benchmark.

### Evaluation

The reference corpus includes a repeated supplier/invoice number, a partial delivery, an obscured total, a price mismatch, a total arithmetic error, and an above-order quantity. The eight documents include two clean controls.

| Scored field | Reference run |
| --- | ---: |
| Supplier | 8/8 |
| Invoice number | 8/8 |
| Purchase order | 8/8 |
| Currency | 8/8 |
| Total in minor units | 8/8 |
| Ordered list of SKU, quantity and unit price | 8/8 |

The reference run detected all 7 labeled findings, produced 0 additional findings, and routed 6 of 8 invoices to review. A correct abstention on the obscured total counts as a match to its null label. Line-item accuracy requires an exact match on every line in the document. Findings are counted per document and rule code. These figures describe this small English-language synthetic corpus.

The full machine-readable result is in [reference-report.json](demo/reference-report.json).

![Invoice reviewer showing eight units billed against three received, with the source row highlighted](docs/partial-delivery.png)

### Extraction and reconciliation

1. PostgreSQL stores the original PDF and a durable queue entry. Workers claim jobs with `SKIP LOCKED`, release the transaction during inference and fence the final write by attempt number. A six-minute lease recovers abandoned jobs. Extraction errors are retried with delay and become visible as failed cases after three failed attempts.
2. PDFium rasterizes each page. Tesseract recognizes text and supplies word-level confidence and coordinates. A local character- and word-feature TF-IDF nearest-neighbor model trained on labeled header phrases maps recognized headers to a fixed set of invoice roles. Weak or ambiguous matches abstain. Pydantic validates the structured invoice with field values, source quotes, page numbers, confidence and bounding boxes.
3. Deterministic rules compare supplier, currency, ordered and received quantities, SKU, unit price and extended totals. The worker aggregates repeated SKUs within an invoice and performs arithmetic in integer minor units. A unique supplier/number registry serializes duplicate detection. Unknown fields, unrecognized table lines and low confidence can trigger human review.
4. A single database transaction persists findings, evidence and workflow state. The review screen renders highlights from normalized coordinates on the original page.

### Service interfaces

| Endpoint | Use |
| --- | --- |
| PUT /api/orders/{id} | Supply supplier, currency and lines keyed by SKU, with units and unit_cents. |
| PUT /api/orders/{id}/receipts/{sku} | Set total received units for that order line. |
| POST /api/documents | Upload multipart field `pdf`. Optional UUID `Idempotency-Key` binds one request to its bytes. |
| GET /api/documents/{id} | Get workflow state, extraction, findings and decision. |
| GET /documents/{id} | Open the operator view. |

The examples in `demo/evaluate.py` use the same API as the demo. Run `docker compose exec web python -m unittest discover -s tests` for model and ambiguity tests. The PDF generator, human-readable source data and evaluation labels live under `demo/`; individual PDFs are ready to upload.

The demo uses one trusted local operator environment, two-decimal currencies, English headers, whole units and simple merchandise lines. Taxes, discounts, multi-invoice receipt allocation and heterogeneous supplier forms require additional modeling and labeled evaluation. The app stores review decisions and does not initiate payments.
