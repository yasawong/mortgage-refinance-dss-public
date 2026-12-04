#!/usr/bin/env python3
"""Mortgage Refinance & Retention Decision Support System: main module.

This is the only file the user runs. The Controller below owns the database,
the calculation engine, the SQL analytics and the activity log, and every
screen calls the other modules through it.

    python main.py                      open the program (GUI)
    python main.py --import FILE.xlsx   load bank data from Excel
    python main.py --import-borrowers FILE.csv [--analyze]
                                        add borrowers from a CSV file (e.g. the Google Form responses)
    python main.py --insights           print the SQL insights and action plan
    python main.py --snapshot           record today's package rates (historical_package_rates)
    python main.py --dump FILE.sql      back up the database as a .sql text file
    python main.py --restore FILE.sql   rebuild the database from a .sql dump
    python main.py --check              run the self-test (tests/check_system.py)
    python main.py --setup-db           enter the MySQL connection settings again

Requires Python 3.10+ with Tkinter, a running MySQL Server 8.0.19+ (the team uses 8.4 LTS),
and: python -m pip install -r requirements.txt
The MySQL settings are asked once and kept in db_config.ini on this computer (not in git).
"""
from __future__ import annotations

import argparse
import csv
import getpass
import sys
from datetime import datetime
from pathlib import Path

from app import analytics
from app.borrower_import import CsvFormatError, read_borrower_csv
from app.config import BACKUP_DIR, DbConfig, load_db_config, save_db_config
from app.database import ALL_TABLES, ConnectionProblem, Database
from app.validation import MONTHS, InputError, Rule, check_borrower_form, convert, number_text, thai_date
from app.engine import CostInputs, Engine, pmt
from app.logger import log_event, read_log, summarize_log


class Controller:
    """Connects the GUI (or command line) to the database, engine, analytics and log modules."""

    def __init__(self, cfg: DbConfig | None = None):
        self.db = Database(cfg)
        self.engine = Engine(self.db)

    # -- master data ---------------------------------------------------------------
    def import_excel(self, path) -> dict:
        return self.db.import_excel(Path(path))

    def default_appraisal_fee(self) -> float:
        """Issue #8: a typical appraisal fee, so "free appraisal" promotions count without the user typing one.
        It is the average amount the banks themselves put on that promotion (FREE_APPRAISAL, FIXED_AMOUNT)."""
        row = self.db.query("SELECT ROUND(AVG(promotion_value)) FROM package_promotions "
                            "WHERE promotion_type = 'FREE_APPRAISAL' AND calculation_method = 'FIXED_AMOUNT' "
                            "AND active_status = 1 AND promotion_value > 0")
        return float(row[0][0]) if row and row[0][0] is not None else 0.0

    def data_collected_text(self) -> str:
        """'8 พ.ย. 2569 ถึง 3 ธ.ค. 2569' (or one date) for the screens and reports."""
        first, last = self.db.data_collected_range()
        if not last:
            return "-"
        return thai_date(last) if first == last else f"{thai_date(first)} ถึง {thai_date(last)}"

    def data_as_of(self) -> str | None:
        """Issue #19: date the bank data was collected; analyses use the packages valid on it by default."""
        return self.db.data_as_of()

    def package_count(self) -> int:
        return self.db.query("SELECT COUNT(*) FROM refinance_packages")[0][0]

    def bank_codes(self) -> list[str]:
        return [r[0] for r in self.db.query("SELECT bank_code FROM banks ORDER BY bank_code")]

    def cascade_children(self, table: str) -> list[str]:
        """Tables whose rows are deleted together with a row of `table` (ON DELETE CASCADE)."""
        out = []
        for t in ALL_TABLES:
            for fk in self.db.foreign_keys(t):
                if fk["table"] == table and fk["on_delete"] == "CASCADE" and t not in out:
                    out.append(t)
        return out

    # -- borrowers -----------------------------------------------------------------
    def save_borrower(self, f: dict, name_prefix: str = "") -> int:
        """Validate the form (Thai message listing every wrong field), then save it in one transaction."""
        v = check_borrower_form(f, set(self.bank_codes()))
        c = self.db.conn
        c.begin()   # borrower, loans and retention offer are saved together or not at all
        try:
            bid = c.execute(
                "INSERT INTO borrowers (borrower_name, age, monthly_income, other_debt_payment, "
                "maximum_affordable_payment, property_appraised_value, expected_holding_months) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name_prefix + (v["name"] or "ไม่ระบุชื่อ"), v["age"], v["income"], v["other"], v["maxpay"],
                 v["property"], v["holding"])).lastrowid
            self._write_loans(bid, v, f)
            c.commit()
        except Exception:
            c.rollback()
            raise
        log_event("CRUD", f"CREATE borrower {bid}" + (" + multipurpose loan" if f.get("has_multi") else "")
                  + (" + retention" if f.get("has_retention") else ""))
        return bid

    def update_borrower(self, bid: int, f: dict) -> None:
        """Overwrite a saved borrower with the form (DB4). Loans keep their loan_id; a multipurpose loan or
        retention offer that is no longer ticked is removed, so the next analysis reads exactly the screen."""
        v = check_borrower_form(f, set(self.bank_codes()))
        c = self.db.conn
        c.begin()
        try:
            c.execute("UPDATE borrowers SET borrower_name = ?, age = ?, monthly_income = ?, other_debt_payment = ?, "
                      "maximum_affordable_payment = ?, property_appraised_value = ?, expected_holding_months = ? "
                      "WHERE borrower_id = ?",
                      (v["name"] or "ไม่ระบุชื่อ", v["age"], v["income"], v["other"], v["maxpay"],
                       v["property"], v["holding"], bid))
            self._write_loans(bid, v, f)
            c.commit()
        except Exception:
            c.rollback()
            raise
        log_event("CRUD", f"UPDATE borrower {bid} from the main form")

    def _write_loans(self, bid: int, v: dict, f: dict) -> None:
        """Make existing_loans and retention_offers of `bid` match the form (inside the caller's transaction)."""
        c = self.db.conn
        bank = v["bank"]
        wanted = {"HOME_LOAN": (v["hbal"], v["hrate"], v["hmonths"])}
        if f.get("has_multi"):
            wanted["MULTIPURPOSE_LOAN"] = (v["mbal"], v["mrate"], v["mmonths"])
        have = {r["loan_type"]: r["loan_id"] for r in
                c.execute("SELECT loan_id, loan_type FROM existing_loans WHERE borrower_id = ?", (bid,)).fetchall()}
        for loan_type, (bal, rate, months) in wanted.items():
            payment = round(pmt(bal, rate, months), 2)
            if loan_type in have:
                c.execute("UPDATE existing_loans SET current_bank_code = ?, outstanding_balance = ?, "
                          "current_interest_rate = ?, current_monthly_payment = ?, remaining_months = ? "
                          "WHERE loan_id = ?", (bank, bal, rate, payment, months, have[loan_type]))
            else:
                c.execute("INSERT INTO existing_loans (borrower_id, loan_type, current_bank_code, outstanding_balance, "
                          "current_interest_rate, current_monthly_payment, remaining_months) VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (bid, loan_type, bank, bal, rate, payment, months))
        for loan_type, loan_id in have.items():
            if loan_type not in wanted:
                c.execute("DELETE FROM existing_loans WHERE loan_id = ?", (loan_id,))
        latest = c.execute("SELECT retention_id FROM retention_offers WHERE borrower_id = ? "
                           "ORDER BY retention_id DESC LIMIT 1", (bid,)).fetchall()
        if not f.get("has_retention"):
            c.execute("DELETE FROM retention_offers WHERE borrower_id = ?", (bid,))
        else:
            offer = (bank, v["rhome"], v["rmulti"], v["rterm"], v["rfee"], v["rcash"])
            if latest:
                c.execute("UPDATE retention_offers SET current_bank_code = ?, home_rate = ?, multipurpose_rate = ?, "
                          "term_months = ?, upfront_fee = ?, cashback = ? WHERE retention_id = ?",
                          (*offer, latest[0][0]))
            else:
                c.execute("INSERT INTO retention_offers (borrower_id, current_bank_code, home_rate, multipurpose_rate, "
                          "term_months, upfront_fee, cashback) VALUES (?, ?, ?, ?, ?, ?, ?)", (bid, *offer))

    def analyze_unsaved(self, f: dict, inputs: CostInputs):
        """Analyse the form without keeping anything (DB4 "calculate only"). The engine reads from the database,
        so the borrower is stored for the moment of the calculation and removed right after (cascade);
        no analysis_runs row is written. Returns (None, results)."""
        bid = self.save_borrower(f, name_prefix="(ชั่วคราว) ")
        try:
            return self.engine.analyze(bid, inputs, persist=False)
        finally:
            self.db.conn.execute("DELETE FROM borrowers WHERE borrower_id = ?", (bid,))
            self.db.conn.commit()
            log_event("CRUD", f"temporary borrower {bid} removed after a calculate-only analysis")

    def load_borrower(self, bid: int) -> dict:
        b = self.db.query("SELECT * FROM borrowers WHERE borrower_id = ?", (bid,))[0]
        loans = {r["loan_type"]: r for r in self.db.query("SELECT * FROM existing_loans WHERE borrower_id = ?", (bid,))}
        ret = self.db.query("SELECT * FROM retention_offers WHERE borrower_id = ? ORDER BY retention_id DESC LIMIT 1", (bid,))
        s = lambda v: "" if v is None else (number_text(v, exact=True) if isinstance(v, float) else str(v))
        fields = {"name": s(b["borrower_name"]), "age": s(b["age"]), "income": s(b["monthly_income"]),
                  "other": s(b["other_debt_payment"]), "maxpay": s(b["maximum_affordable_payment"]),
                  "property": s(b["property_appraised_value"]), "holding": s(b["expected_holding_months"])}
        # every loan and retention field is returned, empty when the borrower has none, so the screen does not keep
        # the previous borrower's values (memo 3 Dec 2026)
        fields.update(mbal="", mrate="", mmonths="", rhome="", rmulti="", rterm="", rfee="0", rcash="0")
        home, multi = loans.get("HOME_LOAN"), loans.get("MULTIPURPOSE_LOAN")
        if home:
            fields.update(bank=home["current_bank_code"], hbal=s(home["outstanding_balance"]),
                          hrate=s(home["current_interest_rate"]), hmonths=s(home["remaining_months"]))
        if multi:
            fields.update(mbal=s(multi["outstanding_balance"]), mrate=s(multi["current_interest_rate"]),
                          mmonths=s(multi["remaining_months"]))
        if ret:
            r = ret[0]
            fields.update(rhome=s(r["home_rate"]), rmulti=s(r["multipurpose_rate"]), rterm=s(r["term_months"]),
                          rfee=s(r["upfront_fee"]), rcash=s(r["cashback"]))
        return {"fields": fields, "has_multi": multi is not None, "has_retention": bool(ret)}

    def search_borrowers(self, keyword: str = ""):
        sql = ("SELECT b.borrower_id, b.borrower_name, b.age, b.monthly_income, b.property_appraised_value, "
               "COUNT(l.loan_id) AS loans, b.created_at FROM borrowers b "
               "LEFT JOIN existing_loans l ON l.borrower_id = b.borrower_id "
               "WHERE b.borrower_name LIKE ? OR CAST(b.borrower_id AS CHAR) LIKE ? "
               "GROUP BY b.borrower_id ORDER BY b.borrower_id DESC")
        cur = self.db.conn.execute(sql, (f"%{keyword}%", f"%{keyword}%"))
        return [d[0] for d in cur.description], [tuple(r) for r in cur.fetchall()]

    # -- analysis ------------------------------------------------------------------
    def analyze(self, borrower_id: int, inputs: CostInputs):
        return self.engine.analyze(borrower_id, inputs)

    def last_rejected(self):
        return self.engine.last_rejected

    NEW_TERM_RULE = Rule("ระยะผ่อนสัญญาใหม่ (เดือน)", "int", *MONTHS, required=False)

    def import_borrowers_csv(self, path, analyze: bool = False, inputs: CostInputs | None = None) -> dict:
        """Add every borrower in a CSV file (text file). Each row is checked like the main window; a wrong row
        is reported and skipped, the others are saved. A borrower code (name) already in the database is skipped, so the same
        Google Form export can be imported again after new responses come in. With analyze=True every new
        borrower is analysed with the default assumptions, except three taken from the borrower's answers:
        comparison period = holding period, new term = the term asked for (empty = remaining months of the
        home loan, so the end date stays the same) and "no MRTA" when they will not buy MRTA. The term and the
        MRTA answer are not columns of borrowers; analysis_runs keeps them for each run."""
        rows, no_consent, has_consent = read_borrower_csv(path)
        out = {"added": [], "duplicates": [], "errors": [], "no_consent": no_consent, "analyzed": 0,
               "consent_column": has_consent, "warnings": []}
        known = {r[0] for r in self.db.query("SELECT borrower_name FROM borrowers")}
        banks = set(self.bank_codes())
        plans = {}
        for line, form in rows:
            name = form["name"].strip()
            if name and name in known:
                out["duplicates"].append((line, name))
                continue
            problems: list[str] = []
            term = convert(self.NEW_TERM_RULE, form.get("term"), problems)
            try:
                check_borrower_form(form, banks)
            except InputError as exc:
                problems = exc.problems + problems
            if problems:
                out["errors"].append((line, " | ".join(problems)))
                continue
            try:
                bid = self.save_borrower(form)
            except InputError as exc:
                out["errors"].append((line, " | ".join(exc.problems)))
                continue
            except Exception as exc:   # a database rule the form check does not cover
                out["errors"].append((line, self.db.explain_error(exc, "borrowers")))
                continue
            known.add(name)
            out["added"].append((line, bid, name))
            out["warnings"] += [(line, name, w) for w in self.data_warnings(bid, term)]
            plans[bid] = (term, bool(form.get("no_mrta")))
        if analyze and out["added"]:
            fee = self.default_appraisal_fee()
            for _, bid, _ in out["added"]:
                holding, remaining = self.db.query(
                    "SELECT b.expected_holding_months, l.remaining_months FROM borrowers b "
                    "JOIN existing_loans l ON l.borrower_id = b.borrower_id AND l.loan_type = 'HOME_LOAN' "
                    "WHERE b.borrower_id = ?", (bid,))[0]
                term, no_mrta = plans[bid]
                run = inputs or CostInputs(comparison_months=int(holding), new_term_months=int(term or remaining),
                                           appraisal_fee_baht=fee, exclude_mrta_required=no_mrta)
                self.engine.analyze(bid, run)
                out["analyzed"] += 1
        log_event("IMPORT", f"{Path(path).name}: borrowers added={len(out['added'])}, duplicates={len(out['duplicates'])}, "
                            f"errors={len(out['errors'])}, no consent={len(no_consent)}, analyzed={out['analyzed']}"
                            + ("" if has_consent else ", WARNING no consent column: consent not checked"))
        return out

    def data_warnings(self, bid: int, new_term: int | None = None) -> list[str]:
        """Answers that pass the checks but look mistyped (real Google Form answers, 3 Dec 2026): saved, then flagged
        so the team asks the borrower. Debt above the property value, a current payment above the income, and a
        new term much shorter than the months left (months typed as years, or the holding period typed here)."""
        b = self.db.query("SELECT * FROM borrowers WHERE borrower_id = ?", (bid,))[0]
        loans = self.db.query("SELECT * FROM existing_loans WHERE borrower_id = ?", (bid,))
        debt = sum(float(l["outstanding_balance"]) for l in loans)
        prop, income = float(b["property_appraised_value"]), float(b["monthly_income"])
        pay = sum(pmt(float(l["outstanding_balance"]), float(l["current_interest_rate"]), int(l["remaining_months"]))
                  for l in loans)
        out = []
        if debt > prop:
            out.append(f"ยอดหนี้รวม {debt:,.0f} บาท มากกว่าราคาประเมิน {prop:,.0f} บาท (LTV {debt * 100 / prop:,.0f}%)")
        if income > 0 and pay > income:
            out.append(f"ค่างวดสัญญาเดิมโดยประมาณ {pay:,.0f} บาทต่อเดือน สูงกว่ารายได้ {income:,.0f} บาท "
                       "(ตรวจยอดหนี้และระยะเวลาคงเหลือ)")
        home = next((l for l in loans if l["loan_type"] == "HOME_LOAN"), None)
        if new_term and home and new_term * 2 < int(home["remaining_months"]):
            out.append(f"ระยะผ่อนสัญญาใหม่ {new_term} เดือน สั้นกว่าครึ่งของระยะคงเหลือ {home['remaining_months']} เดือน "
                       "(ตรวจว่ากรอกเป็นปี หรือกรอกระยะที่ตั้งใจถือสัญญาหรือไม่)")
        return out

    @staticmethod
    def borrower_csv_preview(path) -> tuple[int, bool]:
        """Issue #20: (rows that would be imported, whether the file has a consent column), read before importing."""
        rows, _, has_consent = read_borrower_csv(path)
        return len(rows), has_consent

    @staticmethod
    def format_borrower_import(out: dict) -> str:
        lines = [f"เพิ่มผู้กู้ {len(out['added'])} ราย"
                 + (f" และวิเคราะห์แล้ว {out['analyzed']} ราย" if out["analyzed"] else "")]
        if not out.get("consent_column", True):   # Issue #20: imported, but say clearly that consent was not checked
            lines.append(f"คำเตือน: {CONSENT_WARNING} (เพิ่ม {len(out['added'])} ราย)")
        if out["duplicates"]:
            lines.append(f"ข้ามรหัสผู้กู้ที่มีอยู่แล้ว {len(out['duplicates'])} ราย: "
                         + ", ".join(f"แถว {n} ({name})" for n, name in out["duplicates"]))
        if out["no_consent"]:
            lines.append(f"ข้ามผู้ที่ไม่ยินยอม {len(out['no_consent'])} ราย: แถว " + ", ".join(map(str, out["no_consent"])))
        for n, why in out["errors"]:
            lines.append(f"แถว {n} ไม่ได้บันทึก: {why}")
        for n, name, why in out.get("warnings", []):
            lines.append(f"แถว {n} ({name}) บันทึกแล้ว แต่ข้อมูลดูผิดปกติ ควรถามผู้กู้: {why}")
        return "\n".join(lines)

    def export_results_csv(self, results, path):
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["rank", "scenario", "bank", "code", "name", "first_payment", "max_payment", "interest",
                        "upfront", "ending_balance", "economic_cost", "break_even_month", "warnings"])
            for r in results:
                w.writerow([r.rank, r.scenario, r.bank, r.code, r.name, round(r.first_payment, 2), round(r.max_payment, 2),
                            round(r.interest, 2), round(r.upfront, 2), round(r.ending, 2), round(r.cost, 2), r.be,
                            "; ".join(r.warnings)])
        log_event("EXPORT", f"analysis results written to {path}")

    # -- insights ------------------------------------------------------------------
    def run_insights(self):
        insights = analytics.run_all(self.db)
        log_event("INSIGHT", f"ran {len(insights)} SQL insights")
        return insights

    prioritized_actions = staticmethod(analytics.prioritized_actions)

    def rate_history(self):
        return analytics.rate_history_report(self.db)

    def take_snapshot(self, snapshot_date: str | None = None) -> int:
        snapshot_date = snapshot_date or datetime.now().date().isoformat()
        added = analytics.take_snapshot(self.db, snapshot_date)
        log_event("SNAPSHOT", f"{added} package rates recorded for {snapshot_date}")
        return added

    @staticmethod
    def format_insight(ins) -> str:
        out = [ins.title, "", f"คำถาม: {ins.question}", "", "สถิติ:"]
        out += [f"  - {k}: {v}" for k, v in ins.stats]
        out += ["", "สิ่งที่พบ:"] + [f"  {i}. {t}" for i, t in enumerate(ins.findings, 1)]
        if ins.actions:
            out += ["", "Action plan (เรียงตามลำดับความสำคัญ):"]
        for a in sorted(ins.actions, key=lambda a: a["priority"]):
            impact = f" [ผลกระทบประมาณ {a['impact_baht']:,.0f} บาท/ปี ต่อวงเงิน 1 ล้าน]" if a["impact_baht"] else ""
            out.append(f"  P{a['priority']}. {a['action']}{impact}")
            out.append(f"      เหตุผล: {a['basis']}")
        out += ["", "ข้อจำกัด:"] + [f"  - {t}" for t in ins.limitations]
        return "\n".join(out)

    @staticmethod
    def format_plan(actions) -> str:
        out = ["แผนปฏิบัติการรวม เรียงตามผลกระทบโดยประมาณ (บาท/ปี ต่อวงเงิน 1 ล้านบาท)", ""]
        for i, a in enumerate(actions, 1):
            impact = f"{a['impact_baht']:,.0f} บาท" if a["impact_baht"] is not None else "ประเมินเป็นเงินไม่ได้"
            out.append(f"{i}. [{impact}] {a['action']}")
            out.append(f"   จาก Insight: {a['insight']} | เหตุผล: {a['basis']}")
        return "\n".join(out)

    def export_insight_report(self, insights, path):
        text = [f"Insight report ({datetime.now():%Y-%m-%d %H:%M})",
                f"ข้อมูลแพ็กเกจเก็บระหว่าง {self.data_collected_text()} (เทียบแพ็กเกจที่ยังไม่หมดอายุ ณ {thai_date(self.data_as_of())})", "=" * 60]
        for ins in insights:
            text += ["", self.format_insight(ins), "", "SQL:", ins.sql.strip(), "-" * 60]
        text += ["", self.format_plan(self.prioritized_actions(insights))]
        Path(path).write_text("\n".join(text), encoding="utf-8")
        log_event("EXPORT", f"insight report written to {path}")

    # -- backup and log ------------------------------------------------------------
    @staticmethod
    def default_backup_name() -> str:
        return f"refinance_backup_{datetime.now():%Y%m%d_%H%M}.sql"

    def backup(self, path) -> Path:
        return self.db.dump_sql(Path(path))

    @staticmethod
    def read_log(category=None):
        return read_log(category=category)

    @staticmethod
    def log_summary():
        return summarize_log()


CONSENT_WARNING = ("ไฟล์ไม่มีคอลัมน์ความยินยอม ระบบจึงตรวจไม่ได้ว่าเจ้าของข้อมูลยินยอม "
                   "ใช้ข้อมูลเฉพาะเมื่อมีหลักฐานความยินยอมของทุกรายแล้ว")

NOT_CONFIGURED = ("ยังไม่มีการตั้งค่า MySQL: เปิด python main.py (หน้าจอ) ครั้งแรก หรือรัน python main.py --setup-db "
                  "หรือตั้งค่า environment variable MYSQL_HOST, MYSQL_USER, MYSQL_PASSWORD")


def use_utf8_output() -> None:
    """Print UTF-8 when stdout/stderr is a pipe or a file in another encoding. On Windows such a stream uses the
    machine's code page (cp1252 has no Thai; cp874 has Thai but not "≥"), so --insights, --snapshot and
    --import-borrowers stopped with UnicodeEncodeError while printing. A console is already UTF-8 and is left as is."""
    for stream in (sys.stdout, sys.stderr):
        if (getattr(stream, "encoding", "") or "").lower().replace("-", "") != "utf8" and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def ask_config_in_terminal(current: DbConfig | None, error: str | None) -> DbConfig | None:
    """Command-line version of the connection window (used by --import, --insights, --check ...)."""
    if error:
        print("!", error)
    if not sys.stdin.isatty():
        print(NOT_CONFIGURED)
        return None
    cur = current or DbConfig()
    print("ตั้งค่าการเชื่อมต่อ MySQL (กด Enter เพื่อใช้ค่าในวงเล็บ)")
    ask = lambda label, default: input(f"  {label} [{default}]: ").strip() or str(default)
    try:
        cfg = DbConfig(host=ask("Host", cur.host), port=int(ask("Port", cur.port)), user=ask("User", cur.user),
                       password=getpass.getpass("  Password: "), database=ask("ชื่อฐานข้อมูล", cur.database))
        Database.ensure_database(cfg)
    except EOFError:      # Windows: stdin connected to NUL answers isatty() = True, but nobody can type
        print()
        print(NOT_CONFIGURED)
        return None
    except (ValueError, ConnectionProblem) as exc:
        print("!", exc)
        return None
    print("บันทึกการตั้งค่าใน", save_db_config(cfg))
    return cfg


def connect(gui: bool, force_setup: bool = False) -> "Controller | None":
    """Open the database with the saved settings, asking the user for them when missing or not working."""
    cfg, error = (None if force_setup else load_db_config()), None
    for _ in range(5):
        if cfg is not None:
            try:
                return Controller(cfg)
            except ConnectionProblem as exc:
                error = str(exc)
        if gui:
            from app.gui_connect import ask_connection
            cfg = ask_connection(cfg or load_db_config(), error)
        else:
            cfg = ask_config_in_terminal(cfg or load_db_config(), error)
        if cfg is None:
            return None
    return None


def main(argv=None) -> int:
    use_utf8_output()
    parser = argparse.ArgumentParser(description="Mortgage Refinance & Retention DSS")
    parser.add_argument("--import", dest="import_file", metavar="XLSX")
    parser.add_argument("--import-borrowers", metavar="CSV", help="add borrowers from a CSV file (Google Form responses)")
    parser.add_argument("--analyze", action="store_true", help="with --import-borrowers: analyse every new borrower")
    parser.add_argument("--insights", action="store_true")
    parser.add_argument("--dump", metavar="SQL")
    parser.add_argument("--restore", metavar="SQL")
    parser.add_argument("--snapshot", action="store_true", help="record today's package rates in historical_package_rates")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--setup-db", action="store_true", help="enter the MySQL connection settings again")
    args = parser.parse_args(argv)
    cli = bool(args.import_file or args.import_borrowers or args.insights or args.dump or args.snapshot or args.check or args.restore)

    if args.setup_db and cli:
        if connect(gui=False, force_setup=True) is None:
            return 1
    if args.check:
        cfg = load_db_config() or ask_config_in_terminal(None, None)
        if cfg is None:
            return 1
        from tests.check_system import run_checks
        return 0 if run_checks(cfg=cfg) else 1
    if args.restore:
        cfg = load_db_config() or ask_config_in_terminal(None, None)
        if cfg is None:
            return 1
        Database.restore_sql(Path(args.restore), cfg)
        print(f"restored MySQL database {cfg.database} from {args.restore}")
        return 0
    if cli:
        ctl = connect(gui=False)
        if ctl is None:
            return 1
    else:
        try:
            from app.gui_main import MainWindow
        except ImportError as exc:
            print("ไม่พบ Tkinter:", exc)
            return 1
        ctl = connect(gui=True, force_setup=args.setup_db)
        if ctl is None:
            return 1
        MainWindow(ctl).mainloop()
        return 0
    if args.import_file:
        out = ctl.import_excel(args.import_file)
        for t, v in out["summary"].items():
            print(f"{t:28s} {v['rows']:5d} rows  (deleted {v['deleted']})")
        for w in out["warnings"]:
            print("WARNING:", w)
    if args.import_borrowers:
        try:
            print(ctl.format_borrower_import(ctl.import_borrowers_csv(args.import_borrowers, analyze=args.analyze)))
        except (CsvFormatError, OSError) as exc:
            print("!", exc)
            return 1
    if args.insights:
        insights = ctl.run_insights()
        print(f"ข้อมูลแพ็กเกจเก็บระหว่าง {ctl.data_collected_text()} (เทียบแพ็กเกจที่ยังไม่หมดอายุ ณ {thai_date(ctl.data_as_of())})")
        for ins in insights:
            print("\n" + ctl.format_insight(ins))
        print("\n" + ctl.format_plan(ctl.prioritized_actions(insights)))
    if args.snapshot:
        print("snapshot rows added:", ctl.take_snapshot())
        print(ctl.format_insight(ctl.rate_history()))
    if args.dump:
        BACKUP_DIR.mkdir(exist_ok=True)
        print("written", ctl.backup(args.dump))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConnectionProblem as exc:   # MySQL stopped or settings changed: a clear message instead of a traceback
        print("!", exc)
        sys.exit(1)
