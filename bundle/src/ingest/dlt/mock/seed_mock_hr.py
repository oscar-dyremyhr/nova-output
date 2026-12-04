"""Create a mocked HR system as a DuckDB database (fake people, fake pay).

Six tables shaped like a Nordic HR / payroll system:

    department   departments in a tree (parent_department_id), with a cost centre
    position     job titles with grade and salary band, per department
    employee     people: hire/termination, FTE, department, position, manager (self FK)
    salary       salary history, one row per change (valid_from / valid_to)
    payroll      monthly pay slips: gross, tax, pension, net
    absence      sick leave, vacation, parental leave ... with days and approval

Primary keys, foreign keys and COMMENT ON TABLE / COLUMN are in the database, so
nova-ingest finds them in DuckDB's own catalog (dialect: duckdb) and copies them to
bronze. Deterministic (fixed random seed), no network, standard library only besides
duckdb. Every name, email and number is made up.

    python seed_mock_hr.py ~/nova-data/mock_hr.duckdb      # write (or rewrite) the file
    python seed_mock_hr.py --postgres postgresql://nova@127.0.0.1:5433/hr --schema hr
        # the same data in a Postgres database (password from NOVA_SECRET_HR_POSTGRES_PASSWORD
        # or PGPASSWORD); drops and recreates the schema. Needs psycopg2.

In ingestion.yaml: `dialect: duckdb` with `path:` (a local file, or a copy in a Unity
Catalog volume), or `seed: mock_hr` to generate it fresh in the job.
"""

from __future__ import annotations

import argparse
import random
from datetime import date, datetime, timedelta
from pathlib import Path

KIND = "duckdb"  # ingest_config.py reads this: the seed writes a DuckDB database

TODAY = date(2026, 11, 1)
FIRST_NAMES = [
    "Ola", "Kari", "Lars", "Ingrid", "Erik", "Sofie", "Anders", "Nora", "Magnus", "Emma",
    "Jonas", "Ida", "Henrik", "Maja", "Sindre", "Thea", "Mats", "Linnea", "Oskar", "Astrid",
    "Mikkel", "Freja", "Elias", "Selma", "Johan", "Vilde", "Aksel", "Hedda", "Emil", "Sara",
]
LAST_NAMES = [
    "Hansen", "Johansen", "Olsen", "Larsen", "Andersen", "Pedersen", "Nilsen", "Kristiansen",
    "Jensen", "Karlsen", "Berg", "Haugen", "Hagen", "Eriksen", "Lindqvist", "Svensson",
    "Nielsen", "Dahl", "Lund", "Moen", "Bakken", "Solberg", "Strand", "Lie",
]
OFFICES = [("Oslo", "NO"), ("Bergen", "NO"), ("Trondheim", "NO"), ("Stockholm", "SE"), ("Copenhagen", "DK")]
CURRENCY = {"NO": "NOK", "SE": "SEK", "DK": "DKK"}
# (department, parent, cost centre, office) — parent None = top of the tree
DEPARTMENTS = [
    ("Executive Office", None, "CC100", "Oslo"),
    ("Finance", "Executive Office", "CC200", "Oslo"),
    ("Human Resources", "Executive Office", "CC210", "Oslo"),
    ("Sales", "Executive Office", "CC300", "Oslo"),
    ("Sales Norway", "Sales", "CC310", "Bergen"),
    ("Sales Sweden", "Sales", "CC320", "Stockholm"),
    ("Sales Denmark", "Sales", "CC330", "Copenhagen"),
    ("Technology", "Executive Office", "CC400", "Oslo"),
    ("Data & Analytics", "Technology", "CC410", "Trondheim"),
    ("Software Engineering", "Technology", "CC420", "Oslo"),
    ("Operations", "Executive Office", "CC500", "Bergen"),
    ("Customer Service", "Operations", "CC510", "Trondheim"),
]
# (title, job family, grade, min salary, max salary) per department kind, NOK-ish yearly
POSITIONS = {
    "Executive Office": [("Chief Executive Officer", "Management", 10, 2_200_000, 3_000_000), ("Executive Assistant", "Administration", 4, 520_000, 650_000)],
    "Finance": [("Chief Financial Officer", "Management", 9, 1_600_000, 2_200_000), ("Financial Controller", "Finance", 6, 750_000, 950_000), ("Accountant", "Finance", 4, 560_000, 700_000)],
    "Human Resources": [("HR Director", "Management", 8, 1_200_000, 1_500_000), ("HR Business Partner", "HR", 5, 650_000, 820_000), ("Payroll Specialist", "HR", 4, 560_000, 690_000)],
    "Sales": [("Chief Sales Officer", "Management", 9, 1_500_000, 2_000_000)],
    "sales": [("Sales Manager", "Sales", 6, 800_000, 1_000_000), ("Account Executive", "Sales", 4, 580_000, 760_000), ("Sales Representative", "Sales", 3, 480_000, 600_000)],
    "Technology": [("Chief Technology Officer", "Management", 9, 1_700_000, 2_300_000)],
    "Data & Analytics": [("Head of Data", "Management", 7, 1_050_000, 1_300_000), ("Data Engineer", "Engineering", 5, 720_000, 950_000), ("Data Analyst", "Engineering", 4, 600_000, 780_000)],
    "Software Engineering": [("Engineering Manager", "Management", 7, 1_050_000, 1_350_000), ("Senior Software Engineer", "Engineering", 6, 850_000, 1_100_000), ("Software Engineer", "Engineering", 4, 620_000, 820_000)],
    "Operations": [("Chief Operating Officer", "Management", 9, 1_500_000, 2_000_000), ("Operations Coordinator", "Operations", 3, 480_000, 590_000)],
    "Customer Service": [("Customer Service Lead", "Operations", 5, 600_000, 720_000), ("Customer Service Agent", "Operations", 2, 420_000, 520_000)],
}
HEADCOUNT = {  # people per department (first position = 1 person, the manager)
    "Executive Office": 2, "Finance": 8, "Human Resources": 6, "Sales": 1, "Sales Norway": 18, "Sales Sweden": 14,
    "Sales Denmark": 10, "Technology": 1, "Data & Analytics": 16, "Software Engineering": 34, "Operations": 6,
    "Customer Service": 24,
}
ABSENCE_TYPES = [("sick_leave", 0.45, (1, 5)), ("vacation", 0.35, (3, 15)), ("care_of_child", 0.12, (1, 3)), ("parental_leave", 0.03, (40, 120)), ("unpaid_leave", 0.05, (1, 10))]

DDL = """
CREATE TABLE department (
    department_id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    parent_department_id INTEGER REFERENCES department(department_id),
    cost_center VARCHAR NOT NULL,
    city VARCHAR NOT NULL,
    country_code VARCHAR(2) NOT NULL,
    created_on DATE NOT NULL
);
CREATE TABLE position (
    position_id INTEGER PRIMARY KEY,
    department_id INTEGER NOT NULL REFERENCES department(department_id),
    title VARCHAR NOT NULL,
    job_family VARCHAR NOT NULL,
    grade INTEGER NOT NULL,
    salary_band_min DECIMAL(12, 2) NOT NULL,
    salary_band_max DECIMAL(12, 2) NOT NULL,
    is_manager BOOLEAN NOT NULL
);
CREATE TABLE employee (
    employee_id INTEGER PRIMARY KEY,
    employee_number VARCHAR NOT NULL,
    first_name VARCHAR NOT NULL,
    last_name VARCHAR NOT NULL,
    email VARCHAR NOT NULL,
    gender VARCHAR(1),
    birth_date DATE NOT NULL,
    hire_date DATE NOT NULL,
    termination_date DATE,
    employment_type VARCHAR NOT NULL,
    fte DECIMAL(4, 2) NOT NULL,
    department_id INTEGER NOT NULL REFERENCES department(department_id),
    position_id INTEGER NOT NULL REFERENCES position(position_id),
    manager_id INTEGER REFERENCES employee(employee_id),
    city VARCHAR NOT NULL,
    country_code VARCHAR(2) NOT NULL,
    changed_at TIMESTAMP NOT NULL
);
CREATE TABLE salary (
    salary_id INTEGER PRIMARY KEY,
    employee_id INTEGER NOT NULL REFERENCES employee(employee_id),
    valid_from DATE NOT NULL,
    valid_to DATE,
    annual_salary DECIMAL(12, 2) NOT NULL,
    currency VARCHAR(3) NOT NULL,
    change_reason VARCHAR NOT NULL
);
CREATE TABLE payroll (
    payroll_id INTEGER PRIMARY KEY,
    employee_id INTEGER NOT NULL REFERENCES employee(employee_id),
    pay_period DATE NOT NULL,
    paid_on DATE NOT NULL,
    gross_pay DECIMAL(12, 2) NOT NULL,
    tax_withheld DECIMAL(12, 2) NOT NULL,
    pension_contribution DECIMAL(12, 2) NOT NULL,
    net_pay DECIMAL(12, 2) NOT NULL,
    currency VARCHAR(3) NOT NULL
);
CREATE TABLE absence (
    absence_id INTEGER PRIMARY KEY,
    employee_id INTEGER NOT NULL REFERENCES employee(employee_id),
    absence_type VARCHAR NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    working_days DECIMAL(5, 1) NOT NULL,
    is_approved BOOLEAN NOT NULL,
    changed_at TIMESTAMP NOT NULL
);
"""

COMMENTS = {
    "department": ("Departments of the mock company, in a tree (MOCK DATA).", {
        "department_id": "Department id in the HR system.",
        "name": "Department name.",
        "parent_department_id": "The department above this one; empty at the top.",
        "cost_center": "Cost centre code used in finance reporting.",
        "city": "Office city of the department.",
        "country_code": "ISO country code of the office (NO, SE, DK).",
        "created_on": "Date the department was set up.",
    }),
    "position": ("Job positions (title, grade, salary band) per department (MOCK DATA).", {
        "position_id": "Position id in the HR system.",
        "department_id": "The department the position belongs to.",
        "title": "Job title.",
        "job_family": "Group of similar jobs, for reporting (Management, Sales, Engineering ...).",
        "grade": "Pay grade, 1 (lowest) to 10.",
        "salary_band_min": "Lowest yearly salary in the band, local currency.",
        "salary_band_max": "Highest yearly salary in the band, local currency.",
        "is_manager": "True when the position leads the department.",
    }),
    "employee": ("Employees, current and former, one row per person (MOCK DATA, fake people).", {
        "employee_id": "Employee id in the HR system.",
        "employee_number": "Employee number shown on pay slips.",
        "first_name": "First name (fake).",
        "last_name": "Last name (fake).",
        "email": "Work email (fake domain).",
        "gender": "F, M or X.",
        "birth_date": "Date of birth (fake).",
        "hire_date": "First day of employment.",
        "termination_date": "Last day of employment; empty while employed.",
        "employment_type": "permanent, temporary or apprentice.",
        "fte": "Full-time equivalent, 1.00 = full time.",
        "department_id": "Current department.",
        "position_id": "Current position.",
        "manager_id": "The employee's manager; empty for the CEO.",
        "city": "Office city.",
        "country_code": "ISO country code of the office (NO, SE, DK).",
        "changed_at": "Last change to the row.",
    }),
    "salary": ("Salary history, one row per change (MOCK DATA).", {
        "salary_id": "Salary row id.",
        "employee_id": "The employee.",
        "valid_from": "First day this salary applies.",
        "valid_to": "Last day this salary applies; empty for the current salary.",
        "annual_salary": "Yearly salary at 100 % FTE, local currency.",
        "currency": "NOK, SEK or DKK.",
        "change_reason": "hire, annual_review or promotion.",
    }),
    "payroll": ("Monthly pay slips per employee (MOCK DATA).", {
        "payroll_id": "Pay slip id.",
        "employee_id": "The employee paid.",
        "pay_period": "First day of the month paid for.",
        "paid_on": "Payment date.",
        "gross_pay": "Pay before tax and pension, local currency.",
        "tax_withheld": "Income tax withheld.",
        "pension_contribution": "Employee pension contribution.",
        "net_pay": "Paid out: gross_pay - tax_withheld - pension_contribution.",
        "currency": "NOK, SEK or DKK.",
    }),
    "absence": ("Absences: sick leave, vacation, parental leave ... (MOCK DATA).", {
        "absence_id": "Absence id.",
        "employee_id": "The absent employee.",
        "absence_type": "sick_leave, vacation, care_of_child, parental_leave or unpaid_leave.",
        "start_date": "First day absent.",
        "end_date": "Last day absent.",
        "working_days": "Working days absent (weekends not counted).",
        "is_approved": "True once the manager has approved it.",
        "changed_at": "Last change to the row.",
    }),
}


def _lit(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _workdays(a: date, b: date) -> int:
    return sum(1 for i in range((b - a).days + 1) if (a + timedelta(days=i)).weekday() < 5)


def _months(start: date, end: date):
    d = date(start.year, start.month, 1)
    while d <= end:
        yield d
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def build(rnd: random.Random) -> dict[str, list[tuple]]:
    country = dict(OFFICES)
    deps, dep_id = [], {}
    for i, (name, parent, cc, city) in enumerate(DEPARTMENTS, start=1):
        dep_id[name] = i
        deps.append((i, name, dep_id.get(parent), cc, city, country[city], date(2015, 1, 1) + timedelta(days=90 * (i - 1))))

    positions, pos_by_dep = [], {}
    for name, _parent, _cc, _city in DEPARTMENTS:
        specs = POSITIONS.get(name) or POSITIONS["sales"]
        for k, (title, family, grade, lo, hi) in enumerate(specs):
            pid = len(positions) + 1
            positions.append((pid, dep_id[name], title, family, grade, lo, hi, k == 0))
            pos_by_dep.setdefault(name, []).append((pid, lo, hi, k == 0))

    employees, salaries, payroll, absences = [], [], [], []
    manager_of: dict[str, int] = {}
    for name, parent, _cc, city in DEPARTMENTS:  # parents come first, so their manager exists
        for n in range(HEADCOUNT[name]):
            eid = len(employees) + 1
            pid, lo, hi, is_mgr = pos_by_dep[name][0] if n == 0 else rnd.choice(pos_by_dep[name][1:] or pos_by_dep[name])
            boss = manager_of.get(parent) if n == 0 else manager_of[name]
            if n == 0:
                manager_of[name] = eid
            first, last = rnd.choice(FIRST_NAMES), rnd.choice(LAST_NAMES)
            hire = date(2016, 1, 4) + timedelta(days=rnd.randint(0, 3500))
            hire = min(hire, TODAY - timedelta(days=30))
            left = None
            if n and rnd.random() < 0.12:
                left = min(TODAY - timedelta(days=1), hire + timedelta(days=rnd.randint(200, 2000)))
            etype = "permanent" if rnd.random() < 0.86 else rnd.choice(["temporary", "apprentice"])
            fte = 1.0 if rnd.random() < 0.85 else rnd.choice([0.5, 0.6, 0.8])
            cc = country[city]
            employees.append((
                eid, f"E{10000 + eid}", first, last, f"{first}.{last}{eid}@mock-company.example".lower(),
                rnd.choice("FFMMX" if rnd.random() < 0.03 else "FM"), date(1962, 1, 1) + timedelta(days=rnd.randint(0, 13500)),
                hire, left, etype, fte, dep_id[name], pid, boss, city, cc,
                datetime.combine(left or hire, datetime.min.time()) + timedelta(hours=9 + eid % 8),
            ))

            # Salary history: hire, then a review every year, sometimes a promotion.
            pay = round(rnd.uniform(lo, (lo + hi) / 2), -3)
            end = left or TODAY
            starts = [(hire, "hire")]
            y = hire.year + 1
            while date(y, 4, 1) <= end:
                starts.append((date(y, 4, 1), "promotion" if rnd.random() < 0.08 else "annual_review"))
                y += 1
            history = []
            for k, (start, reason) in enumerate(starts):
                if k:
                    pay = round(pay * (1.10 if reason == "promotion" else rnd.uniform(1.02, 1.05)), -2)
                valid_to = starts[k + 1][0] - timedelta(days=1) if k + 1 < len(starts) else left
                history.append((start, valid_to, pay))
                salaries.append((len(salaries) + 1, eid, start, valid_to, pay, CURRENCY[cc], reason))

            # Payroll for the last 24 months worked: gross from the salary that month.
            for month in _months(max(hire, date(2024, 11, 1)), min(end, date(2026, 10, 31))):
                yearly = next(p for s, t, p in reversed(history) if s <= month or s == history[0][0])
                gross = round(yearly * fte / 12, 2)
                tax = round(gross * rnd.uniform(0.28, 0.36), 2)
                pension = round(gross * 0.02, 2)
                paid = date(month.year, month.month, 25)
                payroll.append((len(payroll) + 1, eid, month, paid, gross, tax, pension, round(gross - tax - pension, 2), CURRENCY[cc]))

            # Absences in the last two years.
            for _ in range(rnd.randint(0, 6)):
                kind = rnd.choices([a[0] for a in ABSENCE_TYPES], weights=[a[1] for a in ABSENCE_TYPES])[0]
                lo_d, hi_d = next(a[2] for a in ABSENCE_TYPES if a[0] == kind)
                start = max(hire, date(2024, 11, 1)) + timedelta(days=rnd.randint(0, 700))
                if start > end:
                    continue
                stop = min(end, start + timedelta(days=rnd.randint(lo_d, hi_d) - 1))
                days = _workdays(start, stop) or 1
                absences.append((len(absences) + 1, eid, kind, start, stop, days, rnd.random() < 0.93,
                                 datetime.combine(stop, datetime.min.time()) + timedelta(hours=15)))

    return {"department": deps, "position": positions, "employee": employees, "salary": salaries, "payroll": payroll, "absence": absences}


def seed(path: str) -> None:
    import duckdb

    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    for f in (p, p.with_name(p.name + ".wal")):
        f.unlink(missing_ok=True)
    data = build(random.Random(20261120))
    con = duckdb.connect(str(p))
    con.execute(DDL)
    for table, rows in data.items():
        con.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(rows[0]))})", rows)
        table_comment, cols = COMMENTS[table]
        con.execute(f"COMMENT ON TABLE {table} IS {_lit(table_comment)}")
        for col, text in cols.items():
            con.execute(f"COMMENT ON COLUMN {table}.{col} IS {_lit(text)}")
    con.execute("CHECKPOINT")
    con.close()
    print(f"Seeded {p}: " + ", ".join(f"{len(r)} {t}" for t, r in data.items()))


def seed_postgres(url: str, schema: str = "hr", password: str | None = None) -> None:
    """The same tables, keys, comments and rows in a Postgres schema (dropped and recreated)."""
    import psycopg2

    data = build(random.Random(20261120))
    con = psycopg2.connect(url, password=password) if password else psycopg2.connect(url)
    with con, con.cursor() as cur:
        cur.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE; CREATE SCHEMA "{schema}"; SET search_path TO "{schema}"')
        cur.execute(DDL)
        for table, rows in data.items():
            cur.executemany(f"INSERT INTO {table} VALUES ({', '.join(['%s'] * len(rows[0]))})", rows)
            table_comment, cols = COMMENTS[table]
            cur.execute(f"COMMENT ON TABLE {table} IS {_lit(table_comment)}")
            for col, text in cols.items():
                cur.execute(f"COMMENT ON COLUMN {table}.{col} IS {_lit(text)}")
    con.close()
    print(f"Seeded {schema} in {url}: " + ", ".join(f"{len(r)} {t}" for t, r in data.items()))


if __name__ == "__main__":
    import os

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path", nargs="?", help="DuckDB file to write (replaced if it exists)")
    ap.add_argument("--postgres", help="write to this Postgres database instead (postgresql://user@host:port/db)")
    ap.add_argument("--schema", default="hr", help="Postgres schema (dropped and recreated)")
    a = ap.parse_args()
    if a.postgres:
        seed_postgres(a.postgres, a.schema, os.environ.get("NOVA_SECRET_HR_POSTGRES_PASSWORD"))
    elif a.path:
        seed(a.path)
    else:
        ap.error("give a DuckDB file path or --postgres URL")
