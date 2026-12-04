"""Paths, database connection settings and constants shared by every module."""
from __future__ import annotations

import configparser
import os
from dataclasses import asdict, dataclass, replace
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = BASE_DIR / "logs"
LOG_PATH = LOG_DIR / "app.log"
BACKUP_DIR = BASE_DIR / "backups"
DEFAULT_EXCEL = BASE_DIR / "data" / "final_refinance_master_data.xlsx"

# MySQL connection settings live in this file on each computer. It is listed in .gitignore,
# so the password never goes to GitHub. The program creates it on first run.
DB_CONFIG_PATH = BASE_DIR / "db_config.ini"

# Increase when the table design changes; database.py backs up the old tables and rebuilds them.
# Version 3 = first MySQL version (versions 1-2 were SQLite).
# Version 4 = rule types CUSTOMER_GROUP (P12) and MAXIMUM_INCOME, promotion method FULL_COST (D3),
# analysis_runs.exclude_mrta_required (P6) and dsr_limit_percent (R2/DB2), rule types MINIMUM_AGE / MAXIMUM_AGE
# (age when applying) and refinance_packages.low_payment_* (P11).
SCHEMA_VERSION = 4

# Oldest MySQL server the program accepts: CHECK constraints are enforced from 8.0.16 and
# "INSERT ... AS new ON DUPLICATE KEY UPDATE" needs 8.0.19. The team installs 8.4 LTS.
MIN_MYSQL_VERSION = (8, 0, 19)

# Thai time for CURRENT_TIMESTAMP, CURDATE() and created_at columns.
DB_TIME_ZONE = "+07:00"

# Legal ceilings used in upfront-cost estimates (Thai Land Department / Revenue Department).
MORTGAGE_FEE_CAP_BAHT = 200_000      # ค่าจดจำนอง 1% ของวงเงินจำนอง สูงสุด 200,000 บาท
STAMP_DUTY_CAP_BAHT = 10_000         # อากรแสตมป์สัญญากู้ 0.05% สูงสุด 10,000 บาท


@dataclass(frozen=True)
class DbConfig:
    host: str = "localhost"
    port: int = 3306
    user: str = "root"
    password: str = ""
    database: str = "refinance_dss"

    def with_database(self, name: str) -> "DbConfig":
        return replace(self, database=name)


ENV_KEYS = {"host": "MYSQL_HOST", "port": "MYSQL_PORT", "user": "MYSQL_USER",
            "password": "MYSQL_PASSWORD", "database": "MYSQL_DATABASE"}


def load_db_config(path: Path = DB_CONFIG_PATH) -> DbConfig | None:
    """Settings from db_config.ini, overridden by MYSQL_* environment variables (used by GitHub Actions).
    Returns None when neither exists, so the program knows to ask the user."""
    values: dict = {}
    if path.exists():
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(path, encoding="utf-8")
        if parser.has_section("mysql"):
            values.update({k: v for k, v in parser["mysql"].items() if k in ENV_KEYS})
    values.update({k: os.environ[env] for k, env in ENV_KEYS.items() if env in os.environ})
    if not values:
        return None
    if "port" in values:
        values["port"] = int(values["port"])
    return DbConfig(**values)


def save_db_config(cfg: DbConfig, path: Path = DB_CONFIG_PATH) -> Path:
    parser = configparser.ConfigParser(interpolation=None)
    parser["mysql"] = {k: str(v) for k, v in asdict(cfg).items()}
    with open(path, "w", encoding="utf-8") as f:
        f.write("# MySQL connection for this computer only. Do not commit this file (it is in .gitignore).\n")
        parser.write(f)
    try:
        os.chmod(path, 0o600)  # readable by this user only (no effect on Windows)
    except OSError:
        pass
    return path
