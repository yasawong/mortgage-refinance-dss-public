"""Self-test: python main.py --check

Creates two throw-away MySQL databases (<name>_check and <name>_check_restore) on the
configured server, imports the Excel file and checks schema, keys, import safety, CRUD,
the engine fixes, the SQL insights and backup/restore. Prints PASS/FAIL per check and
drops both databases at the end; the real database is not touched.
"""
from __future__ import annotations

import csv
import re
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

from app import analytics
from app.config import DEFAULT_EXCEL, DbConfig, load_db_config
from app.database import ALL_TABLES, MASTER_TABLES, PRIMARY_KEYS, Database, ImportError_, IntegrityError
from app.engine import CostInputs, Engine
from app.logger import read_log

LOOKUP_TABLES = {"banks", "package_groups"}  # limited-size reference tables (reference_rates grows: Issue #3)


def reference_reasons(db, pkg, amount, secured_total, prop, age, term, income):
    """Plain-Python version of the eligibility checks, used only to cross-check ELIGIBILITY_SQL."""
    out = []
    if (pkg["minimum_loan_amount_baht"] or 0) > 0 and amount < pkg["minimum_loan_amount_baht"]:
        out.append("min")
    if (pkg["maximum_loan_amount_baht"] or 0) > 0 and amount > pkg["maximum_loan_amount_baht"]:
        out.append("max")
    ltv = secured_total * 100.0 / prop
    if (pkg["maximum_ltv_percent"] or 0) > 0 and ltv > pkg["maximum_ltv_percent"]:
        out.append("ltv")
    if (pkg["maximum_borrower_age_at_end"] or 0) > 0 and age + term / 12 > pkg["maximum_borrower_age_at_end"]:
        out.append("age")
    if (pkg["maximum_term_months"] or 0) > 0 and term > pkg["maximum_term_months"]:
        out.append("term")
    actual = {"MINIMUM_INCOME": income, "MAXIMUM_INCOME": income, "MAXIMUM_LTV": ltv, "MAXIMUM_AGE_AT_END": age + term / 12,
              "MINIMUM_AGE": age, "MAXIMUM_AGE": age}
    rules = db.query("SELECT * FROM package_eligibility_rules WHERE package_code = ? AND active_status = 1",
                     (pkg["package_code"],))
    allowed = [r["rule_value"] or "" for r in rules if r["rule_type"] == "ALLOWED_LOAN_TYPE"]
    if pkg["loan_category"] == "HOME_FOR_CASH" and allowed and not any("MULTIPURPOSE_LOAN" in a for a in allowed):
        out.append("loan_type")
    if any(r["rule_type"] == "CUSTOMER_GROUP" and r["rule_value"] != "RETAIL" for r in rules):
        out.append("customer_group")
    for r in rules:
        if r["rule_type"] in actual:
            v, t = actual[r["rule_type"]], float(r["rule_value"])
            ok = {">=": v >= t, "<=": v <= t, "=": v == t}.get(r["operator"], True)
            if not ok:
                out.append("rule")
    return out


def gui_smoke(db, eng) -> str:
    """Build the real windows and click through one analysis. Message boxes are recorded instead of shown.
    A machine without a screen skips it (GitHub Actions runs the checks under xvfb, which gives one)."""
    import time
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox
    except ImportError:
        return "ข้าม: Python นี้ไม่มี tkinter"
    try:
        tk.Tk().destroy()
    except tk.TclError:
        return "ข้าม: เครื่องนี้ไม่มีหน้าจอให้เปิด Tkinter"
    from main import Controller
    from app.gui_main import MainWindow, FIELDS
    from app.gui_crud import CrudWindow
    from app.gui_insights import InsightWindow
    ctl = Controller.__new__(Controller)
    ctl.db, ctl.engine = db, eng
    errors: list[str] = []
    saved = messagebox.showerror, messagebox.showinfo, messagebox.showwarning, messagebox.askyesno
    messagebox.showerror = lambda title, text="", **_: errors.append(f"{title}: {text}")
    messagebox.showinfo = messagebox.showwarning = lambda *_, **__: None
    messagebox.askyesno = lambda *_, **__: False
    w = MainWindow(ctl)
    state: dict = {"error": None, "result": "", "deadline": time.time() + 120}

    def step(fn):              # run one step inside the main loop; stop the loop on any failure
        def run():
            try:
                fn()
            except BaseException as exc:   # noqa: BLE001 - reported by the check
                state["error"] = exc
                w.quit()
        return run

    def start():
        assert set(FIELDS) <= set(w.v), "a form field has no variable"
        assert float(w.v["appraisal"].get()) > 0, "default appraisal fee not filled"
        assert w.v["asof"].get() == db.data_as_of(), ("data as-of date not filled", w.v["asof"].get())   # Issue #19
        w.multi_var.set(False)
        for key, value in dict(name="GUI smoke", age="38", income="90000", other="0", maxpay="25000",
                               property="4000000", holding="36", bank="BBL", hbal="2500000", hrate="4.5",
                               hmonths="228").items():
            w.v[key].set(value)
        w.analyze()            # runs in a worker thread, like a real click
        w.after(200, step(wait))

    def wait():
        assert not errors, errors
        if not getattr(w, "all_rows", None):
            assert time.time() < state["deadline"], "the analysis did not finish"
            w.after(200, step(wait))
            return
        w.show_all_options()
        w.results.selection_set(w.results.get_children()[0])
        w.show_detail()
        assert w.detail.get().startswith(w.all_rows[0].code), w.detail.get()[:80]
        assert "ยังไม่หมดอายุ ณ" in w.summary.cget("text"), w.summary.cget("text")[-300:]
        # 4 Dec 2026: a long label (Retention term, other debt) squeezed every entry of the 340 px form until
        # values such as 1,890,000 were cut off; labels now wrap, so each entry keeps room for 9 digits
        from tkinter import ttk

        def entries(widget):
            for child in widget.winfo_children():
                yield from ([child] if isinstance(child, (ttk.Entry, ttk.Combobox)) else []) or entries(child)
        widths = [e.winfo_width() for e in entries(w) if e.winfo_ismapped() and e.winfo_rootx() < w.winfo_rootx() + 400]
        assert widths and min(widths) >= 140, sorted(widths)[:5]
        w.after(500, step(windows))   # let the charts draw first (they wait 60 ms)

    def windows():
        crud = CrudWindow(w, ctl, w.status)
        crud.update()
        crud.destroy()
        # Issue #20: a borrower CSV without a consent column asks first; answering "no" imports nothing
        no_column = Path(tempfile.mkdtemp(prefix="dss_gui_")) / "no_consent.csv"
        no_column.write_text("name,age,income,property,holding,bank,hbal,hrate,hmonths\n"
                             "GUI-NO-CONSENT,45,70000,3000000,60,KTB,1800000,5.1,200\n", encoding="utf-8")
        asked: list[str] = []
        real_open, real_ask = filedialog.askopenfilename, messagebox.askyesno
        filedialog.askopenfilename = lambda **_: str(no_column)
        messagebox.askyesno = lambda title, *_, **__: asked.append(title) or False
        try:
            w.import_borrowers()
        finally:
            filedialog.askopenfilename, messagebox.askyesno = real_open, real_ask
        assert asked == ["ไฟล์ไม่มีคอลัมน์ความยินยอม"], asked
        assert not db.query("SELECT 1 FROM borrowers WHERE borrower_name = 'GUI-NO-CONSENT'"), "imported without consent"
        ins = InsightWindow(w, ctl)
        ins.update()
        assert not errors, errors
        # buttons that hit the database or the disk show an error message instead of failing silently
        ins.run()

        def broken():
            raise RuntimeError("ทดสอบ: ฐานข้อมูลมีปัญหา")

        real = ctl.take_snapshot, ctl.rate_history, messagebox.askyesno, filedialog.asksaveasfilename
        ctl.take_snapshot = ctl.rate_history = broken
        messagebox.askyesno = lambda *_, **__: True
        filedialog.asksaveasfilename = lambda **_: str(Path(tempfile.gettempdir()) / "no_such_folder_dss" / "x.txt")
        try:
            ins.snapshot()
            ins.listbox.selection_clear(0, "end")
            ins.listbox.selection_set(len(ins.insights) + 1)
            ins.show()
            ins.export_txt()
        finally:
            ctl.take_snapshot, ctl.rate_history, messagebox.askyesno, filedialog.asksaveasfilename = real
        shown = list(errors)
        errors.clear()
        assert [s.split(" ไม่สำเร็จ")[0] for s in shown] == [
            "Insight error: บันทึก snapshot", "Insight error: เปิดรายงาน snapshot", "Insight error: บันทึกรายงาน"], shown
        ins.destroy()
        state["result"] = (f"form {len(FIELDS)} fields, {len(w.all_rows)} options shown, detail, charts, "
                           "CRUD and Insight windows opened without an error")
        w.quit()

    try:
        w.after(500, step(start))      # start-up work (check_database) runs 200 ms after the window opens
        w.mainloop()
        if state["error"] is not None:
            raise state["error"]
        return state["result"]
    finally:
        messagebox.showerror, messagebox.showinfo, messagebox.showwarning, messagebox.askyesno = saved
        w.destroy()


def use_utf8_output() -> None:
    """พิมพ์ผลเป็น UTF-8 เสมอ เมื่อ stdout ถูกส่งต่อเข้า pipe หรือไฟล์ (เช่น Stop hook หรือ > out.txt)
    Windows ใช้ encoding ของเครื่อง (เช่น cp1252) ซึ่งพิมพ์ภาษาไทยไม่ได้ และทำให้ชุดตรวจล้มตอนพิมพ์ผล"""
    for stream in (sys.stdout, sys.stderr):
        if (getattr(stream, "encoding", "") or "").lower().replace("-", "") != "utf8" and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def run_checks(excel: Path = DEFAULT_EXCEL, cfg: DbConfig | None = None) -> bool:
    use_utf8_output()
    tmp = Path(tempfile.mkdtemp(prefix="dss_check_"))
    from app import logger  # write this test's log lines to a temporary file, not logs/app.log
    saved_log = (logger.LOG_DIR, logger.LOG_PATH)
    logger.LOG_DIR, logger.LOG_PATH = tmp, tmp / "check.log"
    results: list[tuple[str, bool, str]] = []

    def check(name):
        def deco(fn):
            try:
                detail = fn() or ""
                results.append((name, True, detail))
            except Exception as exc:  # report every failure, keep going
                results.append((name, False, f"{exc}\n{traceback.format_exc(limit=2)}"))
            return fn
        return deco

    cfg = cfg or load_db_config()
    if cfg is None:
        print("ยังไม่ได้ตั้งค่าการเชื่อมต่อ MySQL: รัน python main.py --setup-db --check")
        return False
    check_cfg = cfg.with_database(f"{cfg.database}_check")
    restore_cfg = cfg.with_database(f"{cfg.database}_check_restore")
    Database.drop_database(check_cfg)  # left over from an interrupted run
    db = Database(check_cfg)
    eng = Engine(db)
    # Issue #19: eng.analyze() without a date uses the date the bank data was collected, not the machine's date,
    # so these checks give the same result after the packages expire (30-31 Dec 2026)

    @check("schema: ตารางครบและมี PK/FK")
    def _():
        names = set(db.existing_tables())
        missing = set(ALL_TABLES) - names
        assert not missing, f"missing {missing}"
        no_pk = [t for t in ALL_TABLES if not any(c["pk"] for c in db.columns(t))]
        assert not no_pk, f"no PK: {no_pk}"
        fk = {t: len(db.foreign_keys(t)) for t in ALL_TABLES}
        assert sum(fk.values()) >= 14, fk
        assert db.query("SELECT @@foreign_key_checks")[0][0] == 1
        engines = {r[0] for r in db.query("SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() "
                                          "AND TABLE_TYPE = 'BASE TABLE'")}
        assert engines == {"InnoDB"}, engines  # InnoDB enforces foreign keys
        checks = db.query("SELECT COUNT(*) FROM information_schema.CHECK_CONSTRAINTS WHERE CONSTRAINT_SCHEMA = DATABASE()")[0][0]
        version = db.query("SELECT VERSION()")[0][0]
        return f"{len(ALL_TABLES)} tables, {sum(fk.values())} foreign keys, {checks} CHECK constraints (MySQL {version})"

    @check("import Excel")
    def _():
        out = db.import_excel(excel)
        assert db.fk_violations() == []
        counts = {t: v["rows"] for t, v in out["summary"].items()}
        assert counts["refinance_packages"] > 0
        # bank data rules (CLAUDE.md): every package and promotion has a source; a reference rate code carries its
        # own effective date; a tier note cites the reference rate code that exists (GSB 3 Dec 2026: the MRR date was
        # wrong, and renaming the code must not leave old codes in the notes)
        assert not db.query("SELECT package_code FROM refinance_packages WHERE source_url IS NULL OR source_url = ''")
        assert not db.query("SELECT promotion_code FROM package_promotions WHERE source_url IS NULL OR source_url = ''")
        bad_code = db.query("SELECT reference_rate_code FROM reference_rates "
                            "WHERE reference_rate_code <> CONCAT(bank_code, '_', rate_type, '_', effective_date)")
        assert not bad_code, [r[0] for r in bad_code]
        codes = {r[0] for r in db.query("SELECT reference_rate_code FROM reference_rates")}
        cited = {c for (n,) in db.query("SELECT notes FROM package_interest_tiers WHERE notes LIKE '%(%\\_M%R\\_%)%'")
                 for c in re.findall(r"\(([A-Z]+_M[LRO]R_\d{4}-\d{2}-\d{2})\)", n or "")}
        assert cited and cited <= codes, sorted(cited - codes)
        # GSB campaign: the appraisal support is for loans >= 1 million only, so every GSB package with it starts at 1M
        # and the < 1M copies have none (team decision 3 Dec 2026)
        gsb_fap = db.query("SELECT p.package_code, p.minimum_loan_amount_baht FROM package_promotions r "
                           "JOIN refinance_packages p ON p.package_code = r.package_code "
                           "WHERE r.promotion_type = 'FREE_APPRAISAL' AND p.package_code LIKE 'GSB\\_REFI\\_%'")
        assert len(gsb_fap) == 8 and all(float(m or 0) >= 1_000_000 for _, m in gsb_fap), gsb_fap
        small = {r[0] for r in db.query("SELECT package_code FROM refinance_packages WHERE package_code LIKE 'GSB\\_REFI\\_1_' "
                                        "AND maximum_loan_amount_baht = 999999")}
        assert small == {"GSB_REFI_11", "GSB_REFI_12", "GSB_REFI_13", "GSB_REFI_14"}, small
        # every data row of each sheet sits inside its Excel table (the history table stopped one row short)
        import zipfile
        with zipfile.ZipFile(excel) as z:
            short = []
            for part in (n for n in z.namelist() if n.startswith("xl/tables/table")):
                t = z.read(part).decode("utf-8")
                name = re.search(r'name="tbl_(\w+)"', t).group(1)
                last = int(re.search(r'ref="A1:[A-Z]+(\d+)"', t).group(1))
                if name in counts and counts[name] + 1 > last:
                    short.append(f"{name}: table to row {last}, data to row {counts[name] + 1}")
            assert not short, short
        return f"{counts}; warnings={len(out['warnings'])}"

    @check("import ซ้ำได้ผลเท่าเดิม (idempotent)")
    def _():
        before = db.row_counts()
        db.import_excel(excel)
        assert db.row_counts() == before

    @check("import ไฟล์ที่ข้อมูลผิดถูกปฏิเสธ และฐานข้อมูลไม่เปลี่ยน")
    def _():
        from openpyxl import load_workbook
        bad = tmp / "bad.xlsx"
        shutil.copy(excel, bad)
        wb = load_workbook(bad)
        ws = wb["reference_rates"]
        col = [c.value for c in ws[1]].index("rate_value_percent") + 1
        ws.cell(2, col).value = "abc"
        wb.save(bad)
        before = db.row_counts()
        try:
            db.import_excel(bad)
        except ImportError_ as exc:
            assert db.row_counts() == before
            return str(exc).splitlines()[0]
        raise AssertionError("bad file was accepted")

    @check("import ที่ผิดกลางทาง (FK) ถูก rollback ทั้งหมด")
    def _():
        from openpyxl import load_workbook
        bad = tmp / "bad_fk.xlsx"
        shutil.copy(excel, bad)
        wb = load_workbook(bad)
        ws = wb["package_interest_tiers"]
        col = [c.value for c in ws[1]].index("package_code") + 1
        ws.cell(2, col).value = "NO_SUCH_PACKAGE"   # first tier now points to a package that does not exist
        ws2 = wb["banks"]
        name_col = [c.value for c in ws2[1]].index("bank_name") + 1
        ws2.cell(2, name_col).value = "ชื่อที่ไม่ควรถูกบันทึก"           # a change written before the FK error
        wb.save(bad)
        before = db.row_counts()
        name = db.query("SELECT bank_name FROM banks ORDER BY bank_code LIMIT 1")[0][0]
        try:
            db.import_excel(bad)
        except ImportError_:
            assert db.row_counts() == before
            assert db.query("SELECT bank_name FROM banks ORDER BY bank_code LIMIT 1")[0][0] == name
            return "rolled back, earlier upserts undone"
        raise AssertionError("import with a broken foreign key was accepted")

    @check("การเชื่อมต่อ MySQL หลุดแล้วต่อใหม่ได้เอง และตั้งค่า session ถูกต้อง")
    def _():
        import pymysql
        cid = db.query("SELECT CONNECTION_ID()")[0][0]
        killer = pymysql.connect(host=db.cfg.host, port=int(db.cfg.port), user=db.cfg.user, password=db.cfg.password)
        with killer.cursor() as cur:
            cur.execute(f"KILL {int(cid)}")
        killer.close()
        db.conn.last_used -= 3600            # as if the window had been left open for an hour
        coll, tz, mode = db.query("SELECT @@collation_connection, @@time_zone, @@sql_mode")[0]
        assert db.query("SELECT CONNECTION_ID()")[0][0] != cid
        assert coll == "utf8mb4_0900_ai_ci" and tz == "+07:00" and "STRICT_TRANS_TABLES" in mode, (coll, tz, mode)
        return f"reconnected; {coll}, time_zone {tz}"

    @check("FK ป้องกันข้อมูลที่อ้างอิงไม่มีอยู่")
    def _():
        try:
            db.conn.execute("INSERT INTO package_interest_tiers (rate_tier_code, package_code, loan_type, start_month, "
                            "rate_type, effective_rate_percent) VALUES ('X_T1', 'NO_SUCH_PACKAGE', 'HOME_LOAN', 1, 'FIXED', 3)")
        except IntegrityError:
            db.conn.rollback()
            return "IntegrityError as expected"
        raise AssertionError("orphan tier was inserted")

    @check("CHECK constraint และชนิดข้อมูลปฏิเสธค่าผิด (อายุ -100 และ 'abc')")
    def _():
        from app.database import DbError
        for bad in (-100, "abc"):
            try:
                db.conn.execute("INSERT INTO borrowers (borrower_name, age, monthly_income, property_appraised_value) "
                                "VALUES ('check', ?, 30000, 3000000)", (bad,))
            except DbError:
                db.conn.rollback()
                continue
            db.conn.rollback()
            raise AssertionError(f"age {bad!r} was accepted")
        try:
            db.update_row("borrowers", 1, {"age": "abc"})
        except ValueError:
            return "rejected by MySQL (CHECK / strict mode) and by the CRUD form"
        raise AssertionError("CRUD accepted age 'abc'")

    @check("ตรวจค่าที่กรอกก่อนบันทึก: แปลงเป็น int/float และแจ้ง error ภาษาไทย (DB3)")
    def _():
        from app.validation import InputError, check_borrower_form, check_cost_form
        from main import Controller
        ctl = Controller.__new__(Controller)
        ctl.db, ctl.engine = db, eng
        before = db.row_counts()
        form = dict(name="C-CHECK", age="abc", income="-1", other="", maxpay="", property="4000000", holding="36",
                    bank="BBL", hbal="2,500,000", hrate="4.5", hmonths="228.5", has_multi=False, has_retention=True,
                    rhome="", rmulti="", rterm="", rfee="0", rcash="0")
        try:
            ctl.save_borrower(form)
            raise AssertionError("wrong form was saved")
        except InputError as exc:
            text = str(exc)
        assert db.row_counts() == before, "a wrong form changed the database"
        for expected in ("อายุ (ปี): ต้องเป็นจำนวนเต็ม", "รายได้ต่อเดือน (บาท): ต้องมากกว่า 0",
                         "ต้องเป็นจำนวนเต็ม (ไม่มีทศนิยม)", "ต้องกรอกอัตรา Retention"):
            assert expected in text, (expected, text)
        good = check_borrower_form(dict(form, age="38", income="90,000", hmonths="228", rhome="3.5"), {"BBL"})
        assert type(good["age"]) is int and type(good["hmonths"]) is int and good["income"] == 90000.0
        cost = check_cost_form({"compare": "36", "term": "240", "mort": "1", "stamp": "0.05", "appraisal": "",
                                "mrta": "", "holding": "60"}, use_holding=True)
        assert cost["horizon"] == 60 and type(cost["term"]) is int and "dsr" not in cost   # DSR not used (4 Dec 2026)
        assert cost["asof"] is None   # empty "data as of" = the data collection date (Issue #19)
        dated = check_cost_form({"compare": "36", "term": "240", "mort": "1", "stamp": "0.05", "asof": "2026-12-31"}, False)
        assert dated["asof"] == "2026-12-31", dated
        try:
            check_cost_form({"compare": "36", "term": "240", "mort": "1", "stamp": "0.05", "asof": "31/12/2569"}, False)
            raise AssertionError("date 31/12/2569 accepted")
        except InputError as exc:
            assert "วันที่ใช้ข้อมูล" in str(exc) and "YYYY-MM-DD" in str(exc), str(exc)
        for table, values, expected in [("borrowers", {"age": "150"}, "ต้องอยู่ระหว่าง 18 ถึง 100"),
                                        ("borrowers", {"expected_holding_months": "12.5"}, "ต้องเป็นจำนวนเต็ม"),
                                        ("banks", {"active_status": "2"}, "ต้องเป็น 0 หรือ 1"),
                                        ("refinance_packages", {"expiry_date": "31/12/2026"}, "YYYY-MM-DD")]:
            key = db.query(f"SELECT {PRIMARY_KEYS[table]} FROM {table} LIMIT 1")
            try:
                db.update_row(table, key[0][0] if key else 1, values)
                raise AssertionError(f"CRUD accepted {values} in {table}")
            except InputError as exc:
                assert expected in str(exc), (expected, str(exc))
        return "main form and CRUD reject wrong values with Thai messages; nothing saved"

    @check("ข้อความ error จากฐานข้อมูลเป็นภาษาไทย (DB5)")
    def _():
        from app.database import DbError
        cases = [("borrowers", "INSERT INTO borrowers (age, monthly_income, property_appraised_value) VALUES (40, 1, 1)",
                  "ห้ามว่าง"),
                 ("banks", "INSERT INTO banks (bank_code, bank_name) VALUES ('BBL', 'x')", "มีอยู่แล้ว"),
                 ("existing_loans", "INSERT INTO existing_loans (borrower_id, loan_type, current_bank_code, "
                  "outstanding_balance, current_interest_rate, remaining_months) VALUES (999999, 'HOME_LOAN', 'BBL', 1, 1, 1)",
                  "ไม่มีในตารางผู้กู้")]
        for table, sql, expected in cases:
            try:
                db.conn.execute(sql)
                raise AssertionError(f"no error for {sql[:40]}")
            except DbError as exc:
                text = db.explain_error(exc, table)
                assert expected in text.split("\n")[0], text
        return "NOT NULL, duplicate key and foreign key explained in Thai"

    @check("ผู้กู้ที่แก้บนหน้าจอ: อัปเดตผู้กู้เดิม / คำนวณโดยไม่บันทึก (DB4), dropdown และรูปแบบตัวเลข (DB8, DB10)")
    def _():
        from app.validation import check_borrower_form, number_text
        from main import Controller
        ctl = Controller.__new__(Controller)
        ctl.db, ctl.engine = db, eng
        form = dict(name="C-DB4", age="40", income="120000", other="0", maxpay="", property="5000000", holding="36",
                    bank="BBL", hbal="2500000", hrate="4.5", hmonths="240", has_multi=True, has_retention=True,
                    mbal="400000", mrate="6", mmonths="240", rhome="3.9", rmulti="", rterm="", rfee="0", rcash="0")
        bid = ctl.save_borrower(form)
        loaded = ctl.load_borrower(bid)
        assert loaded["fields"]["hbal"] == "2,500,000", loaded["fields"]["hbal"]
        reread = dict(loaded["fields"], has_multi=loaded["has_multi"], has_retention=loaded["has_retention"])
        assert check_borrower_form(reread) == check_borrower_form(form), "load -> form changed the values"
        home_id = db.query("SELECT loan_id FROM existing_loans WHERE borrower_id = ? AND loan_type = 'HOME_LOAN'",
                           (bid,))[0][0]
        n_borrowers = db.row_counts()["borrowers"]
        ctl.update_borrower(bid, dict(form, hbal="2,400,000.55", has_multi=False, has_retention=False))
        loans = db.query("SELECT loan_id, outstanding_balance FROM existing_loans WHERE borrower_id = ?", (bid,))
        assert [(r[0], r[1]) for r in loans] == [(home_id, 2400000.55)], [tuple(r) for r in loans]
        assert db.query("SELECT COUNT(*) FROM retention_offers WHERE borrower_id = ?", (bid,))[0][0] == 0
        assert db.row_counts()["borrowers"] == n_borrowers, "update created a new borrower"
        before = db.row_counts()
        run_id, rows = ctl.analyze_unsaved(dict(form, hbal="2600000"), CostInputs())
        assert run_id is None and any(r.scenario == "CURRENT" for r in rows)
        assert db.row_counts() == before, "calculate-only analysis left rows behind"
        choices = db.column_choices("existing_loans")
        assert choices["loan_type"] == ["HOME_LOAN", "MULTIPURPOSE_LOAN"] and "BBL" in choices["current_bank_code"]
        assert db.column_choices("refinance_packages")["mrta_required"] == ["0", "1"]
        assert number_text(2500000.0) == "2,500,000" and number_text(23924.223257546073) == "23,924.22"
        for value in (23924.223257546073, 0.1 + 0.2, 6.15, 1e-05, -1234.5):
            assert float(number_text(value, exact=True).replace(",", "")) == value, value
        return f"borrower {bid} updated in place (loan_id kept); calculate-only left no rows; CHECK/FK lists read"

    @check("ตารางที่ไม่ใช่ lookup มีอย่างน้อย 30 แถว")
    def _():
        counts = db.row_counts()
        low = {t: n for t, n in counts.items() if t in MASTER_TABLES and t not in LOOKUP_TABLES and n < 30}
        assert not low, low
        runtime = {t: counts[t] for t in ("borrowers", "existing_loans", "retention_offers")}
        return (f"master OK; runtime tables (borrowers / existing_loans ต้องเติมข้อมูลผู้กู้จริงก่อน demo, "
                f"retention_offers ทีมถือเป็น log): {runtime}")

    @check("CRUD: update ช่องว่างเป็น NULL ไม่ใช่ข้อความ 'None'")
    def _():
        key = db.query("SELECT package_code FROM refinance_packages LIMIT 1")[0][0]
        db.update_row("refinance_packages", key, {"notes": "", "eir_percent": "4.5"})
        row = db.query("SELECT notes, eir_percent FROM refinance_packages WHERE package_code = ?", (key,))[0]
        assert row[0] is None and isinstance(row[1], float) and row[1] == 4.5, tuple(row)
        n = db.query("SELECT COUNT(*) FROM refinance_packages WHERE notes = 'None'")[0][0]
        assert n == 0

    @check("CRUD: ลบแพ็กเกจแล้ว tier/โปรโมชั่น/rule ถูกลบตาม (ON DELETE CASCADE)")
    def _():
        key = db.query("SELECT package_code FROM package_promotions LIMIT 1")[0][0]
        removed = db.delete_row("refinance_packages", key)
        assert removed.get("package_interest_tiers", 0) > 0, removed
        assert db.fk_violations() == []
        db.import_excel(excel)  # put it back
        return str(removed)

    def borrower(home, multi=0.0, prop=4_000_000, holding=36, age=38, income=90_000):
        c = db.conn
        bid = c.execute("INSERT INTO borrowers (borrower_name, age, monthly_income, maximum_affordable_payment, "
                        "property_appraised_value, expected_holding_months) VALUES ('check', ?, ?, 25000, ?, ?)",
                        (age, income, prop, holding)).lastrowid
        c.execute("INSERT INTO existing_loans (borrower_id, loan_type, current_bank_code, outstanding_balance, "
                  "current_interest_rate, remaining_months) VALUES (?, 'HOME_LOAN', 'BBL', ?, 4.5, 228)", (bid, home))
        if multi:
            c.execute("INSERT INTO existing_loans (borrower_id, loan_type, current_bank_code, outstanding_balance, "
                      "current_interest_rate, remaining_months) VALUES (?, 'MULTIPURPOSE_LOAN', 'BBL', ?, 6.0, 228)",
                      (bid, multi))
        c.commit()
        return bid

    @check("engine: เงื่อนไขที่คำนวณด้วย SQL ตรงกับการคำนวณอ้างอิงใน Python")
    def _():
        cases = 0
        for amount in (300_000, 900_000, 1_500_000, 2_500_000, 4_000_000, 12_000_000):
            for prop in (1_000_000, 3_000_000, 6_000_000, 20_000_000):
                for age, term, income in ((25, 240, 20_000), (45, 300, 60_000), (55, 360, 150_000), (30, 420, 35_000),
                                          (62, 60, 80_000), (19, 240, 40_000)):   # outside KBank's 20-60
                    b = {"property_appraised_value": prop, "age": age, "monthly_income": income}
                    for cat in ("REFINANCE", "HOME_FOR_CASH"):
                        for row in eng.candidate_packages(cat, amount, amount, b, term, "2026-01-01"):
                            sql_ok = row["reasons"] == ""
                            ref_ok = not reference_reasons(db, row, amount, amount, prop, age, term, income)
                            assert sql_ok == ref_ok, (row["package_code"], amount, prop, age, term, income, row["reasons"])
                            cases += 1
        return f"{cases:,} package-borrower combinations agree"

    @check("engine: หนี้อเนกประสงค์ยึด rule ALLOWED_LOAN_TYPE และรวมเป็นวงเงินเดียวได้ (Issue #5 แนวทาง A)")
    def _():
        takes = {r[0] for r in db.query("""SELECT r.package_code FROM package_eligibility_rules r
            JOIN refinance_packages p USING (package_code) JOIN package_groups g USING (group_code)
            WHERE g.loan_category = 'REFINANCE' AND r.rule_type = 'ALLOWED_LOAN_TYPE' AND r.active_status = 1
              AND r.rule_value LIKE '%MULTIPURPOSE_LOAN%'""")}
        limits = {r[0]: (r[1] or 0, r[2] or 0) for r in db.query(
            "SELECT package_code, minimum_loan_amount_baht, maximum_loan_amount_baht FROM refinance_packages")}
        _, rs = eng.analyze(borrower(2_500_000, 400_000, prop=5_900_000), CostInputs())
        combined = [r for r in rs if r.eligible and r.scenario == "REFINANCE" and " + " not in r.code]
        assert combined, "no refinance package carried the multipurpose loan in one amount"
        for r in combined:
            assert r.code in takes, f"{r.code} combined without a MULTIPURPOSE_LOAN rule"
            low, high = limits[r.code]
            assert low <= 2_900_000 and (not high or 2_900_000 <= high), (r.code, low, high)
            assert "รวมหนี้อเนกประสงค์" in r.name and r.upfront_detail["costs"]["mortgage_fee"] == 29_000
        assert any(r.bank == "KBANK" for r in combined), "KBank should come back through the combined amount"
        rejected = {code: why for _, code, why in eng.last_rejected}
        below_min = [c for c in takes if limits[c][0] > 2_900_000 and c in rejected]
        assert all("ต่ำกว่าขั้นต่ำ" in rejected[c] for c in below_min), below_min
        _, rs_home = eng.analyze(borrower(2_500_000), CostInputs())     # no multipurpose loan: nothing combined
        assert not any("รวมหนี้อเนกประสงค์" in r.name for r in rs_home)
        # the flag must say the same as the rule (refinance and Home for Cash packages alike),
        # so the Excel never shows two different answers
        mismatch = [r[0] for r in db.query("""SELECT p.package_code FROM refinance_packages p
            WHERE COALESCE(p.accepts_multipurpose_loan, 0) <> EXISTS (
                  SELECT 1 FROM package_eligibility_rules r WHERE r.package_code = p.package_code
                    AND r.rule_type = 'ALLOWED_LOAN_TYPE' AND r.active_status = 1
                    AND r.rule_value LIKE '%MULTIPURPOSE_LOAN%')""")]
        assert not mismatch, (f"{len(mismatch)} packages: accepts_multipurpose_loan differs from the "
                              f"ALLOWED_LOAN_TYPE rule: {', '.join(mismatch[:8])}")
        return (f"{len(combined)} combined options ({', '.join(sorted({r.bank for r in combined}))}); "
                f"{len(below_min)} below the minimum rejected; flag = rule in all {db.row_counts()['refinance_packages']} packages")

    @check("engine: ตัวเลือกไม่ทำ MRTA (P6) และแสดงเฉพาะลูกค้ารายย่อยของ ธอส. (P12)")
    def _():
        required = {r[0] for r in db.query("SELECT package_code FROM refinance_packages WHERE mrta_required = 1")}
        bid = borrower(2_500_000, 400_000, prop=5_900_000)
        _, normal = eng.analyze(bid, CostInputs())
        assert any(set(r.code.split(" + ")) & required for r in normal if r.eligible), "test needs MRTA packages"
        run_id, no_mrta = eng.analyze(bid, CostInputs(exclude_mrta_required=True))
        ok = [r for r in no_mrta if r.eligible and r.scenario == "REFINANCE"]
        assert ok and not any(set(r.code.split(" + ")) & required for r in ok), "an MRTA package was still offered"
        dropped = [code for _, code, why in eng.last_rejected if "เลือกไม่ทำ MRTA" in why]
        assert dropped and all(set(code.split(" + ")) & required for code in dropped)
        assert db.query("SELECT exclude_mrta_required FROM analysis_runs WHERE analysis_id = ?", (run_id,))[0][0] == 1
        groups = {r[0]: r[1] for r in db.query("SELECT package_code, rule_value FROM package_eligibility_rules "
                                               "WHERE rule_type = 'CUSTOMER_GROUP' AND active_status = 1")}
        assert {v for v in groups.values()} == {"RETAIL", "WELFARE", "PURPOSE_ACCOUNT"}, groups
        seen_retail = False
        for case in (borrower(2_500_000), borrower(1_500_000, prop=3_000_000, income=30_000)):
            _, rs = eng.analyze(case, CostInputs())
            for r in rs:
                if r.eligible and r.bank == "GHB":
                    assert groups.get(r.code) == "RETAIL", f"{r.code} ({groups.get(r.code)}) should not be offered"
                    seen_retail = True
            why = {code: w for _, code, w in eng.last_rejected}
            for code, group in groups.items():
                if group != "RETAIL":
                    assert "ลูกค้ารายย่อยทั่วไป" in why.get(code, ""), (code, why.get(code))
        assert seen_retail, "no GHB retail package passed in the test cases"
        # income ceiling of "บ้าน ธอส. เพื่อคุณ" (MAXIMUM_INCOME <= 35,000): 90,000 fails, 30,000 passes
        capped = {r[0] for r in db.query("SELECT package_code FROM package_eligibility_rules "
                                         "WHERE rule_type = 'MAXIMUM_INCOME' AND active_status = 1")}
        assert capped, "no MAXIMUM_INCOME rule"
        _, rich = eng.analyze(borrower(1_500_000, prop=3_000_000, income=90_000), CostInputs())
        assert not any(r.code in capped for r in rich if r.eligible), "income ceiling ignored"
        _, modest = eng.analyze(borrower(1_500_000, prop=3_000_000, income=30_000), CostInputs())
        assert any(r.code in capped for r in modest if r.eligible), "income ceiling rejects a modest income"
        return (f"no MRTA: {len(dropped)} options dropped, run saved with exclude_mrta_required = 1; "
                f"GHB: {sum(g != 'RETAIL' for g in groups.values())} non-retail packages hidden with a reason")

    @check("engine: ไม่ใช้ DSR ตัดหรือเตือนตัวเลือกใด (มติทีม 4 ธ.ค. 69)")
    def _():
        # income 40,000 with other debt 14,000: the DSR is about 70-77%. Until 3 Dec 2026 the 60% ceiling cut every
        # refinance option here; the team dropped the DSR on 4 Dec 2026, so nothing may be cut or warned for it
        from app.engine import DSR_COLUMN_NOT_USED
        heavy = borrower(2_500_000, income=40_000)
        db.conn.execute("UPDATE borrowers SET other_debt_payment = 14000 WHERE borrower_id = ?", (heavy,))
        db.conn.commit()
        run_id, rs = eng.analyze(heavy, CostInputs())
        refi = [r for r in rs if r.scenario == "REFINANCE" and r.eligible]
        assert len(refi) >= 30, f"only {len(refi)} refinance options passed for a borrower with a high DSR"
        assert not any("DSR" in why for _, _, why in eng.last_rejected), [w for _, _, w in eng.last_rejected if "DSR" in w][:2]
        assert not any("DSR" in w for r in rs for w in r.warnings + [r.reason]), "a DSR text is still shown"
        assert not hasattr(CostInputs(), "dsr_limit_percent") and not hasattr(rs[0], "dsr")
        saved = db.query("SELECT dsr_limit_percent FROM analysis_runs WHERE analysis_id = ?", (run_id,))[0][0]
        assert saved == DSR_COLUMN_NOT_USED == 100, saved
        return (f"income 40,000 + other debt 14,000 (DSR about 70-77%): {len(refi)} refinance options pass, no DSR "
                f"reason or warning; the old column stores {saved:g} (no ceiling) so saved .sql files still restore")

    @check("engine: แพ็กเกจผ่อนต่ำของ KBank ใช้ค่างวดคงที่ช่วงแรก แล้วคิดค่างวดใหม่ (P11)")
    def _():
        low = {r[0]: (r[1], r[2]) for r in db.query("SELECT package_code, low_payment_per_million_baht, "
                                                    "low_payment_months FROM refinance_packages "
                                                    "WHERE low_payment_months IS NOT NULL")}
        assert len(low) == 6, low
        _, rs = eng.analyze(borrower(3_000_000, prop=4_000_000), CostInputs())
        seen = 0
        for r in rs:
            if r.code not in low or not r.eligible:
                continue
            per_m, months = low[r.code]
            fixed = per_m * 3_000_000 / 1_000_000
            pays = [m["payment"] for m in r.schedule]
            assert all(abs(p - fixed) < 0.01 for p in pays[:months]), (r.code, pays[:3])
            assert abs(r.first_payment - fixed) < 0.01
            normal = eng.simulate(3_000_000, 240, 36, pkg=r.code, loan_type="HOME_LOAN")
            assert normal[0][0]["payment"] > fixed, "the low payment is not lower than the normal payment"
            assert r.interest > normal[1] and r.ending > normal[2], "paying less must leave more debt and interest"
            if months < 36:
                assert pays[months] > fixed, (r.code, "payment not worked out again after the low period")
            text = " ".join(r.warnings)
            assert "ผ่อนต่ำล้านละ" in text, r.warnings
            assert ("เดือนที่ 37" in text) == (months >= 36), (r.code, text)
            seen += 1
        assert seen >= 4, f"only {seen} low-payment options passed"
        try:
            db.conn.execute("UPDATE refinance_packages SET low_payment_months = NULL WHERE package_code = 'KBANK_REFI_17'")
            raise AssertionError("CHECK accepted a low payment without its months")
        except AssertionError:
            raise
        except Exception:
            db.conn.rollback() if hasattr(db.conn, "rollback") else None
        # the payment after the low period (outside the 36 months) above what the borrower can pay: warn only
        # (it compared the DSR with a ceiling until 4 Dec 2026; the team dropped the DSR)
        tight = borrower(3_000_000, prop=4_000_000, income=30_000)
        db.conn.execute("UPDATE borrowers SET maximum_affordable_payment = 15000 WHERE borrower_id = ?", (tight,))
        db.conn.commit()
        _, mid = eng.analyze(tight, CostInputs())
        r19 = next(r for r in mid if r.code == "KBANK_REFI_19")
        assert r19.eligible and r19.max_payment < 15_000 < r19.after_low_payment < 25_000, (r19.max_payment, r19.after_low_payment)
        assert any(w.startswith("ค่างวดหลังหมดช่วงผ่อนต่ำ (เดือนที่ 37)") for w in r19.warnings), r19.warnings
        r19_ok = next(r for r in rs if r.code == "KBANK_REFI_19")   # can pay 25,000: no warning
        assert not any(w.startswith("ค่างวดหลังหมดช่วงผ่อนต่ำ") for w in r19_ok.warnings), r19_ok.warnings
        return (f"{seen} low-payment options: fixed payment first, re-worked after; 36-month case warned; "
                f"payment in month 37 = {r19.after_low_payment:,.0f} warned when the borrower can pay 15,000; CHECK pairs the columns")

    @check("engine: อายุตอนยื่นกู้ของ KBank 20-60 ปี (MINIMUM_AGE / MAXIMUM_AGE)")
    def _():
        # KBank packages only: other banks have a minimum age of 20 too (GSB, 3 Dec 2026) without the 60 cap
        kb = {r[0] for r in db.query("SELECT package_code FROM package_eligibility_rules WHERE package_code LIKE 'KBANK%' "
                                     "AND rule_type = 'MAXIMUM_AGE' AND rule_value = '60' AND active_status = 1")}
        lo = {r[0] for r in db.query("SELECT package_code FROM package_eligibility_rules WHERE package_code LIKE 'KBANK%' "
                                     "AND rule_type = 'MINIMUM_AGE' AND rule_value = '20' AND active_status = 1")}
        active = {r[0] for r in db.query("SELECT package_code FROM refinance_packages "
                                         "WHERE package_code LIKE 'KBANK%' AND active_status = 1")}
        assert kb == lo == active, (len(kb), len(lo), len(active))
        assert not db.query("SELECT 1 FROM package_eligibility_rules WHERE rule_type = 'OTHER' "
                            "AND description LIKE '%อายุผู้กู้ขณะสมัคร%'"), "age rule still OTHER"
        _, older = eng.analyze(borrower(2_000_000, age=61, prop=4_000_000), CostInputs(new_term_months=96))
        assert not any(r.bank == "KBANK" for r in older if r.eligible), "KBank offered at age 61"
        why = [w for _, code, w in eng.last_rejected if code.startswith("KBANK")]
        assert why and all("ไม่เกิน 60 ปี" in w for w in why), why[:2]
        others = sum(1 for r in older if r.eligible and r.scenario == "REFINANCE")
        _, sixty = eng.analyze(borrower(2_000_000, age=60, prop=4_000_000), CostInputs(new_term_months=96))
        assert any(r.bank == "KBANK" for r in sixty if r.eligible), "KBank rejected at age 60"
        _, young = eng.analyze(borrower(2_000_000, age=19, prop=4_000_000), CostInputs())
        assert not any(r.bank == "KBANK" for r in young if r.eligible), "KBank offered at age 19"
        return f"{len(kb)} KBank packages: age 61 and 19 rejected with a reason, age 60 passes; other banks at 61: {others} options"

    @check("engine: LTV ใช้ยอดหนี้รวมบ้าน + อเนกประสงค์")
    def _():
        _, rs = eng.analyze(borrower(3_900_000, 700_000), CostInputs())
        refi = [r for r in rs if r.eligible and r.scenario == "REFINANCE"]
        assert not refi, f"{len(refi)} options passed with total LTV 115%"

    @check("engine: ค่าเบี้ย MRTA ที่ผู้ใช้กรอกรวมในต้นทุนที่จัดอันดับ และเตือนเมื่อไม่ได้กรอก")
    def _():
        bid = borrower(2_500_000)
        _, no_premium = eng.analyze(bid, CostInputs())
        mrta_codes = {r[0] for r in db.query("SELECT package_code FROM refinance_packages WHERE mrta_required = 1")}
        flagged = [r for r in no_premium if r.code in mrta_codes]
        assert flagged and all(any("MRTA" in w for w in r.warnings) for r in flagged)
        _, with_premium = eng.analyze(bid, CostInputs(mrta_premium_baht=25_000))
        a = {r.code: r.upfront for r in no_premium}
        b = {r.code: r.upfront for r in with_premium}
        diffs = {round(b[k] - a[k]) for k in a if k in b and k in mrta_codes}
        non = {round(b[k] - a[k]) for k in a if k in b and k not in mrta_codes and k != "CURRENT"}
        assert diffs == {25000} and non == {0}, (diffs, non)
        # team decision 4 Dec 2026: the premium the user enters counts in the cost that ranks the options, once per
        # combination even when both packages require MRTA
        needs = lambda code: any(c in mrta_codes for c in code.split(" + "))
        ca, cb = {r.code: r.cost for r in no_premium}, {r.code: r.cost for r in with_premium}
        moved = {round(cb[k] - ca[k]) for k in ca if k in cb and needs(k)}
        assert moved == {25000} and {round(cb[k] - ca[k]) for k in ca if k in cb and not needs(k)} == {0}, moved
        ranked = sorted((r for r in with_premium if r.eligible), key=lambda r: r.rank)
        assert all(x.cost <= y.cost for x, y in zip(ranked, ranked[1:])), "rank does not follow the cost with premium"
        top_a = min((r for r in no_premium if r.eligible and r.scenario == "REFINANCE"), key=lambda r: r.rank)
        top_b = min((r for r in with_premium if r.eligible and r.scenario == "REFINANCE"), key=lambda r: r.rank)
        assert needs(top_a.code) and not needs(top_b.code), (top_a.code, top_b.code)
        # the break-even note replaces only the "no premium" warning: a clawback warning that names MRTA_SUBSIDY stays
        from app.engine import MRTA_BREAK_EVEN_PREFIX, MRTA_PREMIUM_MISSING
        r = next(x for x in no_premium if x.eligible and x.mrta_required)
        clawback = "ไม่นับ MRTA_SUBSIDY เพราะถือสัญญาน้อยกว่า clawback (ทดสอบ)"
        r.warnings += [clawback, MRTA_PREMIUM_MISSING]
        Engine._mrta_break_even(no_premium, CostInputs())
        assert clawback in r.warnings and MRTA_PREMIUM_MISSING not in r.warnings, r.warnings
        assert sum(w.startswith(MRTA_BREAK_EVEN_PREFIX) for w in r.warnings) == 1, r.warnings

    @check("engine: โปรโมชั่นหักได้ไม่เกินค่าใช้จ่ายที่ยกเว้น และ clawback")
    def _():
        eng.load_caches("2026-01-01")
        pkg = dict(db.query("""SELECT p.* FROM refinance_packages p JOIN package_promotions pr USING (package_code)
                                WHERE pr.promotion_type = 'FREE_MORTGAGE_REGISTRATION' AND pr.clawback_months = 36
                                LIMIT 1""")[0])
        short = eng.upfront_cost([pkg], [3_000_000], {"expected_holding_months": 24, "property_appraised_value": 4e6}, CostInputs())
        long_ = eng.upfront_cost([pkg], [3_000_000], {"expected_holding_months": 48, "property_appraised_value": 4e6}, CostInputs())
        assert short[0] > long_[0] >= 0, (short, long_)
        fap = dict(db.query("""SELECT p.* FROM refinance_packages p JOIN package_promotions pr USING (package_code)
                               WHERE pr.promotion_type = 'FREE_APPRAISAL' AND pr.calculation_method = 'FIXED_AMOUNT'
                                 AND p.mrta_required = 0 LIMIT 1""")[0])
        no_fee = eng.upfront_cost([fap], [3_000_000], {"expected_holding_months": 60, "property_appraised_value": 4e6},
                                  CostInputs(appraisal_fee_baht=0))[0]
        base = min(3_000_000 * 0.01, 200_000) + min(3_000_000 * 0.0005, 10_000)
        free_mortgage = any(p["promotion_type"] == "FREE_MORTGAGE_REGISTRATION" for p in eng.promo_cache[fap["package_code"]])
        assert free_mortgage or abs(no_fee - base) < 1, (no_fee, base)
        # FULL_COST (D3): "free appraisal" with no amount waives the whole fee the user entered, up to the cap
        full = db.query("""SELECT pr.package_code, pr.maximum_benefit_baht, pr.clawback_months FROM package_promotions pr
                           WHERE pr.calculation_method = 'FULL_COST' AND pr.promotion_type = 'FREE_APPRAISAL'
                           ORDER BY pr.maximum_benefit_baht IS NULL DESC, pr.package_code""")
        assert full, "no FULL_COST promotion in the data"
        for code, cap, claw in full[:1] + [r for r in full if r[1]][:1]:
            p = dict(db.query("SELECT * FROM refinance_packages WHERE package_code = ?", (code,))[0])
            b = {"expected_holding_months": 120, "property_appraised_value": 4e6}
            _, _, d = eng.upfront_cost([p], [3_000_000], b, CostInputs(appraisal_fee_baht=8_000), with_detail=True)
            assert d["offsets"]["appraisal"] == min(8_000, cap or 8_000), (code, d["offsets"])
        from main import Controller   # Issue #8: default appraisal fee = the banks' own free-appraisal amounts
        ctl = Controller.__new__(Controller)
        ctl.db = db
        fee = ctl.default_appraisal_fee()
        amounts = [r[0] for r in db.query("SELECT promotion_value FROM package_promotions WHERE promotion_type = "
                                          "'FREE_APPRAISAL' AND calculation_method = 'FIXED_AMOUNT' AND active_status = 1")]
        assert amounts and min(amounts) <= fee <= max(amounts), (fee, amounts)
        return (f"clawback 24m={short[0]:,.0f} vs 48m={long_[0]:,.0f}; FULL_COST appraisal waived in {len(full)} "
                f"promotions; default appraisal fee {fee:,.0f}")

    @check("engine: ระยะกู้เกินที่แพ็กเกจให้ถูกตัดออก และผลถูกบันทึก")
    def _():
        bid = borrower(2_500_000, age=30)
        run_id, rs = eng.analyze(bid, CostInputs(new_term_months=500))
        assert not [r for r in rs if r.eligible and r.scenario == "REFINANCE"]
        saved = db.query("SELECT COUNT(*) FROM analysis_results WHERE analysis_id = ?", (run_id,))[0][0]
        assert saved == len(rs)

    @check("กราฟ: แกน x และคำอธิบายเส้นใช้ชื่อแพ็กเกจจริงของธนาคาร ครบทุกตัวอักษรและไม่ซ้ำกัน")
    def _():
        from app.chart_labels import distinct_labels, option_label, wrap_text
        names = {r[0]: r[1] for r in db.query("SELECT package_code, package_name FROM refinance_packages")}
        checked = 0
        for home, multi, prop in ((2_500_000, 400_000, 5_900_000), (2_500_000, 0, 4_000_000), (1_500_000, 0, 3_000_000)):
            _, rs = eng.analyze(borrower(home, multi, prop=prop), CostInputs())
            ok = [r for r in rs if r.eligible]
            labels = distinct_labels([option_label(r) for r in ok], [r.code for r in ok])
            assert len(set(labels)) == len(labels), "two options share one chart label"
            for r, lab in zip(ok, labels):
                if r.scenario == "REFINANCE":
                    for code in r.code.split(" + "):
                        assert names[code] in lab.replace("\n+ ", " + "), (code, lab)
            per_bank = {}
            for r in ok:                         # the default view: best option per bank
                per_bank.setdefault(r.bank if r.scenario == "REFINANCE" else r.scenario, r)
            view = list(per_bank.values())
            assert len(set(distinct_labels([option_label(r) for r in view], [r.code for r in view]))) == len(view)
            checked += len(ok)
        measure = lambda t: 6.0 * len(t)
        for name in names.values():              # wrapping never drops or changes a character
            for width in (60, 110, 200):
                assert "".join(wrap_text(name, measure, width)).replace(" ", "") == name.replace(" ", ""), name
        dup = distinct_labels(["ชื่อเดียวกัน", "ชื่อเดียวกัน"], ["A_01", "A_02"])
        assert dup[0] != dup[1], dup
        return f"{checked} options in 3 cases, all labels distinct; {len(names)} names wrap without loss"

    @check("analytics: insight ทุกข้อรันด้วย SQL และมี action plan")
    def _():
        out = analytics.run_all(db)
        for ins in out:
            assert ins.rows and ins.stats and ins.findings and ins.actions, ins.key
        plan = analytics.prioritized_actions(out)
        multi = {(r[0], r[1]): r for r in next(i for i in out if i.key == "multipurpose").rows}
        assert multi[("KBANK", "COMBINED")][5] == 0, multi      # Issue #5: combined debt pays the home rate
        assert ("KBANK", "SEPARATE") not in multi and multi[("SCB", "SEPARATE")][2] == 2, multi   # TOP_UP-only left out
        # Dec 2026: a separate package cheaper than the home rate (GHB) must not read as "แพงกว่า -0.49" or a negative
        # baht impact, and "มีเพียง" only fits when few banks take the old multipurpose loan
        assert multi[("GHB", "SEPARATE")][5] < 0, multi
        mp = next(i for i in out if i.key == "multipurpose")
        assert not any(re.search(r"(แพงกว่า|มากกว่า)[^0-9-]*-\d", f) for f in mp.findings), mp.findings
        assert all(a["impact_baht"] is None or a["impact_baht"] > 0 for a in plan), [a["impact_baht"] for a in plan]
        assert "มีเพียง 8 จาก 10" not in " ".join(mp.findings), mp.findings
        # Insight 1 (Issue #22): the clawback average counts each package once, from the free-registration promotion
        shock = next(i for i in out if i.key == "rate_shock")
        locked = {r[0] for r in db.query("SELECT package_code FROM package_promotions WHERE active_status = 1 AND "
                                          "promotion_type = 'FREE_MORTGAGE_REGISTRATION' AND clawback_months > 36")}
        y45 = [r[1] for r in db.query("SELECT package_code, avg_rate_y4_5 FROM v_package_profile "
                                      "WHERE loan_type = 'HOME_LOAN'") if r[0] in locked]
        assert f"{len(y45)} แพ็กเกจที่ให้ฟรีค่าจดจำนอง" in shock.findings[-1], shock.findings[-1]
        assert f"อัตราเฉลี่ย {sum(y45) / len(y45):.2f}%" in shock.findings[-1], (sum(y45) / len(y45), shock.findings[-1])
        # action 2 uses the month-37 rate of the dearest and the cheapest bank, not the size of the jump
        by_bank = [r[3] for r in shock.rows]          # rounded average month-37 rate per bank
        a2 = next(a for a in shock.actions if a["priority"] == 2)
        assert abs(a2["impact_baht"] - (max(by_bank) - min(by_bank)) / 100 * analytics.LOAN_FOR_IMPACT) < 20, a2
        assert shock.findings[0].startswith("อัตราเดือนที่ 37 สูงกว่าค่าเฉลี่ย 3 ปีแรก"), shock.findings[0]
        # Issue #19: the view drops a package that expired before the data collection date, like the engine
        code = db.query("SELECT package_code, expiry_date FROM refinance_packages WHERE active_status = 1 "
                        "AND package_code IN (SELECT package_code FROM v_package_profile) LIMIT 1")[0]
        db.conn.execute("UPDATE refinance_packages SET expiry_date = DATE_SUB(?, INTERVAL 1 DAY) WHERE package_code = ?",
                        (db.data_as_of(), code[0]))
        gone = not db.query("SELECT 1 FROM v_package_profile WHERE package_code = ?", (code[0],))
        db.conn.execute("UPDATE refinance_packages SET expiry_date = ? WHERE package_code = ?", (code[1], code[0]))
        db.conn.commit()
        assert gone and db.query("SELECT 1 FROM v_package_profile WHERE package_code = ?", (code[0],)), code
        # an empty database gives a "no data" message, not IndexError
        empty_cfg = cfg.with_database(f"{cfg.database}_check_empty")
        Database.drop_database(empty_cfg)
        empty = Database(empty_cfg)
        try:
            blank = analytics.run_all(empty)
            assert all(i.findings and i.findings[0].startswith(analytics.NO_DATA) for i in blank), \
                [(i.key, i.findings[:1]) for i in blank]
            assert analytics.prioritized_actions(blank) == []
        finally:
            empty.close()
            Database.drop_database(empty_cfg)
        return (f"{len(out)} insights, {len(plan)} actions; Insight 5 routes {sorted(multi)}; "
                f"clawback {len(y45)} packages; empty database gives a no-data message")

    @check("historical: snapshot ด้วย SQL ตรงกับข้อมูลเดิม และรายงานจับการเปลี่ยนอัตราได้")
    def _():
        added = analytics.take_snapshot(db, "2099-01-01")
        assert added > 0
        mism = db.query("""
            SELECT a.package_code FROM historical_package_rates a
            JOIN historical_package_rates b ON b.package_code = a.package_code AND b.snapshot_date = '2099-01-01'
            WHERE a.snapshot_date = (SELECT MAX(l.snapshot_date) FROM historical_package_rates l   -- latest earlier snapshot:
                                     WHERE l.package_code = a.package_code AND l.snapshot_date < '2099-01-01')  -- rates do change
              AND a.year1_average_rate_percent IS NOT NULL
              AND (ABS(a.year1_average_rate_percent - b.year1_average_rate_percent) > 0.01
                   OR ABS(a.year3_average_rate_percent - b.year3_average_rate_percent) > 0.01)""")
        assert not mism, [r[0] for r in mism][:5]
        tier = db.query("SELECT rate_tier_code, effective_rate_percent FROM package_interest_tiers "
                        "WHERE start_month = 1 AND loan_type = 'HOME_LOAN' LIMIT 1")[0]
        db.conn.execute("UPDATE package_interest_tiers SET effective_rate_percent = effective_rate_percent + 0.5 "
                        "WHERE rate_tier_code = ?", (tier[0],))
        analytics.take_snapshot(db, "2099-02-01")
        report = analytics.rate_history_report(db)
        changed = [r for r in report.rows if r[4]]
        assert len(changed) == 1 and changed[0][4] > 0, changed
        db.import_excel(excel)
        db.conn.execute("DELETE FROM historical_package_rates WHERE snapshot_date LIKE '2099%'")
        db.conn.commit()
        nulls = db.query("SELECT COUNT(*) FROM historical_package_rates WHERE year1_average_rate_percent IS NULL")[0][0]
        return f"{added} rows snapshot; matches existing data; {nulls} existing snapshots have no yearly averages"

    @check("backup .sql แล้ว restore ได้ข้อมูลครบ")
    def _():
        dump = db.dump_sql(tmp / "dump.sql")
        Database.restore_sql(dump, restore_cfg)
        other = Database(restore_cfg)
        a, b = db.row_counts(), other.row_counts()
        same = db.query("SELECT SUM(effective_rate_percent), COUNT(DISTINCT package_code) FROM package_interest_tiers")[0]
        again = other.query("SELECT SUM(effective_rate_percent), COUNT(DISTINCT package_code) FROM package_interest_tiers")[0]
        thai = other.query("SELECT package_name FROM refinance_packages ORDER BY package_code LIMIT 1")[0][0]
        other.close()
        assert a == b, (a, b)
        assert tuple(same) == tuple(again), (same, again)
        assert thai == db.query("SELECT package_name FROM refinance_packages ORDER BY package_code LIMIT 1")[0][0]
        return f"{sum(b.values()):,} rows restored into {restore_cfg.database}"

    @check("กรณีทดสอบของทีม: เคส A-D และ Retention T1-T5 ได้คำตอบตามที่คาดไว้")
    def _():
        from main import Controller
        ctl = Controller.__new__(Controller)
        ctl.db, ctl.engine = db, eng

        def case(name, age, income, prop, ret=None):
            f = dict(name=name, age=str(age), income=str(income), other="0", maxpay="15000", property=str(prop),
                     holding="36", bank="BBL", hbal="2500000", hrate="3.85", hmonths="240", has_multi=True,
                     mbal="400000", mrate="6.0", mmonths="240", has_retention=ret is not None,
                     rhome="", rmulti="", rterm="", rfee="0", rcash="0")
            f.update(ret or {})
            return ctl.save_borrower(f)

        def top(rs, scenario=None):
            ok = sorted((r for r in rs if r.eligible and (scenario is None or r.scenario == scenario)), key=lambda r: r.rank)
            return ok[0] if ok else None

        inputs = CostInputs(comparison_months=36, new_term_months=240)
        _, a = eng.analyze(case("TEAM-A", 38, 90_000, 5_900_000), inputs)
        cur, best = top(a, "CURRENT"), top(a)
        assert (round(cur.first_payment), round(cur.interest), round(cur.ending)) == (17_818, 343_328, 2_601_867)
        # Home for Cash round 2 (data 3 Dec 2026): GHB สินเชื่อพร้อมใช้ (GHB_HFC_01, 2.20/3.25%) takes the 400,000
        # multipurpose loan next to GHB_REFI_02; before the bank data of 3 Dec the best was BAY_REFI_02 + BAY_HFC_01
        assert best.code == "GHB_REFI_02 + GHB_HFC_01", best.code
        assert (round(best.first_payment), round(best.interest), round(best.ending), round(best.upfront),
                round(best.cost)) == (14_415, 222_527, 2_559_073, 30_450, 252_977)
        costs = {r.code: round(r.cost) for r in a if r.eligible}
        # memo 3 Dec 2026: no break-even month for an option that costs more than the current contract
        assert all(r.be is None for r in a if r.eligible and r.cost >= cur.cost), [r.code for r in a if r.be and r.cost >= cur.cost]
        assert best.be is not None, best.be
        # memo 3 Dec 2026: conditions the program cannot test are listed on the option (property type, other rules)
        unchecked = eng.unchecked_rules()
        assert "LHBANK_HFC_01" in unchecked and "KBANK_REFI_01" in unchecked, sorted(unchecked)[:5]
        for r in a:
            if r.eligible and r.scenario == "REFINANCE":
                for code in r.code.split(" + "):
                    assert (unchecked.get(code) in r.warnings) == (code in unchecked), (r.code, code)
        assert costs["GSB_REFI_07 + GSB_HFC_01"] == 259_086 and costs["BAY_REFI_02 + BAY_HFC_01"] == 268_498, costs
        assert costs["KTB_REFI_05 + KTB_HFC_01"] == 254_734, costs
        # the income groups of the GSB campaign: at 30,000 a month the >= 50,000 packages are rejected for income
        _, low = eng.analyze(case("TEAM-A-30K", 38, 30_000, 5_900_000), inputs)
        why = {c: w for _, c, w in eng.last_rejected if c in ("GSB_REFI_07", "GSB_REFI_03 + GSB_HFC_01")}
        g3 = next(r for r in low if r.code == "GSB_REFI_03 + GSB_HFC_01")
        assert "50,000" in why.get("GSB_REFI_07", "") and g3.eligible, why
        # memo 3 Dec 2026: the payment of month 37 (rate MRR-0.75% after 3.63%) is checked against what the borrower
        # can pay (15,000): warned, not cut. It was checked against the DSR ceiling until 4 Dec 2026
        warned = 0
        for r in low:
            if r.eligible and r.scenario == "REFINANCE" and r.next_payment:
                over = r.next_payment > max(15_000, r.max_payment)   # warned only when it rises past both
                assert over == any(w.startswith("ค่างวดเดือนที่ 37") for w in r.warnings), (r.code, r.next_payment)
                warned += over
        assert warned and not any("DSR" in w for r in low for w in r.warnings), warned
        for name, income in (("TEAM-B", 90_000), ("TEAM-C", 30_000)):   # age 55 + 20 years is past every age limit
            _, rs = eng.analyze(case(name, 55, income, 5_900_000), inputs)
            assert top(rs, "REFINANCE") is None and top(rs).scenario == "CURRENT", name
        _, b10 = eng.analyze(case("TEAM-B10", 55, 90_000, 5_900_000), CostInputs(new_term_months=120))
        assert top(b10).code == "GHB_REFI_02 + GHB_HFC_01" and round(top(b10).cost) == 232_680, (top(b10).code, top(b10).cost)
        _, d = eng.analyze(case("TEAM-D", 45, 90_000, 2_300_000), inputs)
        assert top(d, "REFINANCE") is None and any("LTV รวม 126.1%" in w for _, _, w in eng.last_rejected)
        # Issue #19: the default date is the data collection date; a later "as of" date drops the expired packages
        collected = db.data_as_of()
        first, last = db.data_collected_range()      # memo 3 Dec 2026: the screens show the whole collection period
        assert first < last == collected and ctl.data_collected_text().count("ถึง") == 1, (first, last)
        assert collected == str(db.query("SELECT MAX(data_collected_date) FROM refinance_packages")[0][0])[:10]
        _, later = eng.analyze(case("TEAM-A-2027", 38, 90_000, 5_900_000),
                               CostInputs(comparison_months=36, new_term_months=240, as_of_date="2027-03-01"))
        assert top(later, "REFINANCE") is None and top(later).scenario == "CURRENT", [r.code for r in later][:5]
        # and with the machine's clock after the packages expire, the default still compares on the collection date
        import datetime as dt
        from app import engine as engine_module

        class AfterExpiry(dt.date):
            @classmethod
            def today(cls):
                return cls(2027, 3, 1)

        engine_module.date = AfterExpiry
        try:
            _, clock = eng.analyze(case("TEAM-A-CLOCK", 38, 90_000, 5_900_000), inputs)
        finally:
            engine_module.date = dt.date
        assert top(clock).code == "GHB_REFI_02 + GHB_HFC_01", top(clock).code
        expected = {"T1": ("2.5", "5.0", "0", "0", 234_016), "T2": ("3.25", "5.5", "0", "0", 293_917),
                    "T3": ("3.25", "5.5", "10000", "5000", 298_917), "T4": ("4.0", "6.0", "0", "0", 354_242),
                    "T5": ("3.25", "5.5", "5000", "10000", 288_917)}
        ranks = {}
        for t, (h, m, fee, cash, cost) in expected.items():
            _, rs = eng.analyze(case("TEAM-" + t, 38, 90_000, 5_900_000,
                                     dict(rhome=h, rmulti=m, rfee=fee, rcash=cash)), inputs)
            ret = top(rs, "RETENTION")
            assert round(ret.cost) == cost, (t, ret.cost, cost)
            assert not any("คิดอัตรา Retention คงที่" in w for w in ret.warnings), ret.warnings   # 36 months: no warning
            ranks[t] = ret.rank
        assert ranks["T1"] == 1, ranks
        _, long_run = eng.analyze(case("TEAM-T1-60", 38, 90_000, 5_900_000, dict(rhome="2.5", rmulti="5.0")),
                                  CostInputs(comparison_months=60, new_term_months=240))
        assert any("คิดอัตรา Retention คงที่ตลอด 60 เดือน" in w for w in top(long_run, "RETENTION").warnings)
        # memo 3 Dec 2026: loading a borrower without a multipurpose loan or retention clears those fields
        plain = ctl.load_borrower(next(r[0] for r in db.query("SELECT borrower_id FROM borrowers WHERE borrower_name = 'TEAM-D'")))
        with_ret = ctl.load_borrower(next(r[0] for r in db.query("SELECT borrower_id FROM borrowers WHERE borrower_name = 'TEAM-T3'")))
        assert with_ret["fields"]["rhome"] == "3.25" and with_ret["has_retention"], with_ret["fields"]
        assert plain["fields"]["rhome"] == "" and plain["fields"]["rfee"] == "0" and not plain["has_retention"], plain["fields"]
        return "A, B, C, D, B (10 years) and T1-T5 match; Retention ranks " + ", ".join(f"{t} #{n}" for t, n in ranks.items())

    @check("Import ผู้กู้จาก CSV (คำตอบ Google Form): ตรวจค่า, ข้ามผู้ไม่ยินยอมและรหัสซ้ำ, วิเคราะห์ตามระยะสัญญาและ MRTA ที่ผู้กู้ตอบ")
    def _():
        from main import Controller
        from app.borrower_import import COLUMNS, CsvFormatError
        ctl = Controller.__new__(Controller)
        ctl.db, ctl.engine = db, eng
        titles = [COLUMNS[k][0] for k in COLUMNS]
        form_script = (Path(__file__).resolve().parent.parent / "tools" / "Re-Fin_google_form.gs").read_text(encoding="utf-8")
        asked = set(re.findall(r"setTitle\('([^']*)'\)", form_script)) | set(re.findall(r"number_\(form, '([^']*)'", form_script))
        missing = [t for t in titles if t not in asked]
        assert not missing, f"Google Form questions differ from app/borrower_import.py: {missing}"
        rows = [   # Google Form answers, in COLUMNS order (consent .. rcash, term, mrta)
            ["ยินยอม", "CSV-01", "40", "85,000", "0", "5000000", "", "36", "ธนาคารกรุงเทพ (BBL)", "2400000", "4.25",
             "220", "มี", "300000", "6.5", "220", "มี", "3.5", "", "", "0", "2000", "", "ยินดีทำ"],
            ["ยินยอม", "CSV-02", "35", "60000", "5000", "3500000", "20000", "48", "ธนาคารไทยพาณิชย์ (SCB)", "2000000",
             "4.9", "300", "ไม่มี", "", "", "", "ยังไม่มี", "", "", "", "", "", "240", "ไม่ทำ"],
            ["ไม่ยินยอม (จบแบบสอบถาม)"] + [""] * 23,
            ["ยินยอม", "CSV-04", "15", "30000", "0", "2000000", "", "36", "ธนาคารกรุงไทย (KTB)", "1500000", "5",
             "240", "ไม่มี", "", "", "", "ยังไม่มี", "", "", "", "", "", "", "ยินดีทำ"],
            ["ยินยอม", " csv-01", "41", "90000", "0", "5000000", "", "36", "ธนาคารกรุงเทพ (BBL)", "2300000", "4.25",
             "210", "ไม่มี", "", "", "", "ยังไม่มี", "", "", "", "", "", "", "ยินดีทำ"],
            ["ยินยอม", "CSV-07", "50", "70000", "0", "3000000", "", "36", "ธนาคารกรุงไทย (KTB)", "1500000", "5",
             "120", "ไม่มี", "", "", "", "ยังไม่มี", "", "", "", "", "", "36.5", "ยังไม่แน่ใจ"],
        ]
        path = tmp / "form_responses.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:    # Google Sheets download: UTF-8, no BOM
            w = csv.writer(f)
            w.writerow(["ประทับเวลา"] + titles)
            for r in rows:
                w.writerow(["28/11/2026, 10:00:00"] + r)
        runs_before = db.query("SELECT COUNT(*) FROM analysis_runs")[0][0]
        out = ctl.import_borrowers_csv(path, analyze=True)
        assert [n for _, _, n in out["added"]] == ["CSV-01", "CSV-02"], out
        assert out["no_consent"] == [4] and [n for n, _ in out["duplicates"]] == [6], out
        assert [n for n, _ in out["errors"]] == [5, 7], out["errors"]
        assert "อายุ" in out["errors"][0][1] and "ระยะผ่อนสัญญาใหม่" in out["errors"][1][1], out["errors"]
        b1 = out["added"][0][1]
        loans = dict(db.query("SELECT loan_type, outstanding_balance FROM existing_loans WHERE borrower_id = ?", (b1,)))
        assert loans == {"HOME_LOAN": 2400000, "MULTIPURPOSE_LOAN": 300000}, loans
        ret = db.query("SELECT home_rate, cashback FROM retention_offers WHERE borrower_id = ?", (b1,))
        assert len(ret) == 1 and ret[0][0] == 3.5 and ret[0][1] == 2000, ret
        assert db.query("SELECT monthly_income FROM borrowers WHERE borrower_id = ?", (b1,))[0][0] == 85000
        assert db.query("SELECT COUNT(*) FROM analysis_runs")[0][0] == runs_before + 2, "both new borrowers analysed"
        # the run follows the borrower's answers: empty term = remaining home months, "ไม่ทำ" MRTA = no MRTA
        runs = {r[0]: (r[1], r[2], r[3]) for r in db.query(
            "SELECT borrower_id, comparison_months, new_term_months, exclude_mrta_required FROM analysis_runs "
            "WHERE borrower_id IN (?, ?)", (b1, out["added"][1][1]))}
        assert runs == {b1: (36, 220, 0), out["added"][1][1]: (48, 240, 1)}, runs
        again = ctl.import_borrowers_csv(path)                       # the same export again: nothing new
        assert not again["added"] and len(again["duplicates"]) == 3, again
        plain = tmp / "plain.csv"                                    # short keys, Excel-style BOM
        plain.write_text("name,age,income,property,holding,bank,hbal,hrate,hmonths\n"
                         "CSV-PLAIN,45,70000,3000000,60,ktb,1800000,5.1,200\n", encoding="utf-8-sig")
        assert ctl.borrower_csv_preview(plain) == (1, False)
        plain_out = ctl.import_borrowers_csv(plain)
        assert [n for _, _, n in plain_out["added"]] == ["CSV-PLAIN"] and not plain_out["warnings"], plain_out
        # real answers of 3 Dec 2026: mistyped values pass the checks, so they are saved and flagged for the team
        odd = tmp / "odd.csv"
        odd.write_text("name,age,income,property,holding,bank,hbal,hrate,hmonths,term\n"
                       "CSV-ODD,38,70000,30000,3,ktb,2000000,4,20,2\n", encoding="utf-8")
        odd_out = ctl.import_borrowers_csv(odd)
        odd_text = ctl.format_borrower_import(odd_out)
        assert [n for _, _, n in odd_out["added"]] == ["CSV-ODD"] and len(odd_out["warnings"]) == 3, odd_out
        assert all(k in odd_text for k in ("มากกว่าราคาประเมิน", "สูงกว่ารายได้", "สั้นกว่าครึ่งของระยะคงเหลือ")), odd_text
        # Issue #20: no consent column -> imported, with a clear warning (the Google Form file has the column)
        assert plain_out["consent_column"] is False and out["consent_column"] is True, (plain_out, out)
        assert "ไฟล์ไม่มีคอลัมน์ความยินยอม" in ctl.format_borrower_import(plain_out)
        assert "ไฟล์ไม่มีคอลัมน์ความยินยอม" not in ctl.format_borrower_import(out)
        assert "no consent column" in read_log(last_n=5)[-1], read_log(last_n=5)
        database_names = tmp / "database_names.csv"
        database_names.write_text(
            "borrower_name,age,monthly_income,other_debt_payment,maximum_affordable_payment,"
            "property_appraised_value,expected_holding_months,current_bank_code,home_balance,"
            "home_rate,home_remaining_months,home_monthly_payment,multi_balance,multi_rate,"
            "multi_remaining_months,multi_monthly_payment,retention_home_rate,"
            "retention_multi_rate,retention_term_months,retention_fee,retention_cashback,data_source\n"
            "CSV-DATABASE,45,70000,5000,30000,3000000,60,ktb,1800000,5.1,200,,,,,,,,,,,test\n",
            encoding="utf-8-sig")
        assert [n for _, _, n in ctl.import_borrowers_csv(database_names)["added"]] == ["CSV-DATABASE"]
        bad = tmp / "bad.csv"
        bad.write_text("ชื่อ,อายุ\nก,30\n", encoding="utf-8")
        try:
            ctl.import_borrowers_csv(bad)
            raise AssertionError("a CSV without the needed columns was accepted")
        except CsvFormatError as exc:
            assert "คอลัมน์ที่จำเป็น" in str(exc)
        text = ctl.format_borrower_import(out)
        assert "แถว 5 ไม่ได้บันทึก" in text and "ข้ามผู้ที่ไม่ยินยอม 1 ราย" in text, text
        return ("2 added and analysed with their own term and MRTA answer, 1 no consent, 1 wrong age, "
                "1 decimal term, 1 duplicate; re-import adds none; plain keys work")

    @check("text file log ถูกเขียนและอ่านกลับได้")
    def _():
        cats = {ln.split("|")[1].strip() for ln in read_log(last_n=500) if "|" in ln}
        assert {"IMPORT", "CRUD", "ANALYSIS", "BACKUP"} <= cats, cats
        # the file is rotated to app.log.1 when it grows past MAX_LOG_BYTES, and reading keeps the newest lines
        from app import logger
        old = logger.LOG_PATH.with_name(logger.LOG_PATH.name + ".1")
        saved_max = logger.MAX_LOG_BYTES
        logger.MAX_LOG_BYTES = logger.LOG_PATH.stat().st_size - 1
        try:
            logger.log_event("CHECK", "rotate test")
        finally:
            logger.MAX_LOG_BYTES = saved_max
        assert old.exists() and read_log(last_n=5) == read_log(last_n=10)[-5:], read_log(last_n=5)
        assert read_log(last_n=1)[0].endswith("rotate test") and len(read_log(last_n=10)) == 1, read_log(last_n=10)
        return f"categories {sorted(cats)}; rotated to {old.name}"

    @check("พิมพ์ผลภาษาไทยลง pipe ที่ไม่ใช่ UTF-8 ได้ (Stop hook บน Windows) และแจ้งวิธีตั้งค่าเมื่อไม่มีคนพิมพ์")
    def _():
        root = Path(__file__).resolve().parent.parent
        env = {**os.environ, "PYTHONIOENCODING": "cp1252"}   # เหมือน pipe ของ Windows ที่ใช้ encoding ของเครื่อง
        env.pop("PYTHONUTF8", None)
        proc = subprocess.run([sys.executable, "-c", "from tests.check_system import use_utf8_output\n"
                               "use_utf8_output()\nprint('ผ่าน [PASS]')"],
                              cwd=root, env=env, capture_output=True, timeout=120)
        out = proc.stdout.decode("utf-8", errors="replace")
        assert proc.returncode == 0 and "ผ่าน [PASS]" in out, proc.stderr.decode("utf-8", errors="replace")[-500:]
        # main.py itself: every command goes through main(), which prints Thai (and "≥", missing from cp874 too)
        proc = subprocess.run([sys.executable, "-c", "import main\nmain.load_db_config = lambda: None\n"
                               "code = main.main(['--check'])\nprint('≥ 2 pp')\nraise SystemExit(code)"],
                              cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
        out, err = proc.stdout.decode("utf-8", errors="replace"), proc.stderr.decode("utf-8", errors="replace")
        assert proc.returncode == 1 and "ยังไม่มีการตั้งค่า MySQL" in out and "≥ 2 pp" in out and "Traceback" not in err, \
            (out, err[-500:])
        # Windows: stdin connected to NUL says isatty() = True, so input() hits EOF; expect the setup hint, not EOFError
        import contextlib
        import io
        import main as cli

        class NulStdin(io.StringIO):
            def isatty(self):
                return True

        saved, sys.stdin = sys.stdin, NulStdin("")
        shown = io.StringIO()
        try:
            with contextlib.redirect_stdout(shown):
                cfg_typed = cli.ask_config_in_terminal(None, None)
        finally:
            sys.stdin = saved
        assert cfg_typed is None and cli.NOT_CONFIGURED in shown.getvalue(), shown.getvalue()
        return "stdout reconfigured to UTF-8 when the pipe encoding is cp1252 (check suite and main.py); EOF gives the setup hint"

    @check("หน้าจอ: เปิดหน้าหลัก คำนวณ ดูรายละเอียด กราฟ CRUD และ Insight ได้ (GUI smoke)")
    def _():
        return gui_smoke(db, eng)

    db.close()
    Database.drop_database(check_cfg)
    Database.drop_database(restore_cfg)
    logger.LOG_DIR, logger.LOG_PATH = saved_log
    shutil.rmtree(tmp, ignore_errors=True)
    width = max(len(n) for n, _, _ in results)
    for name, ok, detail in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name:<{width}}  {detail.splitlines()[0] if detail else ''}")
        if not ok:
            print("       " + detail.replace("\n", "\n       "))
    passed = sum(ok for _, ok, _ in results)
    print(f"\n{passed}/{len(results)} checks passed")
    return passed == len(results)


if __name__ == "__main__":
    sys.exit(0 if run_checks() else 1)
