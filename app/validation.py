"""Check what the user typed before it is saved or used in a calculation (team comment DB3).

Every number is converted here, once: whole-number fields (age, months, ID, 0/1 flags) become
int, money and rates become float. A wrong value is never saved or computed; the user gets one
message in Thai that lists every field to fix, e.g.

    อายุ (ปี): ต้องเป็นจำนวนเต็ม แต่กรอก "abc"
    ยอดหนี้บ้านคงเหลือ (บาท): ต้องมากกว่า 0 แต่กรอก "-100"

The same ranges are enforced again by the CHECK constraints in database.py, so data typed
directly into MySQL is protected too.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


class InputError(ValueError):
    """One or more fields are wrong. str(error) is the Thai message to show the user."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("กรุณาแก้ข้อมูลต่อไปนี้:\n" + "\n".join(f"• {p}" for p in problems))


@dataclass(frozen=True)
class Rule:
    label: str                   # Thai name shown in the message
    kind: str                    # "int", "float", "text" or "date"
    minimum: float | None = None
    maximum: float | None = None
    above_zero: bool = False     # must be > 0 (not just >= 0)
    required: bool = True
    choices: tuple = ()


def _clean_number(text: str) -> str:
    return text.replace(",", "").replace(" ", "").replace(" ", "")


def convert(rule: Rule, raw, problems: list[str]):
    """Return the value as int/float/str/None, or record a Thai problem and return None."""
    text = "" if raw is None else str(raw).strip()
    if text == "":
        if rule.required:
            problems.append(f"{rule.label}: ห้ามว่าง")
        return None
    if rule.kind == "text":
        if rule.choices and text not in rule.choices:
            problems.append(f"{rule.label}: ต้องเป็นค่าใดค่าหนึ่งใน {', '.join(rule.choices)} แต่กรอก \"{text}\"")
            return None
        return text
    if rule.kind == "date":
        try:
            return datetime.strptime(text[:10], "%Y-%m-%d").date().isoformat()
        except ValueError:
            problems.append(f"{rule.label}: ต้องเป็นวันที่รูปแบบ YYYY-MM-DD เช่น 2026-12-31 แต่กรอก \"{text}\"")
            return None
    try:
        number = float(_clean_number(text))
    except ValueError:
        what = "จำนวนเต็ม" if rule.kind == "int" else "ตัวเลข"
        problems.append(f"{rule.label}: ต้องเป็น{what} แต่กรอก \"{text}\"")
        return None
    if number != number or number in (float("inf"), float("-inf")):
        problems.append(f"{rule.label}: ต้องเป็นตัวเลข แต่กรอก \"{text}\"")
        return None
    if rule.kind == "int":
        if number != int(number):
            problems.append(f"{rule.label}: ต้องเป็นจำนวนเต็ม (ไม่มีทศนิยม) แต่กรอก \"{text}\"")
            return None
        number = int(number)
    if rule.above_zero and number <= 0:
        problems.append(f"{rule.label}: ต้องมากกว่า 0 แต่กรอก \"{text}\"")
        return None
    if rule.minimum is not None and rule.maximum is not None and not rule.minimum <= number <= rule.maximum:
        problems.append(f"{rule.label}: ต้องอยู่ระหว่าง {rule.minimum:g} ถึง {rule.maximum:g} แต่กรอก \"{text}\"")
        return None
    if rule.minimum is not None and rule.maximum is None and number < rule.minimum:
        problems.append(f"{rule.label}: ต้องไม่น้อยกว่า {rule.minimum:g} แต่กรอก \"{text}\"")
        return None
    if choices := rule.choices:
        if number not in choices:
            problems.append(f"{rule.label}: ต้องเป็น {' หรือ '.join(map(str, choices))} แต่กรอก \"{text}\"")
            return None
    return number


MONTHS = (1, 600)        # up to 50 years
RATE = (0, 30)           # interest rate in % per year
AGE = (18, 100)          # same as the CHECK constraint on borrowers.age

# -- main window fields (keys of gui_main.FIELDS) -------------------------------------------------
BORROWER_FIELDS = {
    "name": Rule("ชื่อหรือรหัสลูกค้า", "text", required=False),
    "age": Rule("อายุ (ปี)", "int", *AGE),
    "income": Rule("รายได้ต่อเดือน (บาท)", "float", above_zero=True),
    "other": Rule("ภาระหนี้อื่นต่อเดือน (บาท)", "float", minimum=0, required=False),
    "maxpay": Rule("ค่างวดสูงสุดที่รับได้ (บาท)", "float", above_zero=True, required=False),
    "property": Rule("ราคาประเมินบ้าน (บาท)", "float", above_zero=True),
    "holding": Rule("ระยะที่ตั้งใจถือสัญญา (เดือน)", "int", *MONTHS),
    "bank": Rule("ธนาคารปัจจุบัน", "text"),
    "hbal": Rule("ยอดหนี้บ้านคงเหลือ (บาท)", "float", above_zero=True),
    "hrate": Rule("ดอกเบี้ยบ้านปัจจุบัน (%)", "float", *RATE),
    "hmonths": Rule("ระยะเวลาคงเหลือของหนี้บ้าน (เดือน)", "int", *MONTHS),
}
MULTI_FIELDS = {
    "mbal": Rule("ยอดหนี้อเนกประสงค์ (บาท)", "float", above_zero=True),
    "mrate": Rule("ดอกเบี้ยอเนกประสงค์ (%)", "float", *RATE),
    "mmonths": Rule("ระยะเวลาคงเหลือของหนี้อเนกประสงค์ (เดือน)", "int", *MONTHS),
}
RETENTION_FIELDS = {
    "rhome": Rule("Retention บ้าน (%)", "float", *RATE, required=False),
    "rmulti": Rule("Retention อเนกประสงค์ (%)", "float", *RATE, required=False),
    "rterm": Rule("ระยะผ่อนหลังรับ Retention (เดือน)", "int", *MONTHS, required=False),
    "rfee": Rule("ค่าธรรมเนียม Retention (บาท)", "float", minimum=0, required=False),
    "rcash": Rule("Cashback Retention (บาท)", "float", minimum=0, required=False),
}
COST_FIELDS = {
    "compare": Rule("ช่วงเปรียบเทียบ (เดือน)", "int", *MONTHS),
    "term": Rule("ระยะสัญญาใหม่ (เดือน)", "int", *MONTHS),
    "mort": Rule("ค่าจดจำนอง (% ของวงเงิน)", "float", 0, 10),
    "stamp": Rule("อากรแสตมป์ (% ของวงเงิน)", "float", 0, 10),
    "appraisal": Rule("ค่าประเมินหลักทรัพย์ (บาท)", "float", minimum=0, required=False),
    "mrta": Rule("ค่าเบี้ย MRTA โดยประมาณ (บาท)", "float", minimum=0, required=False),
    # Issue #19: the date the package data is used as of; empty = the date the bank data was collected
    "asof": Rule("วันที่ใช้ข้อมูล (YYYY-MM-DD)", "date", required=False),
}

THAI_MONTHS = ("ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.")


def thai_date(iso: str | None) -> str:
    """2026-11-28 -> 28 พ.ย. 2569 (Buddhist year), for messages on screen."""
    if not iso:
        return "-"
    d = datetime.strptime(str(iso)[:10], "%Y-%m-%d")
    return f"{d.day} {THAI_MONTHS[d.month - 1]} {d.year + 543}"


def _check(rules: dict[str, Rule], form: dict, problems: list[str]) -> dict:
    return {key: convert(rule, form.get(key), problems) for key, rule in rules.items()}


def check_borrower_form(form: dict, bank_codes: set[str] | None = None) -> dict:
    """Validate the borrower part of the main window. Returns typed values; raises InputError."""
    problems: list[str] = []
    out = _check(BORROWER_FIELDS, form, problems)
    if out["bank"]:
        out["bank"] = out["bank"].upper()
        if bank_codes is not None and out["bank"] not in bank_codes:
            problems.append(f"ธนาคารปัจจุบัน: ไม่พบรหัสธนาคาร \"{out['bank']}\" ในตาราง banks")
    if form.get("has_multi"):
        out.update(_check(MULTI_FIELDS, form, problems))
    if form.get("has_retention"):
        ret = _check(RETENTION_FIELDS, form, problems)
        if not (form.get("rhome") or "").strip() and not (form.get("rmulti") or "").strip():
            problems.append("Retention: เลือก \"มีข้อเสนอ Retention\" แล้ว ต้องกรอกอัตรา Retention บ้านหรืออเนกประสงค์อย่างน้อย 1 ช่อง")
        out.update(ret)
    if problems:
        raise InputError(problems)
    out["other"] = out["other"] or 0.0
    out["rfee"], out["rcash"] = out.get("rfee") or 0.0, out.get("rcash") or 0.0
    return out


def check_cost_form(form: dict, use_holding: bool) -> dict:
    """Validate the calculation assumptions. The comparison period is the holding period when
    "use holding period" is ticked, so only then is the holding field required here."""
    problems: list[str] = []
    rules = dict(COST_FIELDS)
    if use_holding:
        rules["holding"] = BORROWER_FIELDS["holding"]
        rules["compare"] = Rule(COST_FIELDS["compare"].label, "int", *MONTHS, required=False)
    out = _check(rules, form, problems)
    if problems:
        raise InputError(problems)
    out["appraisal"], out["mrta"] = out["appraisal"] or 0.0, out["mrta"] or 0.0
    out["horizon"] = out["holding"] if use_holding else out["compare"]
    return out


# -- CRUD window: extra rules per table column, matching the CHECK constraints in database.py -----
COLUMN_RULES: dict[tuple[str, str], Rule] = {
    ("borrowers", "age"): Rule("age (อายุ)", "int", *AGE),
    ("borrowers", "monthly_income"): Rule("monthly_income (รายได้ต่อเดือน)", "float", minimum=0),
    ("borrowers", "other_debt_payment"): Rule("other_debt_payment (ภาระหนี้อื่น)", "float", minimum=0),
    ("borrowers", "maximum_affordable_payment"): Rule("maximum_affordable_payment (ค่างวดสูงสุดที่รับได้)", "float", above_zero=True),
    ("borrowers", "property_appraised_value"): Rule("property_appraised_value (ราคาประเมินบ้าน)", "float", above_zero=True),
    ("borrowers", "expected_holding_months"): Rule("expected_holding_months (ระยะที่ตั้งใจถือ)", "int", *MONTHS),
    ("existing_loans", "loan_type"): Rule("loan_type (ประเภทสินเชื่อ)", "text", choices=("HOME_LOAN", "MULTIPURPOSE_LOAN")),
    ("existing_loans", "outstanding_balance"): Rule("outstanding_balance (ยอดหนี้คงเหลือ)", "float", above_zero=True),
    ("existing_loans", "current_interest_rate"): Rule("current_interest_rate (ดอกเบี้ยปัจจุบัน %)", "float", *RATE),
    ("existing_loans", "remaining_months"): Rule("remaining_months (เดือนคงเหลือ)", "int", *MONTHS),
    ("retention_offers", "home_rate"): Rule("home_rate (Retention บ้าน %)", "float", *RATE),
    ("retention_offers", "multipurpose_rate"): Rule("multipurpose_rate (Retention อเนกประสงค์ %)", "float", *RATE),
    ("retention_offers", "term_months"): Rule("term_months (ระยะเวลา)", "int", *MONTHS),
    ("retention_offers", "upfront_fee"): Rule("upfront_fee (ค่าธรรมเนียม)", "float", minimum=0),
    ("retention_offers", "cashback"): Rule("cashback", "float", minimum=0),
    ("refinance_packages", "low_payment_per_million_baht"): Rule("low_payment_per_million_baht (ค่างวดผ่อนต่ำต่อล้าน)",
                                                                 "float", above_zero=True),
    ("refinance_packages", "low_payment_months"): Rule("low_payment_months (ช่วงผ่อนต่ำ เดือน)", "int", 1, 120),
}


def column_rule(table: str, column: str, kind: str) -> Rule:
    """Rule for one CRUD column: a specific one above, a 0/1 flag, or a plain type check."""
    rule = COLUMN_RULES.get((table, column))
    if rule is not None:
        return Rule(rule.label, rule.kind, rule.minimum, rule.maximum, rule.above_zero, False, rule.choices)
    if column in ("active_status", "eligible", "mrta_required", "exclude_mrta_required") or column.startswith("accepts_"):
        return Rule(column, "int", required=False, choices=(0, 1))
    return Rule(column, kind, required=False)


def number_text(value, exact: bool = False) -> str:
    """Number with thousands separators (DB10): 30000.0 -> "30,000", 23924.2232 -> "23,924.22", 3.875 -> "3.875".
    exact=True keeps every meaningful decimal, for edit boxes, so saving a form never rounds the stored value."""
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, int) or float(value).is_integer():
        return f"{int(value):,}"
    if exact:   # shortest text that reads back as the same float, e.g. 23,924.223257546073
        text = repr(float(value))
        if "e" in text or "E" in text:
            text = f"{value:.12f}".rstrip("0").rstrip(".")
        whole, _, frac = text.partition(".")
        sign = "-" if whole.startswith("-") else ""
        return sign + f"{int(whole.lstrip('-')):,}" + (f".{frac}" if frac.strip("0") else "")
    decimals = 2 if abs(value) >= 1000 else 4
    return f"{value:,.{decimals}f}".rstrip("0").rstrip(".")
