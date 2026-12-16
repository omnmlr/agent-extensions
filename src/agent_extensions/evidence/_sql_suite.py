"""Small, public SQL synthesis suite with a confined, deterministic grader."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import random
import sqlite3
import time

from ._input import read_file, strict_json

SCHEMA = """CREATE TABLE customers (id INTEGER PRIMARY KEY, city TEXT NOT NULL);
CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL, status TEXT NOT NULL, ordered_day INTEGER NOT NULL);"""
INSTRUCTIONS = """Write a SQLite query that solves the task below.
Create a file named answer.json in this working directory. Its entire content
must be a JSON object with exactly one key, "query", whose value is one
read-only SELECT statement (WITH is permitted). Do not hardcode example rows.
The grader compares result rows in order across several databases. Do not
install tools or inspect files outside this working directory. The schema is:

"""
FIELD_SAMPLE = """
Amounts are integer cents. ordered_day is an integer day number.
Order statuses are paid, canceled, and pending. Some customers have no orders.
Available functions: abs, avg, coalesce, count, dense_rank, ifnull, lag, lead,
length, lower, max, min, nullif, rank, round, row_number, sum, upper.
"""
SAMPLE = (SCHEMA + """
INSERT INTO customers VALUES (1,'Oslo'),(2,'Lagos'),(3,'Lagos'),(4,'Oslo');
INSERT INTO orders VALUES (1,1,100,'paid',1),(2,1,220,'paid',2),
(3,2,220,'paid',2),(4,2,240,'pending',2),(5,4,500,'canceled',3);
""")
_FUNCTIONS = set(FIELD_SAMPLE.split("Available functions: ")[1].replace("\n", "").strip(".").split(","))
_FUNCTIONS = frozenset(s.strip() for s in _FUNCTIONS)
# Changing fixture generation or grader semantics invalidates historical matching.
REVISION = "sqlite-commerce-v1"


@dataclass(frozen=True)
class Case:
    name: str
    task: str
    expected: str

    @property
    def prompt(self):
        return INSTRUCTIONS + SCHEMA + "\n" + FIELD_SAMPLE + "\nTask: " + self.task


CASES = (
    Case("paid-totals",
         "Return customer id and total paid amount for every customer, using 0 "
         "when none. Sort by paid total descending, then customer id ascending.",
         """SELECT c.id, COALESCE(SUM(o.amount_cents),0) total
            FROM customers c LEFT JOIN orders o ON o.customer_id=c.id AND o.status='paid'
            GROUP BY c.id ORDER BY total DESC,c.id"""),
    Case("latest-paid",
         "For each customer with a paid order, return customer id and their most recent "
         "paid order id. Break equal-day ties with the highest order id. Sort by customer id.",
         """SELECT customer_id, id FROM (SELECT customer_id,id,ROW_NUMBER() OVER
            (PARTITION BY customer_id ORDER BY ordered_day DESC,id DESC) pos
            FROM orders WHERE status='paid') WHERE pos=1 ORDER BY customer_id"""),
    Case("no-paid",
         "Return customer id and city for every customer with no paid orders "
         "(including customers with no orders at all). Sort by id.",
         """SELECT c.id,c.city FROM customers c WHERE NOT EXISTS
            (SELECT 1 FROM orders o WHERE o.customer_id=c.id AND o.status='paid')
            ORDER BY c.id"""),
    Case("top-ranked-city",
         "Among customers with paid orders, return city, customer id and total paid cents "
         "for every customer tied for highest total in their own city. Sort by city, then id.",
         """WITH spend AS (SELECT c.city,c.id,SUM(o.amount_cents) total
            FROM customers c JOIN orders o ON c.id=o.customer_id
            WHERE o.status='paid' GROUP BY c.city,c.id), places AS
            (SELECT *,DENSE_RANK() OVER (PARTITION BY city ORDER BY total DESC) pos FROM spend)
            SELECT city,id,total FROM places WHERE pos=1 ORDER BY city,id"""),
    Case("status-flags",
         "Return ids of customers with at least one paid AND at least one canceled order, "
         "but no pending order. Sort by id.",
         """SELECT c.id FROM customers c WHERE EXISTS (SELECT 1 FROM orders o
            WHERE o.customer_id=c.id AND o.status='paid') AND EXISTS (SELECT 1 FROM orders o
            WHERE o.customer_id=c.id AND o.status='canceled') AND NOT EXISTS (SELECT 1
            FROM orders o WHERE o.customer_id=c.id AND o.status='pending') ORDER BY c.id"""),
    Case("daily-running-paid",
         "For each day on which any paid order occurred, return the day and cumulative "
         "paid amount from all paid orders up to and including that day. Sort by day.",
         """WITH days AS (SELECT ordered_day,SUM(amount_cents) daily FROM orders
            WHERE status='paid' GROUP BY ordered_day)
            SELECT ordered_day,SUM(daily) OVER (ORDER BY ordered_day) FROM days ORDER BY ordered_day"""),
)


# Fingerprint shipped with the original native SQL benchmark. Keep recognizing
# it if future releases change the bundled tasks.
LEGACY_SUITE_SHA256 = "6b68e0a932f43083c41a7ac48ed7c730f40fc1b7a0aae929f2ce140ecc9eed56"


def suite_identity():
    payload = [REVISION, SAMPLE, [(case.name, case.prompt, case.expected) for case in CASES]]
    return sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _fixture(db, seed):
    if seed == 0:
        db.executescript(SAMPLE)
        return
    db.executescript(SCHEMA)
    r = random.Random(seed)
    db.executemany("INSERT INTO customers VALUES (?,?)", (
        (i, ("Lagos", "Oslo", "Accra")[r.randrange(3)]) for i in range(1, 17)
    ))
    db.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", (
        (i, r.randrange(1, 16), r.choice((0, 10, 90, 175, 220, 500)),
         r.choice(("paid", "paid", "canceled", "pending")), r.randrange(1, 9))
        for i in range(1, 161)
    ))


def _authorize(action, first, second, source, _trigger):
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and source in {None, "main"} and first in {"customers", "orders"}:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and second and second.lower() in _FUNCTIONS:
        return sqlite3.SQLITE_OK
    # Writes, extensions, PRAGMAs, attach, recursion and unknown functions are not graders.
    return sqlite3.SQLITE_DENY


def grade(case, directory):
    try:
        answer = strict_json(read_file(Path("answer.json"), 8192, root=directory))
    except ValueError:
        return "fail", "missing_or_invalid_answer"
    if not isinstance(answer, dict) or set(answer) != {"query"}:
        return "fail", "missing_or_invalid_answer"
    sql = answer["query"]
    if not isinstance(sql, str) or not 1 <= len(sql) <= 4000:
        return "fail", "missing_or_invalid_query"
    for seed in (0, 37, 109):
        db = sqlite3.connect(":memory:")
        try:
            _fixture(db, seed)
            expected = db.execute(case.expected).fetchall()
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 100_000)
            db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 20_000)
            db.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 60)
            db.execute("PRAGMA query_only=ON")
            db.set_authorizer(_authorize)
            stop = time.monotonic() + 0.2
            db.set_progress_handler(lambda: int(time.monotonic() > stop), 1000)
            try:
                observed = db.execute(sql).fetchmany(len(expected) + 1)
            except (sqlite3.Error, UnicodeError, ValueError):
                return "fail", "query_rejected_or_exceeded_limit"
            if observed != expected:
                return "fail", "wrong_result"
        finally:
            db.close()
    return "pass", "all_datasets_matched"
