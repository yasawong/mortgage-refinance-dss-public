"""Read borrowers from a CSV file (text file), e.g. the responses of the Re-Fin Google Form.

The CSV may use the Google Form question titles (tools/Re-Fin_google_form.gs, downloaded from the
response sheet as .csv) or the short keys of the main window (name, age, income, ...). Each row
becomes the same dict the main window builds, so Controller.save_borrower checks it with the same
rules and Thai messages as typing it on screen.
"""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

# key: (Google Form question title, plain CSV header[, other accepted header])
COLUMNS = {
    "consent": ("ความยินยอมในการใช้ข้อมูล", "consent"),
    "name": ("รหัสผู้กู้", "name", "code", "borrower_name"),   # borrower code; stored in borrowers.borrower_name
    "age": ("อายุ (ปี)", "age"),
    "income": ("รายได้ต่อเดือน (บาท)", "income", "monthly_income"),
    "other": ("ภาระหนี้อื่นต่อเดือน (บาท)", "other", "other_debt_payment"),
    "property": ("ราคาประเมินบ้านหรือคอนโด (บาท)", "property", "property_appraised_value"),
    "maxpay": ("ค่างวดสูงสุดที่ผ่อนไหวต่อเดือน (บาท)", "maxpay", "maximum_affordable_payment"),
    "holding": ("ตั้งใจจะถือสัญญาใหม่นานกี่เดือน", "holding", "expected_holding_months"),
    "bank": ("ธนาคารปัจจุบัน", "bank", "current_bank_code"),
    "hbal": ("ยอดหนี้บ้านคงเหลือ (บาท)", "hbal", "home_balance"),
    "hrate": ("ดอกเบี้ยบ้านปัจจุบัน (% ต่อปี)", "hrate", "home_rate"),
    "hmonths": ("ระยะเวลาผ่อนบ้านคงเหลือ (เดือน)", "hmonths", "home_remaining_months"),
    "has_multi": ("มีสินเชื่ออเนกประสงค์ (Home for Cash) ที่ใช้บ้านหลังเดียวกันค้ำประกันหรือไม่", "has_multi"),
    "mbal": ("ยอดหนี้อเนกประสงค์คงเหลือ (บาท)", "mbal", "multi_balance"),
    "mrate": ("ดอกเบี้ยอเนกประสงค์ปัจจุบัน (% ต่อปี)", "mrate", "multi_rate"),
    "mmonths": ("ระยะเวลาผ่อนอเนกประสงค์คงเหลือ (เดือน)", "mmonths", "multi_remaining_months"),
    "has_retention": ("ธนาคารเดิมเสนอลดดอกเบี้ยให้ (Retention) แล้วหรือไม่", "has_retention"),
    "rhome": ("ดอกเบี้ยบ้านที่ธนาคารเดิมเสนอ (% ต่อปี)", "rhome", "retention_home_rate"),
    "rmulti": ("ดอกเบี้ยอเนกประสงค์ที่ธนาคารเดิมเสนอ (% ต่อปี)", "rmulti", "retention_multi_rate"),
    "rterm": ("ระยะเวลาผ่อนหลังรับข้อเสนอ (เดือน)", "rterm", "retention_term_months"),
    "rfee": ("ค่าธรรมเนียมที่ต้องจ่าย (บาท)", "rfee", "retention_fee"),
    "rcash": ("เงินคืนหรือส่วนลดที่ได้รับ (cashback, บาท)", "rcash", "retention_cashback"),
    # not borrower data: assumptions for the analysis right after the import (empty term = remaining home months)
    "term": ("ต้องการผ่อนสัญญาใหม่นานกี่เดือน", "term"),
    "mrta": ("ยินดีทำประกันคุ้มครองสินเชื่อ (MRTA) กับสัญญาใหม่หรือไม่", "mrta"),
}
REQUIRED = ("name", "age", "income", "property", "holding", "bank", "hbal", "hrate", "hmonths")
YES = {"มี", "ใช่", "yes", "y", "true", "1"}
NO_MRTA = {"ไม่ทำ", "no", "n", "false", "0"}


class CsvFormatError(ValueError):
    """The file cannot be read as borrower data at all (wrong encoding or missing columns)."""


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp874"):        # Google Sheets: UTF-8; Excel on Thai Windows: cp874
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise CsvFormatError("อ่านไฟล์ไม่ได้: ต้องเป็น CSV แบบ UTF-8 (ดาวน์โหลดจาก Google Sheet: File > Download > CSV)")


def _yes(text: str) -> bool:
    return text.strip().lower() in YES


def read_borrower_csv(path) -> tuple[list[tuple[int, dict]], list[int], bool]:
    """Return ([(line number, main-window dict)], [line numbers skipped because consent was not given],
    whether the file has a consent column). Without that column no row can be checked for consent: the rows
    are still returned, and the caller warns (Issue #20, option B). Besides the main-window keys each dict
    has "term" (text, may be empty) and "no_mrta" (bool)."""
    text = _decode(Path(path).read_bytes())
    reader = csv.DictReader(io.StringIO(text))
    headers = [h.strip() for h in (reader.fieldnames or [])]
    lookup = {}
    for key, names in COLUMNS.items():
        for h in headers:
            if h in names:
                lookup[key] = h
                break
    missing = [COLUMNS[k][0] for k in REQUIRED if k not in lookup]
    if missing:
        raise CsvFormatError("ไฟล์ไม่มีคอลัมน์ที่จำเป็น: " + ", ".join(missing))
    rows, no_consent = [], []
    for line, raw in enumerate(reader, start=2):              # line 1 is the header
        row = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
        if not any(row.values()):
            continue
        value = {key: row.get(h, "") for key, h in lookup.items()}
        if "consent" in lookup and not value["consent"].startswith("ยินยอม"):
            no_consent.append(line)
            continue
        bank = value.get("bank", "")
        m = re.search(r"\(([A-Za-z]+)\)\s*$", bank)            # "ธนาคารกรุงเทพ (BBL)" -> BBL
        form = {k: value.get(k, "") for k in COLUMNS if k not in ("consent", "has_multi", "has_retention", "mrta")}
        form["no_mrta"] = value.get("mrta", "").strip().lower() in NO_MRTA
        form["name"] = form["name"].strip().upper()             # "rf001" and "RF001" are the same borrower
        form["bank"] = m.group(1) if m else bank
        form["has_multi"] = _yes(value["has_multi"]) if "has_multi" in lookup else bool(value.get("mbal"))
        form["has_retention"] = (_yes(value["has_retention"]) if "has_retention" in lookup
                                 else bool(value.get("rhome") or value.get("rmulti")))
        rows.append((line, form))
    return rows, no_consent, "consent" in lookup
