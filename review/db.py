import os
from pathlib import Path
import psycopg
from psycopg.rows import dict_row


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)


if __name__ == "__main__":
    with connect() as db:
        db.execute(Path(__file__).with_name("schema.sql").read_text())
