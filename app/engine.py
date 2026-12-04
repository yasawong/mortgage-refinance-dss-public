"""Refinance calculation engine: compare CURRENT, RETENTION and every eligible package.

Fixes compared with the first version:
- LTV is checked on the total debt secured by the property (home + multipurpose).
- The MRTA premium is charged only to packages with mrta_required = 1; if no premium
  is entered those options carry a warning instead of looking free.
- A promotion can only offset the cost it waives (mortgage fee, stamp duty, appraisal),
  and a promotion with clawback is ignored when the borrower plans to leave earlier.
- Expired packages, a requested term longer than the package allows, and the
  retention term are handled.
- Both the first and the highest monthly payment in the comparison period are kept.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .config import MORTGAGE_FEE_CAP_BAHT, STAMP_DUTY_CAP_BAHT
from .logger import log_event


def pmt(principal: float, annual_rate: float, months: int) -> float:
    if principal <= 0 or months <= 0:
        return 0.0
    r = annual_rate / 100 / 12
    if r == 0:
        return principal / months
    f = (1 + r) ** months
    return principal * r * f / (f - 1)


# Warning for a package that requires MRTA when no premium was entered. _mrta_break_even replaces only this
# text (and its own earlier line), so other warnings that mention MRTA, such as the MRTA_SUBSIDY clawback, stay.
MRTA_PREMIUM_MISSING = "ต้องทำ MRTA แต่ยังไม่ได้กรอกค่าเบี้ย"
MRTA_BREAK_EVEN_PREFIX = "ต้องทำ MRTA:"


@dataclass
class CostInputs:
    comparison_months: int = 36
    new_term_months: int = 240
    mortgage_fee_percent: float = 1.0
    stamp_duty_percent: float = 0.05
    appraisal_fee_baht: float = 0.0
    mrta_premium_baht: float = 0.0
    exclude_mrta_required: bool = False   # P6: the borrower will not buy MRTA, so packages that require it drop out
    # Issue #19: packages and promotions are valid as of this date (YYYY-MM-DD). None = the date the bank data was
    # collected (Database.data_as_of), so the program keeps comparing the collected market after the data expires.
    as_of_date: str | None = None


# Team decision 4 Dec 2026: the DSR is not used. analysis_runs.dsr_limit_percent stays in schema v4 so that saved
# .sql files (the submission file among them) still restore; new runs store 100 there, meaning "no ceiling".
DSR_COLUMN_NOT_USED = 100.0


@dataclass
class Result:
    code: str
    name: str
    bank: str
    scenario: str
    first_payment: float
    max_payment: float
    interest: float
    upfront: float
    ending: float
    cost: float
    eligible: bool
    reason: str
    schedule: list = field(default_factory=list, repr=False)
    warnings: list = field(default_factory=list)
    rank: int = 0
    be: int | None = None
    upfront_detail: dict | None = None    # itemised upfront cost (P13)
    avg_rate_3y: float | None = None      # home-loan rate, average of months 1-36
    rate_month_37: float | None = None    # home-loan rate after the usual 3-year promotion
    mrta_required: bool = False
    low_months: int = 0                   # P11: months of the low payment, when they reach past the comparison
    after_low_payment: float | None = None   # payment in the month after the low period (outside the comparison)
    next_payment: float | None = None        # payment in the month after the comparison period (memo 3 Dec 2026)


PROMO_COST_CATEGORY = {
    "FREE_MORTGAGE_REGISTRATION": "mortgage_fee",
    "FREE_STAMP_DUTY": "stamp_duty",
    "FREE_APPRAISAL": "appraisal",
    "MRTA_SUBSIDY": "mrta",
    "CASHBACK": "cash",
}


ELIGIBILITY_SQL = """
WITH params AS (
    SELECT CAST(? AS DOUBLE) AS amount, CAST(? AS DOUBLE) AS secured_total, CAST(? AS DOUBLE) AS property_value,
           CAST(? AS DOUBLE) AS age, CAST(? AS DOUBLE) AS term_months, CAST(? AS DOUBLE) AS income,
           CAST(? AS DATE) AS today, CAST(? AS CHAR(20)) AS category, CAST(? AS SIGNED) AS no_mrta),
pkg AS (
    SELECT p.*, g.bank_code, g.loan_category,
           params.secured_total * 100 / params.property_value AS ltv,
           params.age + params.term_months / 12               AS age_at_end,
           params.age                                         AS borrower_age,
           params.amount, params.term_months, params.income, params.no_mrta
    FROM refinance_packages p
    JOIN package_groups g ON g.group_code = p.group_code
    CROSS JOIN params
    WHERE p.active_status = 1 AND g.active_status = 1
      AND (p.expiry_date IS NULL OR p.expiry_date >= params.today)
      AND g.loan_category = params.category),
rule_check AS (   -- each numeric rule with the borrower's value it is compared with
    SELECT pkg.package_code, r.rule_code, COALESCE(r.description, r.rule_type) AS reason, r.operator,
           CAST(r.rule_value AS DOUBLE) AS limit_value,
           CASE WHEN r.rule_type IN ('MINIMUM_INCOME', 'MAXIMUM_INCOME') THEN pkg.income
                WHEN r.rule_type = 'MAXIMUM_LTV' THEN pkg.ltv
                WHEN r.rule_type IN ('MINIMUM_AGE', 'MAXIMUM_AGE') THEN pkg.borrower_age   -- age when applying
                ELSE pkg.age_at_end END AS actual
    FROM pkg
    JOIN package_eligibility_rules r ON r.package_code = pkg.package_code AND r.active_status = 1
    WHERE r.rule_type IN ('MINIMUM_INCOME', 'MAXIMUM_INCOME', 'MAXIMUM_LTV', 'MAXIMUM_AGE_AT_END',
                          'MINIMUM_AGE', 'MAXIMUM_AGE')),
rule_fail AS (
    SELECT package_code, GROUP_CONCAT(reason ORDER BY rule_code SEPARATOR ' | ') AS reasons
    FROM rule_check
    WHERE NOT (CASE operator WHEN '>=' THEN actual >= limit_value
                             WHEN '<=' THEN actual <= limit_value
                             WHEN '='  THEN actual = limit_value
                             ELSE 1 END)
    GROUP BY package_code)
SELECT pkg.*,
       TRIM(TRAILING ' | ' FROM CONCAT(
         CASE WHEN pkg.minimum_loan_amount_baht > 0 AND pkg.amount < pkg.minimum_loan_amount_baht
              THEN CONCAT('ยอด ', FORMAT(pkg.amount, 0), ' ต่ำกว่าขั้นต่ำ ', FORMAT(pkg.minimum_loan_amount_baht, 0), ' | ')
              ELSE '' END,
         CASE WHEN pkg.maximum_loan_amount_baht > 0 AND pkg.amount > pkg.maximum_loan_amount_baht
              THEN CONCAT('ยอด ', FORMAT(pkg.amount, 0), ' สูงกว่าสูงสุด ', FORMAT(pkg.maximum_loan_amount_baht, 0), ' | ')
              ELSE '' END,
         CASE WHEN pkg.maximum_ltv_percent > 0 AND pkg.ltv > pkg.maximum_ltv_percent
              THEN CONCAT('LTV รวม ', FORMAT(pkg.ltv, 1), '% เกิน ', pkg.maximum_ltv_percent + 0, '% | ')
              ELSE '' END,
         CASE WHEN pkg.maximum_borrower_age_at_end > 0 AND pkg.age_at_end > pkg.maximum_borrower_age_at_end
              THEN CONCAT('อายุเมื่อครบสัญญาเกิน ', pkg.maximum_borrower_age_at_end, ' ปี | ')
              ELSE '' END,
         CASE WHEN pkg.maximum_term_months > 0 AND pkg.term_months > pkg.maximum_term_months
              THEN CONCAT('ระยะกู้ ', FORMAT(pkg.term_months, 0), ' เดือนเกินที่แพ็กเกจให้ (', pkg.maximum_term_months, ' เดือน) | ')
              ELSE '' END,
         CASE WHEN pkg.loan_category = 'HOME_FOR_CASH'
                   AND EXISTS (SELECT 1 FROM package_eligibility_rules a
                               WHERE a.package_code = pkg.package_code AND a.rule_type = 'ALLOWED_LOAN_TYPE'
                                 AND a.active_status = 1)
                   AND NOT EXISTS (SELECT 1 FROM package_eligibility_rules a
                                   WHERE a.package_code = pkg.package_code AND a.rule_type = 'ALLOWED_LOAN_TYPE'
                                     AND a.active_status = 1 AND a.rule_value LIKE '%MULTIPURPOSE_LOAN%')
              THEN 'แพ็กเกจนี้ไม่รับย้ายหนี้อเนกประสงค์เดิม (ALLOWED_LOAN_TYPE ไม่มี MULTIPURPOSE_LOAN) | '
              ELSE '' END,
         -- P6: the borrower chose not to buy MRTA
         CASE WHEN pkg.no_mrta = 1 AND pkg.mrta_required = 1
              THEN 'บังคับทำประกัน MRTA แต่ผู้กู้เลือกไม่ทำ MRTA | ' ELSE '' END,
         -- P12: packages for a special customer group (e.g. GHB welfare customers through an MOU) are not shown;
         -- the system serves general retail borrowers
         COALESCE((SELECT CONCAT(MIN(c.description), ' (ระบบแสดงเฉพาะลูกค้ารายย่อยทั่วไป) | ')
                   FROM package_eligibility_rules c
                   WHERE c.package_code = pkg.package_code AND c.rule_type = 'CUSTOMER_GROUP'
                     AND c.active_status = 1 AND c.rule_value <> 'RETAIL'), ''),
         COALESCE(rule_fail.reasons, ''))) AS reasons,
       -- Issue #5 / P1: the ALLOWED_LOAN_TYPE rule (not the accepts_multipurpose_loan flag) says whether a
       -- refinance package can take the old multipurpose loan into the same refinance amount
       EXISTS (SELECT 1 FROM package_eligibility_rules a
               WHERE a.package_code = pkg.package_code AND a.rule_type = 'ALLOWED_LOAN_TYPE'
                 AND a.active_status = 1 AND a.rule_value LIKE '%MULTIPURPOSE_LOAN%') AS takes_multipurpose
FROM pkg
LEFT JOIN rule_fail ON rule_fail.package_code = pkg.package_code
ORDER BY pkg.bank_code, pkg.package_code;
"""


class Engine:
    def __init__(self, db):
        self.db = db
        self.rate_cache: dict[tuple[str, str], list[tuple[int, int, float]]] = {}
        self.promo_cache: dict[str, list[dict]] = {}
        self.last_rejected: list[tuple[str, str, str]] = []

    # -- data -------------------------------------------------------------------
    def load_caches(self, today: str) -> None:
        self.rate_cache.clear()
        for r in self.db.query("SELECT package_code, loan_type, start_month, end_month, effective_rate_percent "
                               "FROM package_interest_tiers ORDER BY package_code, loan_type, start_month"):
            end = r["end_month"] if r["end_month"] is not None else 10**9
            self.rate_cache.setdefault((r["package_code"], r["loan_type"]), []).append(
                (r["start_month"], end, r["effective_rate_percent"]))
        self.promo_cache.clear()
        for r in self.db.query("SELECT * FROM package_promotions WHERE active_status = 1 "
                               "AND (end_date IS NULL OR end_date >= ?)", (today,)):
            self.promo_cache.setdefault(r["package_code"], []).append(dict(r))

    def rate(self, pkg: str, loan_type: str, month: int) -> float | None:
        for start, end, rate in self.rate_cache.get((pkg, loan_type), []):
            if start <= month <= end:
                return rate
        return None

    # -- simulation -------------------------------------------------------------
    def simulate(self, principal, term, horizon, rate=None, pkg=None, loan_type=None, low=None):
        """Month-by-month amortization. Returns (schedule, interest, ending_balance).
        low = (baht per 1,000,000, months): a fixed low payment for the first months (P11); afterwards the
        payment is worked out again from the balance and the months left (the bank does not say; assumption)."""
        bal, interest, schedule = principal, 0.0, []
        low_pay, low_months = (low[0] * principal / 1_000_000, low[1]) if low else (None, 0)
        for m in range(1, min(term, horizon) + 1):
            rt = rate if rate is not None else self.rate(pkg, loan_type, m)
            if rt is None:
                raise ValueError(f"{pkg}: ไม่มีอัตรา {loan_type} เดือนที่ {m}")
            i = bal * rt / 100 / 12
            if low_pay is not None and m <= low_months and m < term:
                pay = min(low_pay, bal + i)
                bal = max(0.0, bal - (pay - i))   # a payment below the interest would add the rest to the balance
            else:
                pay = pmt(bal, rt, term - m + 1)
                bal = max(0.0, bal - max(0.0, pay - i))
            interest += i
            schedule.append({"month": m, "payment": pay, "interest": i, "balance": bal})
        return schedule, interest, bal

    @staticmethod
    def low_payment(pkg) -> tuple[float, int] | None:
        """(baht per million, months) of a low-payment package (P11), or None."""
        per_m, months = pkg["low_payment_per_million_baht"], pkg["low_payment_months"]
        return (float(per_m), int(months)) if per_m is not None and months is not None else None

    def low_payment_warning(self, pkg, amount, term, horizon) -> tuple[str | None, float | None]:
        """Explain the low-payment period; say what the payment becomes when that is outside the comparison.
        Returns (warning text, payment of this loan in the month after the low period if that month is outside)."""
        low = self.low_payment(pkg)
        if low is None:
            return None, None
        after_pay = None
        per_m, months = low
        text = (f"{pkg['package_code']}: ผ่อนต่ำล้านละ {per_m:,.0f} บาท {months} เดือนแรก (ค่างวด {per_m * amount / 1_000_000:,.0f}) "
                "ตัดเงินต้นได้น้อยกว่าปกติ หลังจากนั้นค่างวดคิดใหม่จากยอดคงเหลือ (สมมติฐาน ธนาคารไม่ได้ระบุ)")
        if months >= horizon and months < term:
            after = self.simulate(amount, term, months + 1, pkg=pkg["package_code"], loan_type="HOME_LOAN", low=low)[0]
            after_pay = after[-1]["payment"]
            text += (f"; ช่วงผ่อนต่ำยาวถึงหรือเกินช่วงเปรียบเทียบ {horizon} เดือน ค่างวดเดือนที่ {months + 1} "
                     f"จะเพิ่มเป็นประมาณ {after_pay:,.0f} บาท ซึ่งไม่อยู่ในค่างวดสูงสุดและกราฟ")
        return text, after_pay

    @staticmethod
    def combine(parts, upfront):
        out, paid = [], upfront
        n = max((len(s) for s in parts), default=0)
        for i in range(n):
            pay = sum(s[i]["payment"] for s in parts if i < len(s))
            itr = sum(s[i]["interest"] for s in parts if i < len(s))
            bal = sum(s[i]["balance"] for s in parts if i < len(s))
            paid += pay
            out.append({"month": i + 1, "payment": pay, "interest": itr, "balance": bal, "burden": paid + bal})
        return out

    @staticmethod
    def break_even(option: Result, baseline: Result) -> int | None:
        for a, b in zip(option.schedule, baseline.schedule):
            if a["burden"] <= b["burden"]:
                return a["month"]
        return None

    def next_payment(self, specs, term, horizon) -> float:
        """Payment in month horizon + 1 of a combination: specs = [(amount, package, loan type, low payment)]."""
        return sum(self.simulate(amount, term, horizon + 1, pkg=pkg, loan_type=lt, low=low)[0][-1]["payment"]
                   for amount, pkg, lt, low in specs)

    def unchecked_rules(self) -> dict[str, str]:
        """Warning per package for the eligibility rules the program cannot test from the borrower's input
        (property type, salary transfer, other conditions)."""
        out: dict[str, list[str]] = {}
        for code, desc in self.db.query(
                "SELECT package_code, COALESCE(description, rule_value) FROM package_eligibility_rules "
                "WHERE active_status = 1 AND rule_type NOT IN ('MINIMUM_INCOME', 'MAXIMUM_INCOME', 'MAXIMUM_LTV', "
                "'MAXIMUM_AGE_AT_END', 'MINIMUM_AGE', 'MAXIMUM_AGE', 'CUSTOMER_GROUP', 'ALLOWED_LOAN_TYPE') "
                "ORDER BY package_code, rule_code"):
            out.setdefault(code, []).append(str(desc))
        return {code: f"{code}: เงื่อนไขที่โปรแกรมไม่ได้ตรวจ ต้องถามธนาคาร: " + "; ".join(d) for code, d in out.items()}

    def _result(self, code, name, bank, scenario, parts, upfront, eligible, reason, warnings=None):
        schedule = self.combine([p[0] for p in parts], upfront)
        interest = sum(p[1] for p in parts)
        return Result(code, name, bank, scenario,
                      first_payment=schedule[0]["payment"] if schedule else 0.0,
                      max_payment=max((s["payment"] for s in schedule), default=0.0),
                      interest=interest, upfront=upfront, ending=sum(p[2] for p in parts),
                      cost=interest + upfront, eligible=eligible, reason=reason,
                      schedule=schedule, warnings=list(warnings or []))

    # -- eligibility (SQL) ----------------------------------------------------------
    def candidate_packages(self, category, amount, secured_total, borrower, term, today, no_mrta=False):
        """Every active package of one category with the reasons it fails (empty = eligible).

        The checks run in SQL (ELIGIBILITY_SQL): loan size, LTV on the total secured debt,
        age at the end of the term, maximum term, and the eligibility rules that can be
        tested from the borrower's input (income, LTV, age).
        """
        params = (amount, secured_total, float(borrower["property_appraised_value"]), int(borrower["age"]),
                  term, float(borrower["monthly_income"]), today, category, int(bool(no_mrta)))
        return self.db.query(ELIGIBILITY_SQL, params)

    # -- costs ------------------------------------------------------------------
    def upfront_cost(self, packages, amounts, borrower, inputs: CostInputs, with_detail: bool = False):
        """Return (net upfront cost, warnings) for one package combination; with_detail=True also returns
        the itemised costs, the promotion offsets and the clawback conditions (P13)."""
        total = sum(amounts)
        costs = {
            "mortgage_fee": min(total * inputs.mortgage_fee_percent / 100, MORTGAGE_FEE_CAP_BAHT),
            "stamp_duty": min(total * inputs.stamp_duty_percent / 100, STAMP_DUTY_CAP_BAHT),
            "appraisal": inputs.appraisal_fee_baht,
            "mrta": inputs.mrta_premium_baht if any(p["mrta_required"] for p in packages) else 0.0,
        }
        warnings = []
        if any(p["mrta_required"] for p in packages) and inputs.mrta_premium_baht <= 0:
            warnings.append(MRTA_PREMIUM_MISSING)
        benefit = {k: 0.0 for k in costs}
        cash = 0.0
        promo_lines, clawbacks = [], []
        holding = int(borrower["expected_holding_months"] or 0)
        prop = float(borrower["property_appraised_value"])
        for pkg, amount in zip(packages, amounts):
            for promo in self.promo_cache.get(pkg["package_code"], []):
                category = PROMO_COST_CATEGORY.get(promo["promotion_type"])
                method = promo["calculation_method"]
                if category is None or method in ("TEXT_ONLY", "RATE_DISCOUNT"):
                    continue
                if promo["clawback_months"] and holding < promo["clawback_months"]:
                    warnings.append(f"ไม่นับ {promo['promotion_type']} เพราะถือสัญญาน้อยกว่า clawback "
                                    f"{promo['clawback_months']} เดือน")
                    continue
                value = float(promo["promotion_value"] or 0)
                amount_baht = {"FIXED_AMOUNT": value, "PERCENT_OF_LOAN": amount * value / 100,
                               "PERCENT_OF_PROPERTY_VALUE": prop * value / 100,
                               # D3: "free X" with no amount = the whole cost of that item (up to maximum_benefit_baht)
                               "FULL_COST": costs.get(category, 0.0)}.get(method, 0.0)
                if promo["maximum_benefit_baht"]:
                    amount_baht = min(amount_baht, float(promo["maximum_benefit_baht"]))
                if category == "cash":
                    cash += amount_baht
                else:
                    benefit[category] += amount_baht
                promo_lines.append((pkg["package_code"], promo["promotion_type"], amount_baht))
                if promo["clawback_months"]:
                    clawbacks.append(f"{pkg['package_code']}: {promo['promotion_type']} ถูกเรียกคืนถ้าปิดบัญชีภายใน "
                                     f"{promo['clawback_months']} เดือน")
        offsets = {k: min(benefit[k], costs[k]) for k in costs}
        net = sum(costs.values()) - sum(offsets.values()) - cash
        if not with_detail:
            return net, warnings
        return net, warnings, {"costs": costs, "offsets": offsets, "cash": cash, "net": net,
                               "promotions": promo_lines, "clawbacks": clawbacks}

    # -- main entry -------------------------------------------------------------
    def analyze(self, borrower_id: int, inputs: CostInputs, today: str | None = None, persist: bool = True):
        """persist=False calculates without writing analysis_runs / analysis_results (run id None)."""
        today = today or inputs.as_of_date or self.db.data_as_of() or date.today().isoformat()
        self.load_caches(today)
        borrower = self.db.query("SELECT * FROM borrowers WHERE borrower_id = ?", (borrower_id,))
        loans = self.db.query("SELECT * FROM existing_loans WHERE borrower_id = ? ORDER BY loan_id", (borrower_id,))
        if not borrower or not loans:
            raise ValueError("ไม่พบผู้กู้หรือสัญญาเดิม")
        borrower = borrower[0]
        home = next((x for x in loans if x["loan_type"] == "HOME_LOAN"), None)
        multi = next((x for x in loans if x["loan_type"] == "MULTIPURPOSE_LOAN"), None)
        if home is None:
            raise ValueError("ต้องมี HOME_LOAN อย่างน้อย 1 สัญญา")
        horizon, term = inputs.comparison_months, inputs.new_term_months
        home_amt = float(home["outstanding_balance"])
        multi_amt = float(multi["outstanding_balance"]) if multi else 0.0
        secured_total = home_amt + multi_amt

        # CURRENT
        parts = [self.simulate(float(x["outstanding_balance"]), int(x["remaining_months"]), horizon,
                               rate=float(x["current_interest_rate"])) for x in loans]
        current = self._result("CURRENT", "อยู่สัญญาปัจจุบัน", home["current_bank_code"], "CURRENT",
                               parts, 0.0, True, "Baseline")
        current.avg_rate_3y = current.rate_month_37 = float(home["current_interest_rate"])
        results = [current]

        # RETENTION (latest offer)
        ret = self.db.query("SELECT * FROM retention_offers WHERE borrower_id = ? ORDER BY retention_id DESC LIMIT 1",
                            (borrower_id,))
        if ret:
            ret = ret[0]
            parts, missing = [], []
            for loan in loans:
                rate = ret["home_rate"] if loan["loan_type"] == "HOME_LOAN" else ret["multipurpose_rate"]
                if rate is None:
                    missing.append(loan["loan_type"])
                    continue
                parts.append(self.simulate(float(loan["outstanding_balance"]),
                                           int(ret["term_months"] or loan["remaining_months"]), horizon, rate=float(rate)))
            if parts:
                upfront = float(ret["upfront_fee"] or 0) - float(ret["cashback"] or 0)
                r = self._result("RETENTION", "Retention", ret["current_bank_code"], "RETENTION", parts,
                                 upfront, not missing,
                                 ("ขาดอัตรา " + ", ".join(missing)) if missing else "ข้อเสนอจากธนาคารเดิม")
                r.upfront_detail = {"retention_fee": float(ret["upfront_fee"] or 0), "cash": float(ret["cashback"] or 0),
                                    "net": upfront}
                if ret["home_rate"] is not None:
                    r.avg_rate_3y = r.rate_month_37 = float(ret["home_rate"])
                if horizon > 36:   # memo 3 Dec 2026: the offer is entered as one rate for the whole comparison
                    r.warnings.append(f"คิดอัตรา Retention คงที่ตลอด {horizon} เดือน ข้อเสนอ Retention มักกำหนดอัตราไว้ "
                                      "ประมาณ 3 ปี อัตราหลังเดือนที่ 36 อาจสูงขึ้น ต้องถามธนาคารเดิม")
                results.append(r)

        # REFINANCE packages: eligibility is decided in SQL, then combined per bank
        def by_bank(rows):
            out = {}
            for row in rows:
                out.setdefault(row["bank_code"], []).append(row)
            return out
        no_mrta = inputs.exclude_mrta_required
        refi_by_bank = by_bank(self.candidate_packages("REFINANCE", home_amt, secured_total, borrower, term, today,
                                                       no_mrta))
        hfc_by_bank = by_bank(self.candidate_packages("HOME_FOR_CASH", multi_amt, secured_total, borrower, term, today,
                                                      no_mrta)) if multi else {}
        # Issue #5 / P1 (option A): a refinance package whose ALLOWED_LOAN_TYPE rule includes MULTIPURPOSE_LOAN
        # can carry both debts as ONE loan (e.g. KBank: "วงเงินรีไฟแนนซ์ครอบคลุมสินเชื่อบ้านและอุปโภคบริโภคคงเหลือ").
        # Its amount limits are checked again on the combined amount.
        combined_by_code = {row["package_code"]: row for row in
                            self.candidate_packages("REFINANCE", secured_total, secured_total, borrower, term, today,
                                                    no_mrta)
                            if row["takes_multipurpose"]} if multi else {}

        # Packages that say nothing about the maximum age at the end of the term (R1): kept, but flagged.
        age_unknown = {r[0] for r in self.db.query("""
            SELECT p.package_code FROM refinance_packages p
            WHERE p.maximum_borrower_age_at_end IS NULL
              AND NOT EXISTS (SELECT 1 FROM package_eligibility_rules r WHERE r.package_code = p.package_code
                              AND r.rule_type = 'MAXIMUM_AGE_AT_END' AND r.active_status = 1)""")}
        unchecked = self.unchecked_rules()
        current_bank = home["current_bank_code"]
        rejected: list[tuple[str, str, str]] = []   # (bank, package code, reason), one line per package (R4)
        failed_hfc = {}
        for bank, hfcs in hfc_by_bank.items():
            for hfc in hfcs:
                if hfc["reasons"]:
                    failed_hfc[hfc["package_code"]] = hfc["reasons"]
                    if bank != current_bank:
                        rejected.append((bank, hfc["package_code"], f"สินเชื่ออเนกประสงค์: {hfc['reasons']}"))
        for bank, refi_list in refi_by_bank.items():
            if bank == current_bank:   # P3: moving within the same bank is a retention, not a refinance
                rejected.extend((bank, refi["package_code"], "เป็นธนาคารเดิมของผู้กู้ (เปรียบเทียบด้วย Retention แทน)")
                                for refi in refi_list)
                continue
            ok_hfc = [h for h in hfc_by_bank.get(bank, []) if h["package_code"] not in failed_hfc] if multi else [None]
            for refi in refi_list:
                combined = combined_by_code.get(refi["package_code"])
                if combined is not None:
                    if combined["reasons"]:
                        if refi["reasons"] or not ok_hfc:   # no other way for this package: report why
                            rejected.append((bank, refi["package_code"],
                                             f"รวมหนี้ในวงเงินเดียว {secured_total:,.0f} บาท: {combined['reasons']}"))
                            continue
                    else:
                        self._add_combined(results, rejected, combined, bank, home_amt, multi_amt, borrower,
                                           inputs, term, horizon, age_unknown, unchecked)
                        if refi["reasons"] or not ok_hfc:
                            continue
                if refi["reasons"]:   # the package's own reasons first, so the user sees the real cause
                    rejected.append((bank, refi["package_code"], f"สินเชื่อบ้าน: {refi['reasons']}"))
                    continue
                if multi and not ok_hfc:
                    rejected.append((bank, refi["package_code"],
                                     "แพ็กเกจนี้ไม่รับรวมหนี้อเนกประสงค์ในวงเงินเดียว และ"
                                     + ("ธนาคารนี้ไม่มีแพ็กเกจที่ใช้ย้ายหนี้อเนกประสงค์ได้" if not hfc_by_bank.get(bank)
                                        else "แพ็กเกจย้ายหนี้อเนกประสงค์ของธนาคารนี้ไม่ผ่านเงื่อนไขทั้งหมด")))
                    continue
                for hfc in ok_hfc:
                    packages, amounts = [refi], [home_amt]
                    if hfc is not None:
                        packages.append(hfc)
                        amounts.append(multi_amt)
                    codes = " + ".join(p["package_code"] for p in packages)
                    try:
                        parts = [self.simulate(home_amt, term, horizon, pkg=refi["package_code"], loan_type="HOME_LOAN",
                                               low=self.low_payment(refi))]
                        if hfc is not None:
                            lt = next((t for t in ("MULTIPURPOSE_LOAN", "TOP_UP_LOAN")
                                       if (hfc["package_code"], t) in self.rate_cache), None)
                            if lt is None:
                                raise ValueError(f"{hfc['package_code']}: ไม่มีอัตราสินเชื่ออเนกประสงค์")
                            parts.append(self.simulate(multi_amt, term, horizon, pkg=hfc["package_code"], loan_type=lt))
                    except ValueError as exc:
                        rejected.append((bank, codes, str(exc)))
                        continue
                    upfront, warns, detail = self.upfront_cost(packages, amounts, borrower, inputs, with_detail=True)
                    warns += [f"{p['package_code']}: ไม่มีข้อมูลอายุสูงสุดเมื่อครบสัญญา ต้องตรวจสอบกับธนาคาร"
                              for p in packages if p["package_code"] in age_unknown]
                    warns += [unchecked[p["package_code"]] for p in packages if p["package_code"] in unchecked]
                    low_warn, after_pay = self.low_payment_warning(refi, home_amt, term, horizon)
                    if low_warn:
                        warns.append(low_warn)
                    if after_pay is not None and hfc is not None:   # the multipurpose part keeps its own payment
                        n = self.low_payment(refi)[1] + 1
                        after_pay += self.simulate(multi_amt, term, n, pkg=hfc["package_code"], loan_type=lt)[0][-1]["payment"]
                    names = " + ".join(p["package_name"] for p in packages)
                    r = self._result(codes, names, bank, "REFINANCE", parts, upfront, True, "ผ่านเงื่อนไข", warns)
                    r.upfront_detail = detail
                    rates = [self.rate(refi["package_code"], "HOME_LOAN", m) for m in range(1, 37)]
                    r.avg_rate_3y = sum(rates) / len(rates)
                    r.rate_month_37 = self.rate(refi["package_code"], "HOME_LOAN", 37)
                    r.mrta_required = any(p["mrta_required"] for p in packages)
                    if after_pay is not None:
                        r.low_months, r.after_low_payment = self.low_payment(refi)[1], after_pay
                    elif horizon < term:
                        specs = [(home_amt, refi["package_code"], "HOME_LOAN", self.low_payment(refi))]
                        if hfc is not None:
                            specs.append((multi_amt, hfc["package_code"], lt, None))
                        r.next_payment = self.next_payment(specs, term, horizon)
                    results.append(r)

        # Team decision 4 Dec 2026: the DSR is no longer used (no ceiling, no DSR warning). The payment the borrower
        # says they can afford is the only check, and it only warns: within the comparison period, and for the payment
        # after it (memo 3 Dec 2026) or after a low-payment period (P11) when that later payment is higher still,
        # because the comparison period does not show it.
        maxpay = float(borrower["maximum_affordable_payment"] or 0)
        for r in results:
            if not maxpay:
                continue
            if r.max_payment > maxpay:
                r.warnings.append(f"ค่างวดสูงสุดในช่วงวิเคราะห์ {r.max_payment:,.0f} เกินที่รับได้ {maxpay:,.0f}")
            if r.scenario != "REFINANCE" or not r.eligible:
                continue
            if r.after_low_payment and r.after_low_payment > max(maxpay, r.max_payment):
                r.warnings.append(f"ค่างวดหลังหมดช่วงผ่อนต่ำ (เดือนที่ {r.low_months + 1}) ประมาณ "
                                  f"{r.after_low_payment:,.0f} เกินที่รับได้ {maxpay:,.0f}")
            elif r.next_payment and r.next_payment > max(maxpay, r.max_payment):
                r.warnings.append(f"ค่างวดเดือนที่ {horizon + 1} (หลังช่วงเปรียบเทียบ) ประมาณ {r.next_payment:,.0f} "
                                  f"เกินที่รับได้ {maxpay:,.0f}")
        self._mrta_break_even(results, inputs)
        eligible = sorted((r for r in results if r.eligible), key=lambda r: r.cost)
        for i, r in enumerate(eligible, 1):
            r.rank = i
            # memo 3 Dec 2026: an option that costs more than the current contract over the period is not worth it, so it
            # has no break-even month even if its running burden dips below the current contract for a while
            r.be = (None if r.scenario == "CURRENT" or r.cost >= current.cost
                    else self.break_even(r, current))
        results.sort(key=lambda r: (not r.eligible, r.rank or 10**6))
        self.last_rejected = rejected
        run_id = self.save(borrower_id, inputs, results) if persist else None
        best = eligible[0] if eligible else None
        log_event("ANALYSIS", f"borrower {borrower_id} run {run_id}: {len(eligible)} eligible, {len(rejected)} rejected; "
                              f"best {best.code if best else '-'} cost {best.cost if best else 0:,.0f}")
        return run_id, results

    def _add_combined(self, results, rejected, pkg, bank, home_amt, multi_amt, borrower, inputs, term, horizon,
                      age_unknown, unchecked=None) -> None:
        """One refinance loan that pays off the home loan and the multipurpose loan together (option A of Issue #5).
        The whole amount runs on the package's HOME_LOAN rate tiers, and the mortgage fee, stamp duty, MRTA and
        promotions are counted on the combined amount."""
        code, total = pkg["package_code"], home_amt + multi_amt
        try:
            parts = [self.simulate(total, term, horizon, pkg=code, loan_type="HOME_LOAN", low=self.low_payment(pkg))]
        except ValueError as exc:
            rejected.append((bank, code, str(exc)))
            return
        upfront, warns, detail = self.upfront_cost([pkg], [total], borrower, inputs, with_detail=True)
        warns.append(f"รวมหนี้บ้าน {home_amt:,.0f} และหนี้อเนกประสงค์ {multi_amt:,.0f} เป็นวงเงินรีไฟแนนซ์เดียว "
                     f"{total:,.0f} บาท (rule ALLOWED_LOAN_TYPE รับ MULTIPURPOSE_LOAN) ใช้อัตราสินเชื่อบ้านทั้งก้อน")
        if code in age_unknown:
            warns.append(f"{code}: ไม่มีข้อมูลอายุสูงสุดเมื่อครบสัญญา ต้องตรวจสอบกับธนาคาร")
        if unchecked and code in unchecked:
            warns.append(unchecked[code])
        low_warn, after_pay = self.low_payment_warning(pkg, total, term, horizon)
        if low_warn:
            warns.append(low_warn)
        r = self._result(code, f"{pkg['package_name']} (รวมหนี้อเนกประสงค์ในวงเงินเดียว)", bank, "REFINANCE",
                         parts, upfront, True, "ผ่านเงื่อนไข (รวมหนี้อเนกประสงค์ในวงเงินเดียว)", warns)
        r.upfront_detail = detail
        rates = [self.rate(code, "HOME_LOAN", m) for m in range(1, 37)]
        r.avg_rate_3y = sum(rates) / len(rates)
        r.rate_month_37 = self.rate(code, "HOME_LOAN", 37)
        r.mrta_required = bool(pkg["mrta_required"])
        if after_pay is not None:
            r.low_months, r.after_low_payment = self.low_payment(pkg)[1], after_pay
        elif horizon < term:
            r.next_payment = self.next_payment([(total, code, "HOME_LOAN", self.low_payment(pkg))], term, horizon)
        results.append(r)

    @staticmethod
    def _mrta_break_even(results, inputs: CostInputs) -> None:
        """For options that require MRTA when no premium was entered, show the highest premium that still pays off
        against the cheapest option that does not require MRTA (action from the MRTA insight)."""
        if inputs.mrta_premium_baht > 0:
            return
        no_mrta = [r.cost for r in results if r.eligible and r.scenario == "REFINANCE" and not r.mrta_required]
        if not no_mrta:
            return
        best = min(no_mrta)
        for r in results:
            if r.eligible and r.mrta_required:
                limit = best - r.cost
                r.warnings = [w for w in r.warnings
                              if w != MRTA_PREMIUM_MISSING and not w.startswith(MRTA_BREAK_EVEN_PREFIX)]
                r.warnings.append(f"{MRTA_BREAK_EVEN_PREFIX} คุ้มกว่าแพ็กเกจไม่ทำ MRTA ที่ดีที่สุดเมื่อค่าเบี้ยไม่เกิน {limit:,.0f} บาท"
                                  if limit > 0 else f"{MRTA_BREAK_EVEN_PREFIX} แพงกว่าแพ็กเกจไม่ทำ MRTA ที่ดีที่สุดแม้ไม่คิดค่าเบี้ย")

    def save(self, borrower_id, inputs: CostInputs, results) -> int:
        c = self.db.conn
        c.begin()   # the run and its results are saved together
        try:
            run_id = c.execute(
                "INSERT INTO analysis_runs (borrower_id, comparison_months, new_term_months, mortgage_fee_percent, "
                "stamp_duty_percent, appraisal_fee_baht, mrta_premium_baht, exclude_mrta_required, dsr_limit_percent) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (borrower_id, inputs.comparison_months, inputs.new_term_months, inputs.mortgage_fee_percent,
                 inputs.stamp_duty_percent, inputs.appraisal_fee_baht, inputs.mrta_premium_baht,
                 int(bool(inputs.exclude_mrta_required)), DSR_COLUMN_NOT_USED)).lastrowid
            c.executemany(
                "INSERT INTO analysis_results (analysis_id, option_code, option_name, bank_code, scenario_type, "
                "first_monthly_payment, max_monthly_payment, interest_cost, upfront_cost, ending_balance, economic_cost, "
                "break_even_month, eligible, reason, rank_number, practical_recommendation) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(run_id, r.code, r.name, r.bank, r.scenario, r.first_payment, r.max_payment, r.interest, r.upfront,
                  r.ending, r.cost, r.be, int(r.eligible), r.reason, r.rank or None, "; ".join(r.warnings) or None)
                 for r in results])
            c.commit()
        except Exception:
            c.rollback()
            raise
        return run_id
