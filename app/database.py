"""Database layer (MySQL): schema with PK/FK, Excel import, CRUD helpers, .sql backup/restore.

All tables are created from the explicit DDL below, so column types, primary keys,
foreign keys and CHECK constraints are fixed and visible in the .sql dump.

SQL in this project is written with "?" (or ":name") placeholders. Connection.execute()
turns them into PyMySQL's %s / %(name)s just before running, and doubles any literal "%"
(for example in DATE_FORMAT or LIKE '%x%'), so a "%" in SQL text never breaks a query.
"""
from __future__ import annotations

import re
import threading
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pymysql
from pymysql.constants import FIELD_TYPE
from pymysql.converters import conversions as _base_conversions

from .config import BACKUP_DIR, DB_TIME_ZONE, MIN_MYSQL_VERSION, SCHEMA_VERSION, DbConfig, load_db_config
from .logger import log_event
from .validation import InputError, column_rule, convert
from .labels import column_label, table_label

DbError = pymysql.MySQLError             # catch this in the GUI for any database error
IntegrityError = pymysql.err.IntegrityError

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------
# Codes (primary and foreign keys) compare case-sensitively, like the Excel keys. Other text uses
# the server default utf8mb4_0900_ai_ci, so searching names ignores upper/lower case.
CODE = "VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin"
TABLE_OPTIONS = "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"

TABLES_SQL = f"""
CREATE TABLE IF NOT EXISTS banks (
    bank_code            {CODE} NOT NULL,
    bank_name            VARCHAR(255) NOT NULL,
    website_url          TEXT,
    contact_information  TEXT,
    active_status        TINYINT NOT NULL DEFAULT 1 CHECK (active_status IN (0, 1)),
    PRIMARY KEY (bank_code)
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS reference_rates (
    reference_rate_code  {CODE} NOT NULL,
    bank_code            {CODE} NOT NULL,
    rate_type            VARCHAR(10) NOT NULL CHECK (rate_type IN ('MRR', 'MLR', 'MOR')),
    rate_value_percent   DOUBLE NOT NULL CHECK (rate_value_percent >= 0),
    effective_date       DATE NOT NULL,
    source_url           TEXT,
    data_collected_date  DATE,
    PRIMARY KEY (reference_rate_code),
    FOREIGN KEY (bank_code) REFERENCES banks (bank_code) ON UPDATE CASCADE
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS package_groups (
    group_code     {CODE} NOT NULL,
    bank_code      {CODE} NOT NULL,
    group_name     VARCHAR(255) NOT NULL,
    loan_category  VARCHAR(20) NOT NULL CHECK (loan_category IN ('REFINANCE', 'HOME_FOR_CASH')),
    description    TEXT,
    active_status  TINYINT NOT NULL DEFAULT 1 CHECK (active_status IN (0, 1)),
    PRIMARY KEY (group_code),
    FOREIGN KEY (bank_code) REFERENCES banks (bank_code) ON UPDATE CASCADE
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS refinance_packages (
    package_code                 {CODE} NOT NULL,
    group_code                   {CODE} NOT NULL,
    package_name                 VARCHAR(255) NOT NULL,
    eir_percent                  DOUBLE,
    minimum_loan_amount_baht     DOUBLE,
    maximum_loan_amount_baht     DOUBLE,
    maximum_ltv_percent          DOUBLE,
    maximum_term_months          INT,
    maximum_borrower_age_at_end  INT,
    accepts_home_loan            TINYINT CHECK (accepts_home_loan IN (0, 1)),
    accepts_multipurpose_loan    TINYINT CHECK (accepts_multipurpose_loan IN (0, 1)),
    accepts_top_up_loan          TINYINT CHECK (accepts_top_up_loan IN (0, 1)),
    mrta_required                TINYINT NOT NULL DEFAULT 0 CHECK (mrta_required IN (0, 1)),
    effective_date               DATE,
    expiry_date                  DATE,
    source_url                   TEXT,
    data_collected_date          DATE,
    notes                        TEXT,
    active_status                TINYINT NOT NULL DEFAULT 1 CHECK (active_status IN (0, 1)),
    -- P11: a fixed low payment per 1,000,000 baht of the loan for the first months (KBank "ผ่อนต่ำ")
    low_payment_per_million_baht DOUBLE CHECK (low_payment_per_million_baht > 0),
    low_payment_months           INT CHECK (low_payment_months BETWEEN 1 AND 120),
    CHECK ((low_payment_per_million_baht IS NULL) = (low_payment_months IS NULL)),
    PRIMARY KEY (package_code),
    FOREIGN KEY (group_code) REFERENCES package_groups (group_code) ON UPDATE CASCADE
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS package_interest_tiers (
    rate_tier_code          {CODE} NOT NULL,
    package_code            {CODE} NOT NULL,
    loan_type               VARCHAR(20) NOT NULL CHECK (loan_type IN ('HOME_LOAN', 'MULTIPURPOSE_LOAN', 'TOP_UP_LOAN')),
    start_month             INT NOT NULL CHECK (start_month >= 1),
    end_month               INT,
    rate_type               VARCHAR(20) NOT NULL CHECK (rate_type IN ('FIXED', 'REFERENCE_MINUS', 'REFERENCE_PLUS')),
    reference_rate_name     VARCHAR(10) CHECK (reference_rate_name IS NULL OR reference_rate_name IN ('MRR', 'MLR', 'MOR')),
    reference_rate_code     {CODE},
    spread_percent          DOUBLE,
    effective_rate_percent  DOUBLE NOT NULL,
    notes                   TEXT,
    PRIMARY KEY (rate_tier_code),
    KEY idx_tiers_package (package_code, loan_type, start_month),
    CONSTRAINT chk_tier_months CHECK (end_month IS NULL OR end_month >= start_month),
    FOREIGN KEY (package_code) REFERENCES refinance_packages (package_code) ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (reference_rate_code) REFERENCES reference_rates (reference_rate_code) ON UPDATE CASCADE
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS package_promotions (
    promotion_code        {CODE} NOT NULL,
    package_code          {CODE} NOT NULL,
    promotion_type        VARCHAR(40) NOT NULL CHECK (promotion_type IN ('FREE_APPRAISAL', 'FREE_MORTGAGE_REGISTRATION',
                               'FREE_FIRE_INSURANCE', 'FREE_STAMP_DUTY', 'FREE_LEGAL_FEE', 'CASHBACK',
                               'RATE_DISCOUNT', 'MRTA_SUBSIDY', 'OTHER')),
    calculation_method    VARCHAR(40) NOT NULL CHECK (calculation_method IN ('FIXED_AMOUNT', 'PERCENT_OF_LOAN',
                               'PERCENT_OF_PROPERTY_VALUE', 'RATE_DISCOUNT', 'TEXT_ONLY', 'FULL_COST')),
    promotion_value       DOUBLE,
    maximum_benefit_baht  DOUBLE,
    condition_text        TEXT,
    description           TEXT,
    start_date            DATE,
    end_date              DATE,
    clawback_months       INT,
    source_url            TEXT,
    active_status         TINYINT NOT NULL DEFAULT 1 CHECK (active_status IN (0, 1)),
    PRIMARY KEY (promotion_code),
    FOREIGN KEY (package_code) REFERENCES refinance_packages (package_code) ON UPDATE CASCADE ON DELETE CASCADE
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS package_eligibility_rules (
    rule_code      {CODE} NOT NULL,
    package_code   {CODE} NOT NULL,
    rule_type      VARCHAR(30) NOT NULL CHECK (rule_type IN ('MINIMUM_INCOME', 'MAXIMUM_LTV', 'MAXIMUM_AGE_AT_END',
                        'SALARY_TRANSFER', 'ALLOWED_LOAN_TYPE', 'PROPERTY_TYPE', 'OTHER',
                        'MINIMUM_LOAN', 'MAXIMUM_LOAN', 'CUSTOMER_GROUP', 'MAXIMUM_INCOME',
                        'MINIMUM_AGE', 'MAXIMUM_AGE')),   -- age when applying (KBank 20-60)
    operator       VARCHAR(10) CHECK (operator IS NULL OR operator IN ('>=', '<=', '=', 'IN', 'BOOLEAN')),
    rule_value     TEXT,
    unit           VARCHAR(30),
    description    TEXT,
    source_url     TEXT,
    active_status  TINYINT NOT NULL DEFAULT 1 CHECK (active_status IN (0, 1)),
    PRIMARY KEY (rule_code),
    FOREIGN KEY (package_code) REFERENCES refinance_packages (package_code) ON UPDATE CASCADE ON DELETE CASCADE
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS historical_package_rates (
    snapshot_code               {CODE} NOT NULL,
    package_code                {CODE} NOT NULL,
    snapshot_date               DATE NOT NULL,
    eir_percent                 DOUBLE,
    year1_average_rate_percent  DOUBLE,
    year2_average_rate_percent  DOUBLE,
    year3_average_rate_percent  DOUBLE,
    source_url                  TEXT,
    PRIMARY KEY (snapshot_code),
    FOREIGN KEY (package_code) REFERENCES refinance_packages (package_code) ON UPDATE CASCADE ON DELETE CASCADE
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS borrowers (
    borrower_id                 INT NOT NULL AUTO_INCREMENT,
    borrower_name               VARCHAR(255) NOT NULL,
    age                         INT NOT NULL CHECK (age BETWEEN 18 AND 100),
    monthly_income              DOUBLE NOT NULL CHECK (monthly_income >= 0),
    other_debt_payment          DOUBLE NOT NULL DEFAULT 0 CHECK (other_debt_payment >= 0),
    maximum_affordable_payment  DOUBLE CHECK (maximum_affordable_payment IS NULL OR maximum_affordable_payment > 0),
    property_appraised_value    DOUBLE NOT NULL CHECK (property_appraised_value > 0),
    expected_holding_months     INT NOT NULL DEFAULT 36 CHECK (expected_holding_months > 0),
    created_at                  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (borrower_id)
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS existing_loans (
    loan_id                  INT NOT NULL AUTO_INCREMENT,
    borrower_id              INT NOT NULL,
    loan_type                VARCHAR(20) NOT NULL CHECK (loan_type IN ('HOME_LOAN', 'MULTIPURPOSE_LOAN')),
    current_bank_code        {CODE} NOT NULL,
    outstanding_balance      DOUBLE NOT NULL CHECK (outstanding_balance > 0),
    current_interest_rate    DOUBLE NOT NULL CHECK (current_interest_rate >= 0),
    current_monthly_payment  DOUBLE,
    remaining_months         INT NOT NULL CHECK (remaining_months > 0),
    created_at               DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (loan_id),
    FOREIGN KEY (borrower_id) REFERENCES borrowers (borrower_id) ON DELETE CASCADE,
    FOREIGN KEY (current_bank_code) REFERENCES banks (bank_code) ON UPDATE CASCADE
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS retention_offers (
    retention_id       INT NOT NULL AUTO_INCREMENT,
    borrower_id        INT NOT NULL,
    current_bank_code  {CODE} NOT NULL,
    home_rate          DOUBLE,
    multipurpose_rate  DOUBLE,
    term_months        INT CHECK (term_months IS NULL OR term_months > 0),
    upfront_fee        DOUBLE NOT NULL DEFAULT 0,
    cashback           DOUBLE NOT NULL DEFAULT 0,
    notes              TEXT,
    created_at         DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (retention_id),
    FOREIGN KEY (borrower_id) REFERENCES borrowers (borrower_id) ON DELETE CASCADE,
    FOREIGN KEY (current_bank_code) REFERENCES banks (bank_code) ON UPDATE CASCADE
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS analysis_runs (
    analysis_id            INT NOT NULL AUTO_INCREMENT,
    borrower_id            INT NOT NULL,
    comparison_months      INT NOT NULL,
    new_term_months        INT NOT NULL,
    mortgage_fee_percent   DOUBLE NOT NULL,
    stamp_duty_percent     DOUBLE NOT NULL,
    appraisal_fee_baht     DOUBLE NOT NULL,
    mrta_premium_baht      DOUBLE NOT NULL,
    exclude_mrta_required  TINYINT NOT NULL DEFAULT 0 CHECK (exclude_mrta_required IN (0, 1)),
    dsr_limit_percent      DOUBLE NOT NULL DEFAULT 60 CHECK (dsr_limit_percent > 0 AND dsr_limit_percent <= 100),
    analysis_date          DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (analysis_id),
    FOREIGN KEY (borrower_id) REFERENCES borrowers (borrower_id) ON DELETE CASCADE
) {TABLE_OPTIONS};

CREATE TABLE IF NOT EXISTS analysis_results (
    result_id                 INT NOT NULL AUTO_INCREMENT,
    analysis_id               INT NOT NULL,
    option_code               VARCHAR(120) NOT NULL,
    option_name               TEXT,
    bank_code                 {CODE},
    scenario_type             VARCHAR(20) NOT NULL CHECK (scenario_type IN ('CURRENT', 'RETENTION', 'REFINANCE')),
    first_monthly_payment     DOUBLE,
    max_monthly_payment       DOUBLE,
    interest_cost             DOUBLE,
    upfront_cost              DOUBLE,
    ending_balance            DOUBLE,
    economic_cost             DOUBLE,
    break_even_month          INT,
    eligible                  TINYINT NOT NULL CHECK (eligible IN (0, 1)),
    reason                    TEXT,
    rank_number               INT,
    practical_recommendation  TEXT,
    PRIMARY KEY (result_id),
    FOREIGN KEY (analysis_id) REFERENCES analysis_runs (analysis_id) ON DELETE CASCADE,
    FOREIGN KEY (bank_code) REFERENCES banks (bank_code) ON UPDATE CASCADE
) {TABLE_OPTIONS};
"""

VIEWS_SQL = f"""
-- Month-by-month rate of every package (months 1-120), built from the tier ranges.
CREATE OR REPLACE VIEW v_monthly_rates AS
WITH RECURSIVE months (n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM months WHERE n < 120)
SELECT t.package_code, t.loan_type, months.n AS month_no, t.effective_rate_percent AS rate
FROM package_interest_tiers t
JOIN months ON months.n BETWEEN t.start_month AND COALESCE(t.end_month, 100000);

-- One row per active package and loan type: 3-year average, rate after the promotion, years 4-5.
CREATE OR REPLACE VIEW v_package_profile AS
SELECT p.package_code, p.package_name, g.bank_code, g.loan_category, m.loan_type,
       p.mrta_required, p.eir_percent,
       p.minimum_loan_amount_baht AS min_loan, p.maximum_loan_amount_baht AS max_loan,
       AVG(CASE WHEN m.month_no <= 36 THEN m.rate END)               AS avg_rate_3y,
       MAX(CASE WHEN m.month_no = 37 THEN m.rate END)                AS rate_month_37,
       AVG(CASE WHEN m.month_no BETWEEN 37 AND 60 THEN m.rate END)   AS avg_rate_y4_5
FROM refinance_packages p
JOIN package_groups g ON g.group_code = p.group_code
JOIN v_monthly_rates m ON m.package_code = p.package_code
WHERE p.active_status = 1 AND g.active_status = 1
  -- Issue #19: same expiry rule as the engine, on the date the bank data was collected
  AND (p.expiry_date IS NULL
       OR p.expiry_date >= (SELECT MAX(d.data_collected_date) FROM refinance_packages d WHERE d.active_status = 1))
GROUP BY p.package_code, m.loan_type;

-- Schema version of these tables (a view, so it is not counted as a data table).
CREATE OR REPLACE VIEW v_schema_version AS SELECT {SCHEMA_VERSION} AS schema_version;
"""

VIEWS = ("v_monthly_rates", "v_package_profile", "v_schema_version")

# Master tables in parent -> child order, with the columns the Excel sheets provide.
# kind: text | int | real | date | bool
# Columns added after the team's first template; an older Excel without them still imports (values left empty).
OPTIONAL_COLUMNS = {("refinance_packages", "low_payment_per_million_baht"),
                    ("refinance_packages", "low_payment_months")}

MASTER_SPEC: dict[str, list[tuple[str, str]]] = {
    "banks": [("bank_code", "text"), ("bank_name", "text"), ("website_url", "text"),
              ("contact_information", "text"), ("active_status", "bool")],
    "reference_rates": [("reference_rate_code", "text"), ("bank_code", "text"), ("rate_type", "text"),
                        ("rate_value_percent", "real"), ("effective_date", "date"), ("source_url", "text"),
                        ("data_collected_date", "date")],
    "package_groups": [("group_code", "text"), ("bank_code", "text"), ("group_name", "text"),
                       ("loan_category", "text"), ("description", "text"), ("active_status", "bool")],
    "refinance_packages": [("package_code", "text"), ("group_code", "text"), ("package_name", "text"),
                           ("eir_percent", "real"), ("minimum_loan_amount_baht", "real"),
                           ("maximum_loan_amount_baht", "real"), ("maximum_ltv_percent", "real"),
                           ("maximum_term_months", "int"), ("maximum_borrower_age_at_end", "int"),
                           ("accepts_home_loan", "bool"), ("accepts_multipurpose_loan", "bool"),
                           ("accepts_top_up_loan", "bool"), ("mrta_required", "bool"),
                           ("effective_date", "date"), ("expiry_date", "date"), ("source_url", "text"),
                           ("data_collected_date", "date"), ("notes", "text"), ("active_status", "bool"),
                           ("low_payment_per_million_baht", "real"), ("low_payment_months", "int")],
    "package_interest_tiers": [("rate_tier_code", "text"), ("package_code", "text"), ("loan_type", "text"),
                               ("start_month", "int"), ("end_month", "int"), ("rate_type", "text"),
                               ("reference_rate_name", "text"), ("spread_percent", "real"),
                               ("effective_rate_percent", "real"), ("notes", "text")],
    "package_promotions": [("promotion_code", "text"), ("package_code", "text"), ("promotion_type", "text"),
                           ("calculation_method", "text"), ("promotion_value", "real"),
                           ("maximum_benefit_baht", "real"), ("condition_text", "text"), ("description", "text"),
                           ("start_date", "date"), ("end_date", "date"), ("clawback_months", "int"),
                           ("source_url", "text"), ("active_status", "bool")],
    "package_eligibility_rules": [("rule_code", "text"), ("package_code", "text"), ("rule_type", "text"),
                                  ("operator", "text"), ("rule_value", "text"), ("unit", "text"),
                                  ("description", "text"), ("source_url", "text"), ("active_status", "bool")],
    "historical_package_rates": [("snapshot_code", "text"), ("package_code", "text"), ("snapshot_date", "date"),
                                 ("eir_percent", "real"), ("year1_average_rate_percent", "real"),
                                 ("year2_average_rate_percent", "real"), ("year3_average_rate_percent", "real"),
                                 ("source_url", "text")],
}
MASTER_TABLES = tuple(MASTER_SPEC)
RUNTIME_TABLES = ("borrowers", "existing_loans", "retention_offers", "analysis_runs", "analysis_results")
ALL_TABLES = MASTER_TABLES + RUNTIME_TABLES
PRIMARY_KEYS = {t: cols[0][0] for t, cols in MASTER_SPEC.items()}
PRIMARY_KEYS.update({"borrowers": "borrower_id", "existing_loans": "loan_id", "retention_offers": "retention_id",
                     "analysis_runs": "analysis_id", "analysis_results": "result_id"})


class ImportError_(Exception):
    """Raised when the Excel file cannot be imported; nothing is written."""


def tidy_check(clause: str) -> str:
    """MySQL stores CHECK clauses as  (`loan_type` in (_latin1\\'HOME_LOAN\\',...)).
    Remove the backticks, charset prefixes and escapes so the clause reads  (loan_type in ('HOME_LOAN',...))."""
    text = clause.replace("\\'", "'").replace("`", "")
    return re.sub(r"([(,]\s*)_[A-Za-z0-9]+'", r"\1'", text).strip()


class ConnectionProblem(Exception):
    """The MySQL server cannot be reached or the settings are wrong. The message is in Thai for the user."""


def quote_ident(name: str) -> str:
    if not name.replace("_", "").isalnum():
        raise ValueError(f"invalid identifier: {name}")
    return f"`{name}`"


def _to_value(raw, kind: str):
    """Convert one Excel cell to the database type. Raises ValueError on bad data."""
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = raw.strip()
        if raw == "" or raw.upper() in {"NULL", "N/A", "NA", "NONE"}:
            return None
    if kind == "date":
        if isinstance(raw, datetime):
            return raw.date().isoformat()
        if isinstance(raw, date):
            return raw.isoformat()
        return datetime.strptime(str(raw)[:10], "%Y-%m-%d").date().isoformat()
    if kind in ("int", "bool"):
        value = int(round(float(raw)))
        if kind == "bool" and value not in (0, 1):
            raise ValueError("ต้องเป็น 0 หรือ 1")
        return value
    if kind == "real":
        return float(raw)
    return str(raw) if not isinstance(raw, str) else raw


# ---------------------------------------------------------------------------
# A thin layer over PyMySQL so the rest of the program reads rows as row[0] or row["column"]
# ---------------------------------------------------------------------------
def _decimal(text):
    """MySQL returns SUM/AVG of integers as DECIMAL. Give Python an int when it is whole, otherwise a float."""
    if isinstance(text, (bytes, bytearray)):
        text = text.decode()
    return int(text) if "." not in text and "e" not in text.lower() else float(text)


# Dates come back as 'YYYY-MM-DD' text and datetimes as 'YYYY-MM-DD HH:MM:SS', the same text the
# Excel file and the GUI use, so comparisons and display do not depend on the database driver.
CONVERSIONS = dict(_base_conversions)
CONVERSIONS.update({FIELD_TYPE.DECIMAL: _decimal, FIELD_TYPE.NEWDECIMAL: _decimal,
                    FIELD_TYPE.DATE: str, FIELD_TYPE.DATETIME: str, FIELD_TYPE.TIMESTAMP: str})


def to_pymysql(sql: str, named: bool) -> str:
    """Rewrite ? or :name placeholders to %s / %(name)s and double literal % signs.
    Text inside quotes, backticks and comments is left alone."""
    out, i, n = [], 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in "'\"`":
            j = i + 1
            while j < n:
                if sql[j] == "\\" and ch != "`":
                    j += 2
                    continue
                if sql[j] == ch:
                    if j + 1 < n and sql[j + 1] == ch:  # doubled quote inside the literal
                        j += 2
                        continue
                    break
                j += 1
            out.append(sql[i:j + 1].replace("%", "%%"))
            i = j + 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            out.append(sql[i:j].replace("%", "%%"))
            i = j
        elif ch == "%":
            out.append("%%")
            i += 1
        elif ch == "?" and not named:
            out.append("%s")
            i += 1
        elif ch == ":" and named and i + 1 < n and (sql[i + 1].isalpha() or sql[i + 1] == "_") \
                and (i == 0 or sql[i - 1] != ":"):
            m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", sql[i + 1:])
            out.append(f"%({m.group(0)})s")
            i += 1 + len(m.group(0))
        else:
            out.append(ch)
            i += 1
    return "".join(out)


class Row(tuple):
    """One result row: works as row[0], row["column"] and dict(row), like sqlite3.Row."""
    __slots__ = ()
    _index: dict = {}

    def __getitem__(self, key):
        if isinstance(key, str):
            return tuple.__getitem__(self, self._index[key])
        return tuple.__getitem__(self, key)

    def keys(self):
        return list(self._index)


class Cursor:
    def __init__(self, raw, lock):
        self.raw = raw
        self.lock = lock          # one MySQL connection must not be used by two threads at the same moment
        self._row_type = None

    def _rows(self, rows):
        if self.raw.description is None:
            return []
        if self._row_type is None:
            names = [d[0] for d in self.raw.description]
            self._row_type = type("Row", (Row,), {"__slots__": (), "_index": {c: i for i, c in enumerate(names)}})
        return [self._row_type(r) for r in rows]

    def execute(self, sql, params=None):
        with self.lock:   # results are buffered by PyMySQL, so the lock only needs to cover execute()
            if params is None:
                self.raw.execute(sql)
            else:
                named = isinstance(params, dict)
                self.raw.execute(to_pymysql(sql, named), params if named else tuple(params))
        self._row_type = None
        return self

    def executemany(self, sql, seq):
        with self.lock:
            self.raw.executemany(to_pymysql(sql, False), [tuple(p) for p in seq])
        return self

    def fetchall(self):
        return self._rows(self.raw.fetchall())

    def fetchone(self):
        row = self.raw.fetchone()
        return None if row is None else self._rows([row])[0]

    def __iter__(self):
        return iter(self.fetchall())

    @property
    def description(self):
        return self.raw.description

    @property
    def rowcount(self):
        return self.raw.rowcount

    @property
    def lastrowid(self):
        return self.raw.lastrowid


class Connection:
    """One MySQL connection in autocommit mode: each statement is saved at once, and a change made of
    several statements (Excel import, saving a borrower, saving an analysis) calls begin() ... commit().
    So reads always see the latest data and no transaction is left open while the program sits idle."""

    IDLE_CHECK_SECONDS = 30

    def __init__(self, raw):
        self.raw = raw
        self.lock = threading.RLock()   # the GUI runs the analysis in a background thread
        self.last_used = time.monotonic()

    def cursor(self) -> Cursor:
        with self.lock:
            # MySQL closes connections that stay idle for hours (wait_timeout), e.g. a window left open
            # overnight. After a pause, ping and reconnect (the session settings are applied again).
            if time.monotonic() - self.last_used > self.IDLE_CHECK_SECONDS:
                try:
                    self.raw.ping(reconnect=True)
                except pymysql.MySQLError as exc:
                    raise ConnectionProblem("การเชื่อมต่อ MySQL หลุด และต่อใหม่ไม่ได้ ตรวจว่าบริการ MySQL ยังเปิดอยู่") from exc
            self.last_used = time.monotonic()
            return Cursor(self.raw.cursor(), self.lock)

    def execute(self, sql, params=None) -> Cursor:
        return self.cursor().execute(sql, params)

    def executemany(self, sql, seq) -> Cursor:
        return self.cursor().executemany(sql, seq)

    def begin(self):
        with self.lock:
            self.raw.begin()

    def commit(self):
        with self.lock:
            self.raw.commit()

    def rollback(self):
        with self.lock:
            self.raw.rollback()

    def close(self):
        with self.lock:
            self.raw.close()

    def literal(self, value) -> str:
        """Value as SQL text for the .sql dump."""
        if isinstance(value, Decimal):
            value = float(value)
        return self.raw.escape(value)


def split_sql(script: str) -> list[str]:
    """Split a .sql script into statements at ';' outside quotes and comments."""
    statements, buf, i, n = [], [], 0, len(script)
    while i < n:
        ch = script[i]
        if ch in "'\"`":
            j = i + 1
            while j < n:
                if script[j] == "\\" and ch != "`":
                    j += 2
                    continue
                if script[j] == ch:
                    if j + 1 < n and script[j + 1] == ch:
                        j += 2
                        continue
                    break
                j += 1
            buf.append(script[i:j + 1])
            i = j + 1
        elif script.startswith("--", i) or ch == "#":
            j = script.find("\n", i)
            i = n if j < 0 else j
        elif script.startswith("/*", i):
            j = script.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
            i += 1
        else:
            buf.append(ch)
            i += 1
    stmt = "".join(buf).strip()
    if stmt:
        statements.append(stmt)
    return statements


# The same text collation as the tables on every computer: a server set up with another default
# (for example utf8mb4_general_ci) would otherwise fail with "Illegal mix of collations".
COLLATION = "utf8mb4_0900_ai_ci"
# Applied on every (re)connect: Thai time, and strict SQL so wrong values are rejected instead of truncated.
SESSION_SETTINGS = (f"SET time_zone = '{DB_TIME_ZONE}', sql_mode = 'ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,"
                    "NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION'")


def _connect_raw(cfg: DbConfig, database: str | None):
    try:
        return pymysql.connect(host=cfg.host, port=int(cfg.port), user=cfg.user, password=cfg.password,
                               database=database, charset="utf8mb4", collation=COLLATION, autocommit=True,
                               conv=CONVERSIONS, connect_timeout=8, init_command=SESSION_SETTINGS)
    except pymysql.err.OperationalError as exc:
        code = exc.args[0] if exc.args else 0
        if code == 1045:
            raise ConnectionProblem(f"เข้าสู่ MySQL ไม่ได้: user หรือรหัสผ่านไม่ถูกต้อง (user = {cfg.user})") from exc
        if code in (2003, 2005, 2006, 2013):
            raise ConnectionProblem(f"ติดต่อ MySQL ที่ {cfg.host}:{cfg.port} ไม่ได้ "
                                    "ตรวจว่าติดตั้ง MySQL Server แล้วและเปิดบริการ MySQL อยู่") from exc
        raise ConnectionProblem(f"เชื่อมต่อ MySQL ไม่สำเร็จ: {exc}") from exc
    except RuntimeError as exc:  # caching_sha2_password without the cryptography package
        raise ConnectionProblem("ต้องติดตั้งแพ็กเกจ cryptography ก่อน: python -m pip install -r requirements.txt") from exc


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
class Database:
    def __init__(self, cfg: DbConfig | None = None):
        cfg = cfg or load_db_config()
        if cfg is None:
            raise ConnectionProblem("ยังไม่ได้ตั้งค่าการเชื่อมต่อ MySQL (db_config.ini)")
        self.cfg = cfg
        self.ensure_database(cfg)
        self.conn = Connection(_connect_raw(cfg, cfg.database))
        self._migrate_if_needed()
        for stmt in split_sql(TABLES_SQL) + split_sql(VIEWS_SQL):
            self.conn.execute(stmt)
        self.conn.commit()

    def data_as_of(self) -> str | None:
        """Issue #19: the date the bank data was collected (latest data_collected_date), as YYYY-MM-DD.
        The engine and the insights use the packages valid on this date unless the user picks another one."""
        row = self.conn.execute("SELECT MAX(data_collected_date) FROM refinance_packages WHERE active_status = 1").fetchone()
        return str(row[0])[:10] if row and row[0] else None

    def data_collected_range(self) -> tuple[str | None, str | None]:
        """Earliest and latest data_collected_date of the active packages (the bank data is checked over several days,
        so one date on screen would say the data is newer than most of it is)."""
        row = self.conn.execute("SELECT MIN(data_collected_date), MAX(data_collected_date) FROM refinance_packages "
                                "WHERE active_status = 1").fetchone()
        return tuple(str(v)[:10] if v else None for v in (row or (None, None)))

    # -- setup ---------------------------------------------------------------
    @staticmethod
    def server_version(cfg: DbConfig) -> tuple[int, ...]:
        con = _connect_raw(cfg, None)
        try:
            with con.cursor() as cur:
                cur.execute("SELECT VERSION()")
                text = cur.fetchone()[0]
        finally:
            con.close()
        return tuple(int(x) for x in re.findall(r"\d+", text)[:3])

    @classmethod
    def ensure_database(cls, cfg: DbConfig) -> None:
        """Check the server version and create the database if it does not exist yet."""
        if not re.fullmatch(r"[A-Za-z0-9_]+", cfg.database or ""):
            raise ConnectionProblem("ชื่อฐานข้อมูลใช้ได้เฉพาะ A-Z, 0-9 และ _")
        version = cls.server_version(cfg)
        if version < MIN_MYSQL_VERSION:
            need = ".".join(map(str, MIN_MYSQL_VERSION))
            raise ConnectionProblem(f"MySQL รุ่น {'.'.join(map(str, version))} เก่าเกินไป ต้องเป็น {need} ขึ้นไป (แนะนำ 8.4 LTS)")
        con = _connect_raw(cfg, None)
        try:
            with con.cursor() as cur:
                cur.execute(f"CREATE DATABASE IF NOT EXISTS {quote_ident(cfg.database)} "
                            "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
            con.commit()
        finally:
            con.close()

    @classmethod
    def drop_database(cls, cfg: DbConfig) -> None:
        """Delete a whole database (used for the self-test's temporary databases)."""
        con = _connect_raw(cfg, None)
        try:
            with con.cursor() as cur:
                cur.execute(f"DROP DATABASE IF EXISTS {quote_ident(cfg.database)}")
            con.commit()
        finally:
            con.close()

    def existing_tables(self) -> list[str]:
        return [r[0] for r in self.query(
            "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_TYPE = 'BASE TABLE' ORDER BY TABLE_NAME")]

    def schema_version(self) -> int | None:
        try:
            return self.query("SELECT schema_version FROM v_schema_version")[0][0]
        except DbError:
            self.conn.rollback()
            return None

    def _migrate_if_needed(self) -> None:
        """Tables from an older design: save them to backups/ as .sql, then drop them so the new design is built."""
        if not self.existing_tables():
            return
        version = self.schema_version()
        if version == SCHEMA_VERSION:
            return
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        target = BACKUP_DIR / f"{self.cfg.database}_v{version}_{datetime.now():%Y%m%d_%H%M%S}.sql"
        self.dump_sql(target, tables=self.existing_tables(), include_views=False)
        self._drop_everything()
        log_event("SCHEMA", f"old tables (version {version}) saved to {target.name}; new schema v{SCHEMA_VERSION}")

    def _drop_everything(self) -> None:
        self.conn.execute("SET FOREIGN_KEY_CHECKS = 0")
        for v in self.query("SELECT TABLE_NAME FROM information_schema.VIEWS WHERE TABLE_SCHEMA = DATABASE()"):
            self.conn.execute(f"DROP VIEW IF EXISTS {quote_ident(v[0])}")
        for t in self.existing_tables():
            self.conn.execute(f"DROP TABLE IF EXISTS {quote_ident(t)}")
        self.conn.execute("SET FOREIGN_KEY_CHECKS = 1")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # -- generic helpers -----------------------------------------------------
    def query(self, sql: str, params=None) -> list[Row]:
        return self.conn.execute(sql, params).fetchall()

    def columns(self, table: str) -> list[dict]:
        """name, type, notnull, dflt_value, pk for each column (same keys as SQLite's PRAGMA table_info)."""
        rows = self.query("""
            SELECT COLUMN_NAME, UPPER(DATA_TYPE), IS_NULLABLE = 'NO', COLUMN_DEFAULT, COLUMN_KEY = 'PRI'
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? ORDER BY ORDINAL_POSITION""", (table,))
        return [{"name": r[0], "type": r[1], "notnull": int(r[2]), "dflt_value": r[3], "pk": int(r[4])} for r in rows]

    def column_names(self, table: str) -> list[str]:
        return [c["name"] for c in self.columns(table)]

    def foreign_keys(self, table: str) -> list[dict]:
        """table, from, to, on_update, on_delete for each foreign key of `table` (PRAGMA foreign_key_list keys)."""
        rows = self.query("""
            SELECT k.REFERENCED_TABLE_NAME, k.COLUMN_NAME, k.REFERENCED_COLUMN_NAME, r.UPDATE_RULE, r.DELETE_RULE,
                   k.CONSTRAINT_NAME
            FROM information_schema.KEY_COLUMN_USAGE k
            JOIN information_schema.REFERENTIAL_CONSTRAINTS r
              ON r.CONSTRAINT_SCHEMA = k.CONSTRAINT_SCHEMA AND r.CONSTRAINT_NAME = k.CONSTRAINT_NAME
            WHERE k.TABLE_SCHEMA = DATABASE() AND k.TABLE_NAME = ? AND k.REFERENCED_TABLE_NAME IS NOT NULL
            ORDER BY k.CONSTRAINT_NAME, k.ORDINAL_POSITION""", (table,))
        return [{"id": i, "table": r[0], "from": r[1], "to": r[2], "on_update": r[3], "on_delete": r[4]}
                for i, r in enumerate(rows)]

    def fk_violations(self, tables=ALL_TABLES) -> list[str]:
        """Rows whose foreign key points to a missing parent (normally impossible; checked after a restore)."""
        out = []
        for t in tables:
            for fk in self.foreign_keys(t):
                n = self.query(
                    f"SELECT COUNT(*) FROM {quote_ident(t)} c LEFT JOIN {quote_ident(fk['table'])} p "
                    f"ON p.{quote_ident(fk['to'])} = c.{quote_ident(fk['from'])} "
                    f"WHERE c.{quote_ident(fk['from'])} IS NOT NULL AND p.{quote_ident(fk['to'])} IS NULL")[0][0]
                if n:
                    out.append(f"{t}.{fk['from']} -> {fk['table']}: {n} แถว")
        return out

    def row_counts(self) -> dict[str, int]:
        return {t: self.query(f"SELECT COUNT(*) FROM {quote_ident(t)}")[0][0] for t in ALL_TABLES}

    # -- Excel import --------------------------------------------------------
    def import_excel(self, path: Path, delete_missing: bool = True) -> dict:
        """Synchronise the master tables with the Excel workbook in one transaction.

        Rows are inserted or updated by primary key. With delete_missing=True, master
        rows that are no longer in the workbook are deleted (children first), except
        historical_package_rates, which only grows. Any error rolls everything back.
        """
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        parsed: dict[str, list[tuple]] = {}
        errors: list[str] = []
        for table, spec in MASTER_SPEC.items():
            if table not in wb.sheetnames:
                errors.append(f"ไม่พบ sheet {table}")
                continue
            ws = wb[table]
            header = [str(c).strip() if c is not None else "" for c in next(ws.iter_rows(max_row=1, values_only=True))]
            missing = [c for c, _ in spec if c not in header and (table, c) not in OPTIONAL_COLUMNS]
            if missing:
                errors.append(f"{table}: ไม่มีคอลัมน์ {', '.join(missing)}")
                continue
            pos = {c: header.index(c) if c in header else None for c, _ in spec}   # None: optional, left empty
            rows = []
            for excel_row, values in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                key = values[pos[spec[0][0]]] if values else None
                if key is None or str(key).strip() == "" or str(key).upper().startswith("EXAMPLE"):
                    continue
                converted = []
                for col, kind in spec:
                    raw = values[pos[col]] if pos[col] is not None and pos[col] < len(values) else None
                    try:
                        converted.append(_to_value(raw, kind))
                    except (ValueError, TypeError) as exc:
                        errors.append(f"{table} แถว {excel_row} คอลัมน์ {col} = {raw!r}: {exc}")
                        converted.append(None)
                rows.append(tuple(converted))
            keys = [r[0] for r in rows]
            dupes = {k for k in keys if keys.count(k) > 1}
            if dupes:
                errors.append(f"{table}: รหัสซ้ำ {', '.join(sorted(dupes)[:5])}")
            parsed[table] = rows
        wb.close()
        if errors:
            log_event("ERROR", f"import rejected: {errors[0]} (+{len(errors) - 1} more)")
            raise ImportError_("\n".join(errors[:25]))

        summary = {}
        cur = self.conn.cursor()
        try:
            self.conn.begin()
            for table, spec in MASTER_SPEC.items():
                cols = [c for c, _ in spec]
                col_sql = ", ".join(quote_ident(c) for c in cols)
                updates = ", ".join(f"{quote_ident(c)} = new.{quote_ident(c)}" for c in cols[1:])
                cur.executemany(
                    f"INSERT INTO {quote_ident(table)} ({col_sql}) VALUES ({', '.join('?' for _ in cols)}) "
                    f"AS new ON DUPLICATE KEY UPDATE {updates}", parsed[table])
                summary[table] = {"rows": len(parsed[table]), "deleted": 0}
            # Link each tier to the bank's latest published reference rate (FK to reference_rates).
            cur.execute("""
                UPDATE package_interest_tiers
                SET reference_rate_code = (
                    SELECT r.reference_rate_code
                    FROM refinance_packages p
                    JOIN package_groups g ON g.group_code = p.group_code
                    JOIN reference_rates r ON r.bank_code = g.bank_code
                                          AND r.rate_type = package_interest_tiers.reference_rate_name
                    WHERE p.package_code = package_interest_tiers.package_code
                    ORDER BY r.effective_date DESC LIMIT 1)
            """)
            if delete_missing:
                for table in reversed(MASTER_TABLES):
                    if table == "historical_package_rates":
                        continue  # history is append-only: snapshots taken in the program are kept
                    keys = [r[0] for r in parsed[table]]
                    pk = quote_ident(PRIMARY_KEYS[table])
                    if keys:
                        cur.execute(f"DELETE FROM {quote_ident(table)} WHERE {pk} NOT IN ({', '.join('?' for _ in keys)})",
                                    keys)
                    else:
                        cur.execute(f"DELETE FROM {quote_ident(table)}")
                    summary[table]["deleted"] = cur.rowcount
            self.conn.commit()
        except DbError as exc:
            self.conn.rollback()
            log_event("ERROR", f"import rolled back: {exc}")
            raise ImportError_("Import ไม่สำเร็จ ข้อมูลเดิมไม่ถูกเปลี่ยน\n" + self.explain_error(exc)) from exc

        warnings = self.data_quality_checks()
        log_event("IMPORT", f"{Path(path).name}: " + ", ".join(f"{t}={v['rows']}" for t, v in summary.items())
                  + f"; warnings={len(warnings)}")
        for w in warnings:
            log_event("CHECK", w)
        return {"summary": summary, "warnings": warnings}

    def data_quality_checks(self) -> list[str]:
        """SQL checks run after every import. Returns human-readable warnings."""
        checks = {
            "แพ็กเกจที่ใช้งานแต่ไม่มี tier ดอกเบี้ย": """
                SELECT p.package_code FROM refinance_packages p
                LEFT JOIN package_interest_tiers t ON t.package_code = p.package_code
                WHERE p.active_status = 1 GROUP BY p.package_code HAVING COUNT(t.rate_tier_code) = 0""",
            "tier ไม่ต่อเนื่องหรือซ้อนกัน": """
                SELECT CONCAT(package_code, '/', loan_type, ' เดือน ', start_month) FROM (
                    SELECT package_code, loan_type, start_month,
                           LAG(end_month) OVER (PARTITION BY package_code, loan_type ORDER BY start_month) AS prev_end,
                           ROW_NUMBER() OVER (PARTITION BY package_code, loan_type ORDER BY start_month) AS rn
                    FROM package_interest_tiers) AS x
                WHERE (rn = 1 AND start_month <> 1) OR (rn > 1 AND (prev_end IS NULL OR start_month <> prev_end + 1))""",
            "tier สุดท้ายไม่เปิดปลาย (end_month ควรว่าง)": """
                SELECT CONCAT(package_code, '/', loan_type) FROM package_interest_tiers t
                WHERE start_month = (SELECT MAX(start_month) FROM package_interest_tiers x
                                     WHERE x.package_code = t.package_code AND x.loan_type = t.loan_type)
                  AND end_month IS NOT NULL""",
            "effective rate ไม่เท่ากับอัตราอ้างอิง + spread": """
                SELECT t.rate_tier_code FROM package_interest_tiers t
                JOIN reference_rates r ON r.reference_rate_code = t.reference_rate_code
                WHERE t.rate_type <> 'FIXED' AND ABS(r.rate_value_percent + COALESCE(t.spread_percent, 0)
                      - t.effective_rate_percent) > 0.005""",
            "tier อ้างอิงอัตราที่ธนาคารไม่มีในตาราง reference_rates": """
                SELECT rate_tier_code FROM package_interest_tiers
                WHERE reference_rate_name IS NOT NULL AND reference_rate_code IS NULL""",
            "แพ็กเกจที่ใช้งานแต่หมดอายุแล้ว": """
                SELECT package_code FROM refinance_packages
                WHERE active_status = 1 AND expiry_date < CURDATE()""",
            "snapshot ที่ไม่มีค่าเฉลี่ยอัตรารายปี": """
                SELECT snapshot_code FROM historical_package_rates
                WHERE year1_average_rate_percent IS NULL OR year3_average_rate_percent IS NULL""",
            "แพ็กเกจไม่มีทั้งวงเงินต่ำสุด สูงสุด และ LTV": """
                SELECT package_code FROM refinance_packages
                WHERE minimum_loan_amount_baht IS NULL AND maximum_loan_amount_baht IS NULL
                  AND maximum_ltv_percent IS NULL""",
        }
        out = []
        for label, sql in checks.items():
            items = sorted(r[0] for r in self.query(sql))
            if items:
                out.append(f"{label}: {len(items)} รายการ เช่น {', '.join(map(str, items[:5]))}")
        return out

    # -- error messages (DB5) ---------------------------------------------------
    def explain_error(self, exc: Exception, table: str | None = None) -> str:
        """Turn a MySQL error into a Thai message for the user. The original text is kept on a
        second line so the team can still see the exact cause."""
        if isinstance(exc, (InputError, ConnectionProblem)):
            return str(exc)
        if not isinstance(exc, DbError):
            return str(exc)
        code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else 0
        text = str(exc.args[1]) if len(exc.args) > 1 else str(exc)
        col = re.search(r"[Cc]olumn '([^']+)'|Field '([^']+)'", text)
        col = (col.group(1) or col.group(2)) if col else None
        label = column_label(table, col) if (table and col) else (col or "")
        if code in (1048, 1364):
            msg = f"ช่อง \"{label}\" ห้ามว่าง"
        elif code == 1062:
            dup = re.search(r"Duplicate entry '([^']*)'", text)
            msg = f"รหัส \"{dup.group(1) if dup else ''}\" มีอยู่แล้วในตาราง{table_label(table) if table else ''} ใช้รหัสอื่น"
        elif code == 1451:
            child = re.search(r"fails \(`[^`]+`\.`([^`]+)`", text)
            child = table_label(child.group(1)) if child else "ตารางอื่น"
            msg = f"ลบหรือแก้รหัสแถวนี้ไม่ได้ เพราะยังมีข้อมูลในตาราง{child}อ้างอิงอยู่ ให้ลบหรือแก้ข้อมูลนั้นก่อน"
        elif code == 1452:
            fk = re.search(r"FOREIGN KEY \(`([^`]+)`\) REFERENCES `([^`]+)`", text)
            if fk:
                msg = f"ค่าในช่อง \"{column_label(table, fk.group(1)) if table else fk.group(1)}\" ไม่มีในตาราง{table_label(fk.group(2))}"
            else:
                msg = "ค่าที่อ้างอิงไม่มีอยู่ในตารางที่เกี่ยวข้อง"
        elif code == 3819:
            name = re.search(r"[Cc]heck constraint '([^']+)'", text)
            clause = ""
            if name:
                rows = self.query("SELECT CHECK_CLAUSE FROM information_schema.CHECK_CONSTRAINTS "
                                  "WHERE CONSTRAINT_SCHEMA = DATABASE() AND CONSTRAINT_NAME = ?", (name.group(1),))
                clause = tidy_check(rows[0][0]) if rows else ""
            msg = "ค่าไม่อยู่ในช่วงหรือรายการที่อนุญาต" + (f" (เงื่อนไข: {clause})" if clause else "")
        elif code in (1366, 1265):
            msg = f"ช่อง \"{label}\" ต้องเป็นตัวเลข"
        elif code == 1264:
            msg = f"ค่าในช่อง \"{label}\" มากหรือน้อยเกินกว่าที่เก็บได้"
        elif code == 1406:
            msg = f"ข้อความในช่อง \"{label}\" ยาวเกินไป"
        elif code in (1292, 1525):
            msg = f"วันที่หรือเวลาในช่อง \"{label}\" ไม่ถูกต้อง ใช้รูปแบบ YYYY-MM-DD"
        elif code in (2003, 2006, 2013):
            msg = "การเชื่อมต่อ MySQL หลุด ตรวจว่าบริการ MySQL ยังเปิดอยู่แล้วลองใหม่"
        else:
            msg = f"เกิดข้อผิดพลาดจากฐานข้อมูล (รหัส {code})"
        return f"{msg}\n\nรายละเอียดจาก MySQL: {text}"

    # -- CRUD ----------------------------------------------------------------
    INT_TYPES = {"INT", "TINYINT", "SMALLINT", "MEDIUMINT", "BIGINT"}
    REAL_TYPES = {"DOUBLE", "FLOAT", "DECIMAL"}

    def _coerce(self, table: str, values: dict) -> dict:
        """Convert CRUD form text to int/float/date by column type and check ranges (validation.py).
        Raises InputError with a Thai message that lists every wrong field."""
        kinds = {}
        for c in self.columns(table):
            t = c["type"]
            kinds[c["name"]] = ("int" if t in self.INT_TYPES else "float" if t in self.REAL_TYPES
                                else "date" if t == "DATE" else "datetime" if t == "DATETIME" else "text")
        out, problems = {}, []
        for col, raw in values.items():
            if col not in kinds:
                problems.append(f"ไม่มีคอลัมน์ {col} ในตาราง {table}")
                continue
            if kinds[col] == "datetime":   # created_at / analysis_date: kept as shown, MySQL checks the format
                out[col] = None if raw is None or str(raw).strip() == "" else str(raw).strip()
                continue
            out[col] = convert(column_rule(table, col, kinds[col]), raw, problems)
        if problems:
            raise InputError(problems)
        return out

    def column_choices(self, table: str) -> dict[str, list[str]]:
        """Allowed values of each column, read from the CHECK ... IN (...) constraints and the foreign keys,
        so the CRUD form can offer a drop-down list instead of free typing (DB8)."""
        out: dict[str, list[str]] = {}
        rows = self.query("""
            SELECT cc.CHECK_CLAUSE FROM information_schema.TABLE_CONSTRAINTS tc
            JOIN information_schema.CHECK_CONSTRAINTS cc
              ON cc.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
            WHERE tc.TABLE_SCHEMA = DATABASE() AND tc.TABLE_NAME = ? AND tc.CONSTRAINT_TYPE = 'CHECK'""", (table,))
        for (clause,) in rows:
            m = re.fullmatch(r"\(?\s*(\w+)\s+in\s*\((.*)\)\s*\)?", tidy_check(clause), re.I | re.S)
            if m and " or " not in clause.lower():
                values = re.findall(r"'([^']*)'|(-?\d+(?:\.\d+)?)", m.group(2))
                out[m.group(1)] = [a or b for a, b in values]
        for fk in self.foreign_keys(table):
            keys = self.query(f"SELECT {quote_ident(fk['to'])} FROM {quote_ident(fk['table'])} ORDER BY 1")
            out[fk["from"]] = [str(k[0]) for k in keys]
        return out

    def list_rows(self, table: str, keyword: str = "", limit: int = 2000) -> tuple[list[str], list[Row], int]:
        cols = self.column_names(table)
        sql, params = f"SELECT * FROM {quote_ident(table)}", []
        if keyword:
            sql += " WHERE " + " OR ".join(f"CAST({quote_ident(c)} AS CHAR) LIKE ?" for c in cols)
            params = [f"%{keyword}%"] * len(cols)
        total = self.query(f"SELECT COUNT(*) FROM ({sql}) AS x", params)[0][0]
        rows = self.query(f"{sql} ORDER BY 1 LIMIT {int(limit)}", params)
        return cols, rows, total

    def insert_row(self, table: str, values: dict):
        data = {k: v for k, v in self._coerce(table, values).items() if v is not None}
        cols = list(data)
        try:
            cur = self.conn.execute(
                f"INSERT INTO {quote_ident(table)} ({', '.join(quote_ident(c) for c in cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)})", [data[c] for c in cols])
            self.conn.commit()
        except DbError:
            self.conn.rollback()
            raise
        key = data.get(PRIMARY_KEYS[table], cur.lastrowid)
        log_event("CRUD", f"CREATE {table} {key}")
        return key

    def update_row(self, table: str, key, values: dict) -> int:
        pk = PRIMARY_KEYS[table]
        data = self._coerce(table, values)
        new_key = data.pop(pk, key)
        data[pk] = new_key
        try:
            cur = self.conn.execute(
                f"UPDATE {quote_ident(table)} SET {', '.join(f'{quote_ident(c)} = ?' for c in data)} "
                f"WHERE {quote_ident(pk)} = ?", [*data.values(), key])
            self.conn.commit()
        except DbError:
            self.conn.rollback()
            raise
        log_event("CRUD", f"UPDATE {table} {key} ({cur.rowcount} row)")
        return cur.rowcount

    def delete_row(self, table: str, key) -> dict[str, int]:
        """Delete one row. Child rows with ON DELETE CASCADE go with it; the counts are returned."""
        pk = PRIMARY_KEYS[table]
        before = self.row_counts()
        try:
            cur = self.conn.execute(f"DELETE FROM {quote_ident(table)} WHERE {quote_ident(pk)} = ?", (key,))
            self.conn.commit()
        except DbError:
            self.conn.rollback()
            raise
        after = self.row_counts()
        removed = {t: before[t] - after[t] for t in before if before[t] != after[t]}
        log_event("CRUD", f"DELETE {table} {key} ({cur.rowcount} row; cascade {removed})")
        return removed

    def set_active(self, table: str, key, active: int) -> None:
        if "active_status" not in self.column_names(table):
            raise ValueError(f"ตาราง {table} ไม่มี active_status")
        pk = PRIMARY_KEYS[table]
        self.conn.execute(f"UPDATE {quote_ident(table)} SET active_status = ? WHERE {quote_ident(pk)} = ?",
                          (int(active), key))
        self.conn.commit()
        log_event("CRUD", f"{'ENABLE' if active else 'DISABLE'} {table} {key}")

    # -- backup / restore ------------------------------------------------------
    def dump_sql(self, path: Path, tables=None, include_views: bool = True) -> Path:
        """Write the database as a MySQL .sql text file (schema + data). It can be loaded with
        python main.py --restore FILE, or opened and run in MySQL Workbench."""
        tables = list(tables or ALL_TABLES)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        db = quote_ident(self.cfg.database)
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"-- Mortgage Refinance DSS database dump ({datetime.now():%Y-%m-%d %H:%M:%S})\n")
            f.write(f"-- MySQL, schema version {SCHEMA_VERSION}; restore with: python main.py --restore {path.name}\n\n")
            f.write(f"CREATE DATABASE IF NOT EXISTS {db} CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;\nUSE {db};\n")
            f.write("SET NAMES utf8mb4;\nSET FOREIGN_KEY_CHECKS = 0;\n")
            f.write(f"SET time_zone = '{DB_TIME_ZONE}';\n\n")
            for v in reversed(VIEWS):
                f.write(f"DROP VIEW IF EXISTS {quote_ident(v)};\n")
            for t in reversed(tables):
                f.write(f"DROP TABLE IF EXISTS {quote_ident(t)};\n")
            for t in tables:
                ddl = self.query(f"SHOW CREATE TABLE {quote_ident(t)}")[0][1]
                f.write(f"\n{ddl};\n")
                cols = self.column_names(t)
                rows = self.conn.execute(f"SELECT * FROM {quote_ident(t)} ORDER BY 1").raw.fetchall()
                col_sql = ", ".join(quote_ident(c) for c in cols)
                for i in range(0, len(rows), 100):
                    values = ",\n  ".join("(" + ", ".join(self.conn.literal(v) for v in r) + ")" for r in rows[i:i + 100])
                    f.write(f"INSERT INTO {quote_ident(t)} ({col_sql}) VALUES\n  {values};\n")
            if include_views:
                f.write("\n" + VIEWS_SQL.strip() + "\n")
            f.write("\nSET FOREIGN_KEY_CHECKS = 1;\n")
        log_event("BACKUP", f"database dumped to {path}")
        return path

    @classmethod
    def restore_sql(cls, sql_path: Path, cfg: DbConfig | None = None) -> DbConfig:
        """Rebuild the configured database from a .sql dump. The current tables are first saved to backups/."""
        cfg = cfg or load_db_config()
        if cfg is None:
            raise ConnectionProblem("ยังไม่ได้ตั้งค่าการเชื่อมต่อ MySQL (db_config.ini)")
        statements = split_sql(Path(sql_path).read_text(encoding="utf-8"))
        cls.ensure_database(cfg)
        con = Connection(_connect_raw(cfg, cfg.database))
        try:
            probe = cls.__new__(cls)
            probe.cfg, probe.conn = cfg, con
            if probe.existing_tables():
                BACKUP_DIR.mkdir(parents=True, exist_ok=True)
                saved = BACKUP_DIR / f"{cfg.database}_before_restore_{datetime.now():%Y%m%d_%H%M%S}.sql"
                probe.dump_sql(saved, tables=probe.existing_tables(), include_views=False)
            probe._drop_everything()
            for stmt in statements:
                head = stmt.lstrip().upper()
                if head.startswith("CREATE DATABASE") or head.startswith("USE "):
                    continue  # always restore into the configured database
                con.execute(stmt)
            con.commit()
            con.execute("SET FOREIGN_KEY_CHECKS = 1")
            bad = probe.fk_violations([t for t in ALL_TABLES if t in probe.existing_tables()])
        finally:
            con.close()
        if bad:
            raise IntegrityError(f"restored database has FK problems: {bad[:5]}")
        log_event("BACKUP", f"database {cfg.database} restored from {sql_path}")
        return cfg
