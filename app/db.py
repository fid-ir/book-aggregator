import os
from contextlib import contextmanager

from psycopg_pool import ConnectionPool

DB_URL = os.getenv(
    "DB_URL",
    "postgresql://book:book_pass@localhost:5432/book_aggregator",
)

pool = ConnectionPool(DB_URL, min_size=2, max_size=10, open=True)


@contextmanager
def get_conn():
    with pool.connection() as conn:
        yield conn
