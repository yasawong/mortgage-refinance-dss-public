"""Draw the ER diagram and write docs/schema.sql from the real MySQL schema (so both always match the code).

    python tools/make_er_diagram.py   -> docs/er_diagram.mmd, docs/schema.sql (+ docs/er_diagram.png if mmdc is installed)

Uses the MySQL settings in db_config.ini and a temporary database <name>_schema that is dropped afterwards.
"""
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import load_db_config  # noqa: E402
from app.database import ALL_TABLES, TABLES_SQL, VIEWS_SQL, Database  # noqa: E402

DOCS = Path(__file__).resolve().parent.parent / "docs"


def build_mermaid(db) -> str:
    lines = ["erDiagram"]
    for t in ALL_TABLES:
        fk_cols = {fk["from"] for fk in db.foreign_keys(t)}
        lines.append(f"    {t} {{")
        for c in db.columns(t):
            key = "PK" if c["pk"] else ("FK" if c["name"] in fk_cols else "")
            lines.append(f"        {(c['type'] or 'TEXT').lower()} {c['name']} {key}".rstrip())
        lines.append("    }")
    for t in ALL_TABLES:
        for fk in db.foreign_keys(t):
            nullable = not any(c["name"] == fk["from"] and c["notnull"] for c in db.columns(t))
            left = "|o" if nullable else "||"
            lines.append(f'    {fk["table"]} {left}--o{{ {t} : "{fk["from"]}"')
    return "\n".join(lines) + "\n"


def main():
    DOCS.mkdir(exist_ok=True)
    cfg = load_db_config()
    if cfg is None:
        sys.exit("ยังไม่ได้ตั้งค่า MySQL: รัน python main.py --setup-db ก่อน")
    tmp = cfg.with_database(f"{cfg.database}_schema")
    Database.drop_database(tmp)
    db = Database(tmp)
    try:
        text = build_mermaid(db)
    finally:
        db.close()
        Database.drop_database(tmp)
    (DOCS / "er_diagram.mmd").write_text(text, encoding="utf-8")
    print("written docs/er_diagram.mmd")
    (DOCS / "schema.sql").write_text(
        "-- Mortgage Refinance DSS schema (MySQL 8.0.19+). Generated from app/database.py by tools/make_er_diagram.py\n"
        "-- 13 tables with primary keys, foreign keys and CHECK constraints, plus 3 views.\n\n"
        "CREATE DATABASE IF NOT EXISTS refinance_dss CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;\n"
        "USE refinance_dss;\n" + TABLES_SQL + VIEWS_SQL, encoding="utf-8")
    print("written docs/schema.sql")
    if shutil.which("mmdc"):
        subprocess.run(["mmdc", "-i", str(DOCS / "er_diagram.mmd"), "-o", str(DOCS / "er_diagram.png"),
                        "-w", "3200", "-b", "white"], check=True)
        print("written docs/er_diagram.png")
    else:
        print("mmdc not found: paste er_diagram.mmd into https://mermaid.live to export a picture")


if __name__ == "__main__":
    main()
