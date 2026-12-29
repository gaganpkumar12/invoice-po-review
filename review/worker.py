import logging
import time
from psycopg.types.json import Jsonb
from .db import connect
from .extract import extract
from .rules import match_invoice, review_basis

LOG = logging.getLogger(__name__)


def next_document():
    with connect() as db:
        return db.execute("""
            with candidate as (
              select id from document where state in ('QUEUED','PROCESSING') and available_at<=now()
              order by available_at,created_at limit 1 for update skip locked
            ) update document d set state='PROCESSING',attempts=attempts+1,available_at=now()+interval '6 minutes'
            from candidate c where d.id=c.id returning d.id,d.pdf,d.attempts
            """).fetchone()


def process_one():
    row = next_document()
    if not row:
        return False
    try:
        inv = extract(bytes(row["pdf"]))
        with connect() as db:
            claim = db.execute("select id from document where id=%s and attempts=%s and state='PROCESSING' for update",
                               (row["id"],row["attempts"])).fetchone()
            if claim:
                basis = review_basis(db, inv)
                findings = match_invoice(db,row["id"],inv)
                db.execute("update document set state=%s,extracted=%s,findings=%s,review_basis=%s,failure=null where id=%s",
                           ("REVIEW" if findings else "MATCHED",Jsonb(inv.model_dump()),Jsonb(findings),Jsonb(basis),row["id"]))
    except Exception as error:
        LOG.exception("Extraction failed for %s",row["id"])
        failed = row["attempts"] >= 3
        with connect() as db:
            db.execute("""
                update document set state=%s,failure=%s,available_at=now()+make_interval(secs=>%s)
                where id=%s and attempts=%s and state='PROCESSING'
                """,("FAILED" if failed else "QUEUED",type(error).__name__,2**min(row["attempts"],5),row["id"],row["attempts"]))
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            if not process_one():
                time.sleep(.4)
        except Exception:
            LOG.exception("Worker loop will reconnect")
            time.sleep(2)
