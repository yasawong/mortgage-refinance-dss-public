"""Data analytics: insights computed with SQL on the package database.

Every number shown in an insight comes from the SQL in this file (views
v_monthly_rates and v_package_profile are defined in database.py). Python only
formats the results into findings and a prioritized action plan.

Statistics used: count, mean, median, standard deviation, min/max, percentage
and Pearson correlation, all computed in SQL. Python only converts percentage
points into baht per 1 million (x / 100 * 1,000,000) for the action plan.
"""
from __future__ import annotations

from dataclasses import dataclass, field

LOAN_FOR_IMPACT = 1_000_000  # impact figures are expressed per 1 million baht of loan


@dataclass
class Insight:
    key: str
    title: str
    question: str
    sql: str
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    chart_labels: list[str] = field(default_factory=list)
    chart_values: list[float] = field(default_factory=list)
    chart_title: str = ""
    stats: list[tuple[str, str]] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)   # {priority, action, impact_baht, basis}
    limitations: list[str] = field(default_factory=list)


def _run(db, sql, params=()):
    cur = db.conn.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return cols, [tuple(r) for r in cur.fetchall()]


def _one(db, sql, params=()):
    return db.conn.execute(sql, params).fetchone()


def package_names(db, codes: list[str]) -> list[str]:
    """Real package names for chart labels, in the order of `codes` (code kept if a package has no name)."""
    names = {r[0]: r[1] for r in db.query("SELECT package_code, package_name FROM refinance_packages")}
    return [names.get(code) or code for code in codes]


def _fmt(x, digits=2):
    if x is None:
        return "-"
    x = round(x, digits) + 0.0   # avoid printing -0.00
    return f"{x:,.{digits}f}"


# ---------------------------------------------------------------------------
# Insight 1: rate jump after the 3-year promotion
# ---------------------------------------------------------------------------
SQL_RATE_SHOCK = """
SELECT bank_code                                  AS bank,
       COUNT(*)                                   AS packages,
       ROUND(AVG(avg_rate_3y), 3)                 AS avg_rate_3y,
       ROUND(AVG(rate_month_37), 3)               AS avg_rate_month_37,
       ROUND(AVG(rate_month_37 - avg_rate_3y), 3) AS avg_jump_pp,
       ROUND(MAX(rate_month_37 - avg_rate_3y), 3) AS max_jump_pp
FROM v_package_profile
WHERE loan_category = 'REFINANCE' AND loan_type = 'HOME_LOAN'
GROUP BY bank_code
ORDER BY avg_jump_pp DESC, bank;
"""

SQL_RATE_SHOCK_STATS = """
WITH j AS (SELECT rate_month_37 - avg_rate_3y AS jump FROM v_package_profile
           WHERE loan_category = 'REFINANCE' AND loan_type = 'HOME_LOAN'),
o AS (SELECT jump, ROW_NUMBER() OVER (ORDER BY jump) AS rn, COUNT(*) OVER () AS n FROM j)
SELECT COUNT(*), AVG(jump),
       sqrt(AVG(jump * jump) - AVG(jump) * AVG(jump)) * sqrt(COUNT(*) * 1.0 / (COUNT(*) - 1)),
       MIN(jump), MAX(jump),
       100.0 * SUM(jump >= 2) / COUNT(*),
       (SELECT AVG(jump) FROM o WHERE rn IN ((n + 1) DIV 2, (n + 2) DIV 2))
FROM j;
"""

SQL_CLAWBACK_LOCK = """
-- one row per package (a package with several promotions is counted once), and only the free mortgage
-- registration promotion that the finding talks about
SELECT COUNT(*),
       ROUND(AVG(pp.avg_rate_y4_5), 3),
       (SELECT ROUND(AVG(avg_rate_3y), 3) FROM v_package_profile
        WHERE loan_category = 'REFINANCE' AND loan_type = 'HOME_LOAN')
FROM v_package_profile pp
WHERE pp.loan_type = 'HOME_LOAN'
  AND pp.package_code IN (SELECT package_code FROM package_promotions
                          WHERE active_status = 1 AND promotion_type = 'FREE_MORTGAGE_REGISTRATION'
                            AND clawback_months > 36);
"""

# Issue #22 (option B): the bank with the highest and the lowest average rate in month 37, after the promotion
SQL_POST_PROMO_RANGE = """
WITH b AS (SELECT bank_code, AVG(rate_month_37) AS rate_37 FROM v_package_profile
           WHERE loan_category = 'REFINANCE' AND loan_type = 'HOME_LOAN' GROUP BY bank_code)
SELECT (SELECT bank_code FROM b ORDER BY rate_37 DESC, bank_code LIMIT 1), MAX(rate_37),
       (SELECT bank_code FROM b ORDER BY rate_37, bank_code LIMIT 1), MIN(rate_37)
FROM b;
"""

NO_DATA = "ยังไม่มีข้อมูลแพ็กเกจในฐานข้อมูล: นำเข้าไฟล์ Excel ของธนาคารก่อน (python main.py --import หรือปุ่มนำเข้าบนหน้าจอ)"


def _no_data(ins: Insight, why: str = NO_DATA) -> Insight:
    """An empty database gives empty rows: say so instead of failing with IndexError on rows[0]."""
    ins.findings = [why]
    return ins


def insight_rate_shock(db) -> Insight:
    ins = Insight("rate_shock", "ดอกเบี้ยกระโดดหลังหมดช่วงโปรโมชั่น 3 ปี",
                  "อัตราเดือนที่ 37 (หลังหมดโปรโมชั่น 3 ปี) สูงกว่าค่าเฉลี่ยที่จ่ายในช่วง 3 ปีแรกเท่าไร "
                  "และธนาคารใดเพิ่มมากที่สุด", SQL_RATE_SHOCK)
    ins.columns, ins.rows = _run(db, SQL_RATE_SHOCK)
    if not ins.rows:
        return _no_data(ins)
    ins.chart_title = "อัตราที่เพิ่มขึ้นเฉลี่ยในเดือนที่ 37 เทียบกับค่าเฉลี่ย 3 ปีแรก (จุดเปอร์เซ็นต์)"
    ins.chart_labels = [r[0] for r in ins.rows]
    ins.chart_values = [r[4] for r in ins.rows]
    n, mean, sd, lo, hi, pct2, median = _one(db, SQL_RATE_SHOCK_STATS)
    locked, rate_y45, market_3y = _one(db, SQL_CLAWBACK_LOCK)
    ins.stats = [("จำนวนแพ็กเกจรีไฟแนนซ์", f"{n}"), ("ค่าเฉลี่ยการกระโดด (เดือนที่ 37 ลบค่าเฉลี่ย 3 ปีแรก)", f"{_fmt(mean, 3)} pp"),
                 ("มัธยฐาน", f"{_fmt(median, 3)} pp"), ("ส่วนเบี่ยงเบนมาตรฐาน", f"{_fmt(sd, 3)} pp"),
                 ("ต่ำสุด / สูงสุด", f"{_fmt(lo, 3)} / {_fmt(hi, 3)} pp"),
                 ("สัดส่วนที่กระโดด ≥ 2 pp", f"{_fmt(pct2, 1)}%")]
    top, low = ins.rows[0], ins.rows[-1]
    high_bank, high_37, low_bank, low_37 = _one(db, SQL_POST_PROMO_RANGE)
    impact = (mean or 0) / 100 * LOAN_FOR_IMPACT
    ins.findings = [
        f"อัตราเดือนที่ 37 สูงกว่าค่าเฉลี่ย 3 ปีแรกเฉลี่ย {_fmt(mean, 2)} จุดเปอร์เซ็นต์ (มัธยฐาน {_fmt(median, 2)}) "
        f"และ {_fmt(pct2, 0)}% ของแพ็กเกจสูงกว่าอย่างน้อย 2 จุด",
        f"{top[0]} เพิ่มมากที่สุด เฉลี่ย {_fmt(top[4], 2)} จุด ส่วน {low[0]} เพิ่มน้อยที่สุด {_fmt(low[4], 2)} จุด",
        f"วงเงิน 1 ล้านบาทจะจ่ายดอกเบี้ยหลังหมดโปรโมชั่นมากกว่าช่วง 3 ปีแรกประมาณ {_fmt(impact, 0)} บาทต่อปี",
        f"อัตราเดือนที่ 37 เฉลี่ยรายธนาคารสูงสุดที่ {high_bank} {_fmt(high_37, 2)}% ต่ำสุดที่ {low_bank} {_fmt(low_37, 2)}% "
        "ธนาคารที่กระโดดน้อยไม่จำเป็นต้องมีอัตราหลังโปรโมชั่นต่ำ",
    ]
    if locked:
        ins.findings.append(
            f"มี {locked} แพ็กเกจที่ให้ฟรีค่าจดจำนองแต่มีเงื่อนไขเรียกคืน (clawback) เกิน 36 เดือน "
            f"ผู้กู้จึงย้ายออกในเดือนที่ 37 ไม่ได้โดยไม่เสียค่าปรับ ช่วงปีที่ 4-5 แพ็กเกจกลุ่มนี้มีอัตราเฉลี่ย "
            f"{_fmt(rate_y45, 2)}% เทียบกับค่าเฉลี่ย 3 ปีแรกของตลาด {_fmt(market_3y, 2)}%")
    ins.actions = [
        {"priority": 1, "impact_baht": impact,
         "action": "ตั้งเตือนในระบบเมื่อสัญญาถึงเดือนที่ 33 ให้ผู้กู้ขอข้อเสนอ Retention และเทียบแพ็กเกจรีไฟแนนซ์ใหม่ก่อนเดือนที่ 37",
         "basis": f"อัตราเดือนที่ 37 สูงกว่าค่าเฉลี่ย 3 ปีแรกเฉลี่ย {_fmt(mean, 2)} pp"},
        {"priority": 2, "impact_baht": ((high_37 or 0) - (low_37 or 0)) / 100 * LOAN_FOR_IMPACT,
         "action": f"ผู้กู้ที่ตั้งใจถือสัญญาเกิน 3 ปี ให้จัดอันดับด้วยอัตราหลังโปรโมชั่น และเลือกธนาคารที่อัตราหลังโปรโมชั่นต่ำ เช่น {low_bank}",
         "basis": f"อัตราเดือนที่ 37 เฉลี่ย {high_bank} {_fmt(high_37, 2)}% เทียบกับ {low_bank} {_fmt(low_37, 2)}%"},
    ]
    if locked:
        ins.actions.append({
            "priority": 3, "impact_baht": ((rate_y45 or 0) - (market_3y or 0)) / 100 * LOAN_FOR_IMPACT,
            "action": "ก่อนรับโปรโมชั่นฟรีค่าจดจำนอง ให้ตรวจระยะ clawback ถ้าเกิน 36 เดือน ให้นำดอกเบี้ยช่วงปีที่ 4-5 มารวมในการเปรียบเทียบ",
            "basis": f"{locked} แพ็กเกจมี clawback เกิน 36 เดือน"})
    ins.limitations = ["ใช้อัตราที่ธนาคารประกาศ ณ วันเก็บข้อมูล อัตราอ้างอิง (MRR/MLR) อาจเปลี่ยนในอนาคต",
                       "ผลกระทบต่อปีคำนวณแบบประมาณจากยอดหนี้ 1 ล้านบาท ไม่ได้หักเงินต้นที่ผ่อนไปแล้ว",
                       "ผลกระทบของ clawback ยังไม่หักค่าใช้จ่ายของการรีไฟแนนซ์ครั้งใหม่"]
    return ins


# ---------------------------------------------------------------------------
# Insight 2: a low 3-year average does not mean a low long-run rate
# ---------------------------------------------------------------------------
SQL_TEASER_VS_LONGRUN = """
WITH ranked AS (
    SELECT package_code, bank_code, ROUND(avg_rate_3y, 3) AS avg_rate_3y,
           ROUND(rate_month_37, 3) AS rate_month_37, eir_percent,
           RANK() OVER (ORDER BY ROUND(avg_rate_3y, 6))   AS rank_3y,       -- rounding: equal rates tie even with float noise
           RANK() OVER (ORDER BY ROUND(rate_month_37, 6)) AS rank_after_promo
    FROM v_package_profile
    WHERE loan_category = 'REFINANCE' AND loan_type = 'HOME_LOAN')
SELECT package_code, bank_code, avg_rate_3y, rate_month_37, eir_percent, rank_3y, rank_after_promo
FROM ranked
ORDER BY rank_3y, package_code
LIMIT 10;
"""

SQL_TEASER_SUMMARY = """
WITH ranked AS (
    SELECT package_code, rate_month_37,
           RANK() OVER (ORDER BY ROUND(avg_rate_3y, 6))   AS rank_3y,       -- rounding: equal rates tie even with float noise
           RANK() OVER (ORDER BY ROUND(rate_month_37, 6)) AS rank_after_promo,
           COUNT(*) OVER ()                     AS n
    FROM v_package_profile
    WHERE loan_category = 'REFINANCE' AND loan_type = 'HOME_LOAN'),
top10 AS (SELECT * FROM ranked ORDER BY rank_3y, package_code LIMIT 10)
SELECT SUM(rank_after_promo > n / 2.0)                                    AS top10_in_costlier_half,
       COUNT(*)                                                           AS top10_count,
       (SELECT rate_month_37 FROM top10 ORDER BY rank_3y, package_code LIMIT 1)
         - (SELECT MIN(rate_month_37) FROM ranked)                        AS rank1_gap_after_promo
FROM top10;
"""

SQL_CORRELATION = """
WITH s AS (SELECT avg_rate_3y AS x, rate_month_37 AS y, eir_percent AS z
           FROM v_package_profile WHERE loan_category = 'REFINANCE' AND loan_type = 'HOME_LOAN')
SELECT COUNT(*),
       (AVG(x * y) - AVG(x) * AVG(y)) / (sqrt(AVG(x * x) - AVG(x) * AVG(x)) * sqrt(AVG(y * y) - AVG(y) * AVG(y))),
       (SELECT (AVG(x * z) - AVG(x) * AVG(z)) / (sqrt(AVG(x * x) - AVG(x) * AVG(x)) * sqrt(AVG(z * z) - AVG(z) * AVG(z)))
        FROM s WHERE z IS NOT NULL),
       MIN(y)
FROM s;
"""


def insight_teaser_vs_longrun(db) -> Insight:
    ins = Insight("teaser", "ดอกเบี้ย 3 ปีแรกต่ำ ไม่ได้แปลว่าต้นทุนระยะยาวต่ำ",
                  "แพ็กเกจที่ค่าเฉลี่ย 3 ปีแรกต่ำ มีอัตราหลังโปรโมชั่นต่ำด้วยหรือไม่", SQL_TEASER_VS_LONGRUN)
    ins.columns, ins.rows = _run(db, SQL_TEASER_VS_LONGRUN)
    if not ins.rows:
        return _no_data(ins)
    n, r_after, r_eir, best_after = _one(db, SQL_CORRELATION)
    ins.chart_title = "10 แพ็กเกจที่ค่าเฉลี่ย 3 ปีต่ำที่สุด: อันดับอัตราหลังโปรโมชั่น (ยิ่งสูงยิ่งแย่)"
    ins.chart_labels = package_names(db, [r[0] for r in ins.rows])   # the bank's own package names on the x-axis
    ins.chart_values = [r[6] for r in ins.rows]
    worse, top_n, gap = _one(db, SQL_TEASER_SUMMARY)
    ins.stats = [("จำนวนแพ็กเกจ", f"{n}"),
                 ("Pearson r (เฉลี่ย 3 ปี กับ อัตราเดือนที่ 37)", _fmt(r_after, 3)),
                 ("Pearson r (เฉลี่ย 3 ปี กับ EIR)", _fmt(r_eir, 3)),
                 ("แพ็กเกจใน 10 อันดับแรกที่อัตราหลังโปรอยู่ครึ่งล่าง", f"{worse} จาก {top_n}")]
    ins.findings = [
        f"ค่าเฉลี่ย 3 ปีแรกแทบไม่สัมพันธ์กับอัตราหลังโปรโมชั่น (r = {_fmt(r_after, 2)}) "
        f"แต่สัมพันธ์ปานกลางกับ EIR (r = {_fmt(r_eir, 2)}) เพราะ EIR รวมช่วงหลังโปรโมชั่นไว้แล้ว",
        f"ใน 10 แพ็กเกจที่ค่าเฉลี่ย 3 ปีต่ำที่สุด มี {worse} แพ็กเกจที่อัตราหลังโปรโมชั่นอยู่ในครึ่งที่แพงกว่าของตลาด",
        f"อันดับ 1 ตามค่าเฉลี่ย 3 ปี ({ins.rows[0][0]}) มีอัตราเดือนที่ 37 สูงกว่าอัตราหลังโปรที่ต่ำที่สุดในตลาด {_fmt(gap, 2)} จุด",
    ]
    ins.actions = [
        {"priority": 1, "impact_baht": gap / 100 * LOAN_FOR_IMPACT,
         "action": "ให้ Ranking Engine จัดอันดับด้วยต้นทุนตลอดระยะที่ผู้กู้ตั้งใจถือ ไม่ใช่ 3 ปีแรกเสมอ (ระบบทำแล้ว: ช่องเลือก \"ใช้ระยะที่ตั้งใจถือเป็นช่วงเปรียบเทียบ\")",
         "basis": f"r = {_fmt(r_after, 2)} ระหว่างค่าเฉลี่ย 3 ปีกับอัตราหลังโปร"},
        {"priority": 2, "impact_baht": None,
         "action": "แสดงอัตราเดือนที่ 37 คู่กับค่าเฉลี่ย 3 ปีในหน้าผลลัพธ์ทุกครั้ง เพื่อไม่ให้ผู้กู้ตัดสินจากโปรโมชั่นช่วงแรกอย่างเดียว (ระบบทำแล้ว: คอลัมน์อัตราเฉลี่ย 3 ปีและอัตราเดือนที่ 37)",
         "basis": f"{worse} ใน {top_n} แพ็กเกจแรกมีอัตราหลังโปรอยู่ครึ่งล่าง"},
    ]
    ins.limitations = ["EIR แต่ละธนาคารคำนวณด้วยสมมติฐานต่างกัน (วงเงินและระยะเวลา) จึงใช้เทียบแบบหยาบเท่านั้น"]
    return ins


# ---------------------------------------------------------------------------
# Insight 3: how much the MRTA (life insurance) option lowers the rate
# ---------------------------------------------------------------------------
SQL_MRTA = """
SELECT bank_code AS bank,
       SUM(mrta_required = 1)                                           AS with_mrta,
       SUM(mrta_required = 0)                                           AS without_mrta,
       ROUND(AVG(CASE WHEN mrta_required = 0 THEN avg_rate_3y END), 3)  AS avg_3y_no_mrta,
       ROUND(AVG(CASE WHEN mrta_required = 1 THEN avg_rate_3y END), 3)  AS avg_3y_mrta,
       ROUND(AVG(CASE WHEN mrta_required = 0 THEN avg_rate_3y END)
           - AVG(CASE WHEN mrta_required = 1 THEN avg_rate_3y END), 3)  AS discount_pp
FROM v_package_profile
WHERE loan_category = 'REFINANCE' AND loan_type = 'HOME_LOAN'
GROUP BY bank_code
HAVING with_mrta > 0 AND without_mrta > 0
ORDER BY discount_pp DESC, bank;
"""


def insight_mrta(db) -> Insight:
    ins = Insight("mrta", "ส่วนลดดอกเบี้ยเมื่อทำประกัน MRTA คุ้มกับค่าเบี้ยหรือไม่",
                  "ภายในธนาคารเดียวกัน แพ็กเกจที่บังคับทำ MRTA มีดอกเบี้ย 3 ปีแรกต่ำกว่าเท่าไร", SQL_MRTA)
    ins.columns, ins.rows = _run(db, SQL_MRTA)
    if not ins.rows:
        return _no_data(ins, NO_DATA + " (หรือยังไม่มีธนาคารที่มีทั้งแพ็กเกจทำและไม่ทำ MRTA)")
    ins.chart_title = "ส่วนลดดอกเบี้ยเฉลี่ย 3 ปีเมื่อทำ MRTA (จุดเปอร์เซ็นต์)"
    ins.chart_labels = [r[0] for r in ins.rows]
    ins.chart_values = [r[5] for r in ins.rows]
    stat = _one(db, f"""
        WITH d AS ({SQL_MRTA.rstrip().rstrip(';')})
        SELECT COUNT(*), AVG(discount_pp),
               sqrt(AVG(discount_pp * discount_pp) - AVG(discount_pp) * AVG(discount_pp)) * sqrt(COUNT(*) * 1.0 / (COUNT(*) - 1)),
               MIN(discount_pp), MAX(discount_pp) FROM d""")
    banks, mean, sd, lo, hi = stat
    saving_3y = (mean or 0) / 100 * LOAN_FOR_IMPACT * 3
    top = ins.rows[0]
    ins.stats = [("ธนาคารที่มีทั้งสองแบบ", f"{banks}"), ("ส่วนลดเฉลี่ย", f"{_fmt(mean, 3)} pp"),
                 ("ส่วนเบี่ยงเบนมาตรฐาน", f"{_fmt(sd, 3)} pp"), ("ต่ำสุด / สูงสุด", f"{_fmt(lo, 3)} / {_fmt(hi, 3)} pp")]
    ins.findings = [
        f"ใน {banks} ธนาคารที่มีทั้งแบบทำและไม่ทำ MRTA แพ็กเกจที่ทำ MRTA มีค่าเฉลี่ย 3 ปีต่ำกว่า {_fmt(mean, 2)} จุดโดยเฉลี่ย "
        f"(SD {_fmt(sd, 2)})",
        f"{top[0]} ให้ส่วนลดมากที่สุด {_fmt(top[5], 2)} จุด ส่วนธนาคารที่ให้น้อยที่สุดต่างเพียง {_fmt(lo, 2)} จุด",
        f"วงเงิน 1 ล้านบาท ส่วนลดเฉลี่ยประหยัดดอกเบี้ยได้ประมาณ {_fmt(saving_3y, 0)} บาทใน 3 ปี "
        "ทำ MRTA จึงคุ้มเมื่อค่าเบี้ยประกันต่ำกว่าจำนวนนี้",
    ]
    ins.actions = [
        {"priority": 1, "impact_baht": saving_3y / 3,
         "action": f"แสดงค่าเบี้ย MRTA สูงสุดที่ยังคุ้มสำหรับแพ็กเกจที่ต้องทำประกัน (โดยเฉลี่ยไม่ควรเกิน {_fmt(saving_3y, 0)} บาทต่อวงเงิน 1 ล้านบาทใน 3 ปี) (ระบบทำแล้ว: คำเตือนในผลการวิเคราะห์บอกค่าเบี้ยสูงสุดที่คุ้มของแต่ละแพ็กเกจ)",
         "basis": f"ส่วนลดเฉลี่ย {_fmt(mean, 2)} pp"},
        {"priority": 2, "impact_baht": (top[5] or 0) / 100 * LOAN_FOR_IMPACT,
         "action": f"ผู้กู้ที่ต้องการประกันชีวิตอยู่แล้ว ให้เริ่มเทียบจากธนาคารที่ให้ส่วนลด MRTA สูง เช่น {top[0]}",
         "basis": f"{top[0]} ส่วนลด {_fmt(top[5], 2)} pp"},
    ]
    ins.limitations = ["เทียบค่าเฉลี่ยรายธนาคาร ไม่ได้จับคู่แพ็กเกจที่เงื่อนไขอื่นเหมือนกันทุกข้อ",
                       "ไม่มีข้อมูลค่าเบี้ย MRTA จริงในฐานข้อมูล จึงแสดงเป็นจุดคุ้มทุนแทน"]
    return ins


# ---------------------------------------------------------------------------
# Insight 4: should a borrower with less than 1 million baht refinance?
# ---------------------------------------------------------------------------
SQL_LOAN_SIZE = """
WITH bands (band, amount) AS (
         SELECT '0.5 ล้าน', 500000 UNION ALL SELECT '0.8 ล้าน', 800000 UNION ALL SELECT '1 ล้าน', 1000000
         UNION ALL SELECT '2 ล้าน', 2000000 UNION ALL SELECT '3 ล้าน', 3000000 UNION ALL SELECT '5 ล้าน', 5000000),
     market AS (SELECT AVG(rate_month_37) AS post_promo_rate FROM v_package_profile
                WHERE loan_category = 'REFINANCE' AND loan_type = 'HOME_LOAN'),
     fee AS (SELECT AVG(promotion_value) AS appraisal_fee FROM package_promotions
             WHERE promotion_type = 'FREE_APPRAISAL' AND calculation_method = 'FIXED_AMOUNT'
               AND active_status = 1 AND promotion_value > 0),   -- same basis as the default fee (Issue #8)
     eligible AS (
         SELECT b.band, b.amount, pp.bank_code, pp.avg_rate_3y
         FROM bands b
         JOIN v_package_profile pp
           ON pp.loan_category = 'REFINANCE' AND pp.loan_type = 'HOME_LOAN'
          AND b.amount >= COALESCE(pp.min_loan, 0) AND b.amount <= COALESCE(pp.max_loan, 1e18))
SELECT e.band,
       COUNT(*)                              AS packages,
       COUNT(DISTINCT e.bank_code)           AS banks,
       ROUND(MIN(e.avg_rate_3y), 3)          AS best_avg_3y,
       ROUND(AVG(e.avg_rate_3y), 3)          AS mean_avg_3y,
       ROUND(LEAST(e.amount * 0.01, 200000) + LEAST(e.amount * 0.0005, 10000) + fee.appraisal_fee, 0) AS upfront_baht,
       ROUND((LEAST(e.amount * 0.01, 200000) + LEAST(e.amount * 0.0005, 10000) + fee.appraisal_fee)
             / (e.amount * (market.post_promo_rate - AVG(e.avg_rate_3y)) / 100 / 12), 1) AS break_even_months
FROM eligible e CROSS JOIN market CROSS JOIN fee
GROUP BY e.band, e.amount, market.post_promo_rate, fee.appraisal_fee   -- market and fee have one row each
ORDER BY e.amount;
"""


def insight_loan_size(db) -> Insight:
    ins = Insight("loan_size", "ผู้กู้ที่มียอดหนี้ต่ำกว่า 1 ล้านบาทควรรีไฟแนนซ์หรือไม่",
                  "ยอดหนี้มีผลต่อจำนวนแพ็กเกจที่สมัครได้ อัตราดอกเบี้ย และระยะคืนทุนอย่างไร", SQL_LOAN_SIZE)
    ins.columns, ins.rows = _run(db, SQL_LOAN_SIZE)
    post, fee = _one(db, """SELECT (SELECT AVG(rate_month_37) FROM v_package_profile
                                    WHERE loan_category='REFINANCE' AND loan_type='HOME_LOAN'),
                                   (SELECT AVG(promotion_value) FROM package_promotions
                                    WHERE promotion_type='FREE_APPRAISAL' AND calculation_method='FIXED_AMOUNT'
                                      AND active_status = 1 AND promotion_value > 0)""")
    ins.chart_title = "ระยะคืนทุนโดยประมาณ (เดือน) เมื่อรีไฟแนนซ์จากอัตราหลังโปรโมชั่น"
    ins.chart_labels = [r[0] for r in ins.rows]
    ins.chart_values = [r[6] for r in ins.rows]
    small = [r for r in ins.rows if r[0] in ("0.5 ล้าน", "0.8 ล้าน")]
    big = [r for r in ins.rows if r[0] in ("2 ล้าน", "3 ล้าน")]
    if not (small and big):
        return _no_data(ins, NO_DATA + " (หรือยังไม่มีแพ็กเกจที่รับยอดหนี้ต่ำกว่า 1 ล้านและ 2-3 ล้านบาท)")
    s, b = small[0], big[-1]
    ins.stats = [("อัตราหลังโปรเฉลี่ยของตลาด (ใช้เป็นอัตราปัจจุบัน)", f"{_fmt(post, 3)}%"),
                 ("ค่าประเมินเฉลี่ยจากข้อมูลโปรโมชั่น", f"{_fmt(fee, 0)} บาท"),
                 (f"แพ็กเกจที่สมัครได้ {s[0]} / {b[0]}", f"{s[1]} / {b[1]}"),
                 (f"ระยะคืนทุน {s[0]} / {b[0]}", f"{_fmt(s[6], 1)} / {_fmt(b[6], 1)} เดือน")]
    ins.findings = [
        f"ยอดหนี้ {s[0]} บาทสมัครได้ {s[1]} แพ็กเกจ เทียบกับ {b[1]} แพ็กเกจที่ {b[0]} บาท "
        f"และค่าเฉลี่ย 3 ปีสูงกว่า {_fmt((s[4] or 0) - (b[4] or 0), 2)} จุด",
        f"ค่าใช้จ่ายคงที่ (ค่าประเมินประมาณ {_fmt(fee, 0)} บาท) ทำให้ระยะคืนทุนของยอด {s[0]} ยาว {_fmt(s[6], 1)} เดือน "
        f"เทียบกับ {_fmt(b[6], 1)} เดือนของยอด {b[0]}",
        "ถ้าผู้กู้ยังเหลืออายุสัญญามากกว่าระยะคืนทุน การรีไฟแนนซ์ยังคุ้ม แม้ยอดหนี้ต่ำกว่า 1 ล้านบาท",
    ]
    ins.actions = [
        {"priority": 1, "impact_baht": None,
         "action": f"ยอดหนี้ต่ำกว่า 1 ล้านบาท: ขอ Retention จากธนาคารเดิมก่อน (ไม่มีค่าจดจำนองและค่าประเมิน) และรีไฟแนนซ์เฉพาะเมื่อจะถือสัญญานานกว่า {_fmt(s[6], 0)} เดือน",
         "basis": f"ระยะคืนทุน {_fmt(s[6], 1)} เดือนที่ยอด {s[0]}"},
        {"priority": 2, "impact_baht": None,
         "action": "ยอดหนี้ต่ำให้เลือกแพ็กเกจที่ฟรีค่าประเมินและค่าจดจำนอง เพราะค่าใช้จ่ายคงที่มีผลต่อระยะคืนทุนมากกว่ายอดหนี้สูง",
         "basis": f"ค่าประเมินเฉลี่ย {_fmt(fee, 0)} บาท"},
    ]
    ins.limitations = ["สมมติว่าผู้กู้จ่ายอัตราหลังโปรเฉลี่ยของตลาดอยู่ และคิดเงินที่ประหยัดแบบประมาณ (ไม่หักเงินต้นที่ผ่อนไป)",
                       "ค่าจดจำนอง 1% (สูงสุด 200,000 บาท) และอากรแสตมป์ 0.05% (สูงสุด 10,000 บาท) ตามอัตราทางราชการ"]
    return ins


# ---------------------------------------------------------------------------
# Insight 5: how much a multipurpose (home-for-cash) loan costs on top
# ---------------------------------------------------------------------------
SQL_MULTIPURPOSE = """
WITH home AS (SELECT bank_code, AVG(avg_rate_3y) AS home_rate FROM v_package_profile
              WHERE loan_category = 'REFINANCE' AND loan_type = 'HOME_LOAN' GROUP BY bank_code),
     -- packages that take over an existing multipurpose loan: the ALLOWED_LOAN_TYPE rule (Issue #5, option A)
     takes AS (SELECT DISTINCT package_code FROM package_eligibility_rules
               WHERE rule_type = 'ALLOWED_LOAN_TYPE' AND active_status = 1
                 AND rule_value LIKE '%MULTIPURPOSE_LOAN%'),
     route AS (   -- the rate the multipurpose part pays: home rate when combined, the package's own rate when separate
         SELECT pp.bank_code,
                CASE WHEN pp.loan_category = 'REFINANCE' THEN 'COMBINED' ELSE 'SEPARATE' END AS route,
                pp.avg_rate_3y
         FROM v_package_profile pp
         JOIN takes t ON t.package_code = pp.package_code
         WHERE (pp.loan_category = 'REFINANCE' AND pp.loan_type = 'HOME_LOAN')
            OR (pp.loan_category <> 'REFINANCE' AND pp.loan_type = 'MULTIPURPOSE_LOAN'))
SELECT r.bank_code AS bank, r.route, COUNT(*) AS packages,
       ROUND(h.home_rate, 3)                    AS home_avg_3y,
       ROUND(AVG(r.avg_rate_3y), 3)             AS multipurpose_rate_3y,
       ROUND(AVG(r.avg_rate_3y) - h.home_rate, 3) AS premium_pp
FROM route r JOIN home h ON h.bank_code = r.bank_code
GROUP BY r.bank_code, r.route, h.home_rate
ORDER BY premium_pp, bank;
"""

SQL_MULTIPURPOSE_STATS = f"""
WITH d AS ({SQL_MULTIPURPOSE.strip().rstrip(';')})
SELECT COUNT(DISTINCT bank),
       AVG(CASE WHEN route = 'SEPARATE' THEN premium_pp END),
       MIN(CASE WHEN route = 'SEPARATE' THEN premium_pp END),
       MAX(CASE WHEN route = 'SEPARATE' THEN premium_pp END),
       (SELECT COUNT(DISTINCT bank_code) FROM v_package_profile WHERE loan_category = 'REFINANCE')
FROM d;
"""

ROUTE_NAMES = {"COMBINED": "รวมในวงเงินบ้าน", "SEPARATE": "แพ็กเกจอเนกประสงค์แยก"}


def insight_multipurpose(db) -> Insight:
    ins = Insight("multipurpose", "สินเชื่ออเนกประสงค์ทำให้ต้นทุนรีไฟแนนซ์สูงขึ้นเท่าไร",
                  "หนี้อเนกประสงค์เดิมย้ายไปธนาคารใหม่ได้ทางไหน และแต่ละทางแพงกว่าอัตราสินเชื่อบ้านเท่าไร",
                  SQL_MULTIPURPOSE)
    ins.columns, rows = _run(db, SQL_MULTIPURPOSE)
    ins.rows = [tuple(0.0 if v == 0 else v for v in r) for r in rows]   # show 0.0, not -0.0, for the combined route
    if not ins.rows:
        return _no_data(ins)
    ins.chart_title = "ส่วนต่างอัตราเฉลี่ย 3 ปีของส่วนอเนกประสงค์ เทียบสินเชื่อบ้านของธนาคารเดียวกัน (จุดเปอร์เซ็นต์)"
    ins.chart_labels = [f"{r[0]} ({ROUTE_NAMES[r[1]]})" for r in ins.rows]
    ins.chart_values = [r[5] for r in ins.rows]
    n_banks, mean_sep, lo_sep, hi_sep, total_banks = _one(db, SQL_MULTIPURPOSE_STATS)
    combined = [r for r in ins.rows if r[1] == "COMBINED"]
    separate = [r for r in ins.rows if r[1] == "SEPARATE"]      # sorted by premium, cheapest first
    loan = 500_000
    ins.stats = [("ธนาคารที่รับย้ายหนี้อเนกประสงค์เดิม", f"{n_banks} จาก {total_banks}"),
                 ("แพ็กเกจที่รวมหนี้ในวงเงินบ้านได้", f"{sum(r[2] for r in combined)}"),
                 ("ส่วนต่างเฉลี่ยของแพ็กเกจแยก", f"{_fmt(mean_sep, 3)} pp"),
                 ("ต่ำสุด / สูงสุด (แพ็กเกจแยก)", f"{_fmt(lo_sep, 3)} / {_fmt(hi_sep, 3)} pp")]
    ins.findings = []
    if combined:
        ins.findings.append(
            f"{', '.join(r[0] for r in combined)} รับรวมหนี้อเนกประสงค์เข้าวงเงินบ้าน "
            f"({sum(r[2] for r in combined)} แพ็กเกจ) ส่วนอเนกประสงค์จึงได้อัตราเท่าสินเชื่อบ้าน (ส่วนต่าง "
            f"{_fmt(combined[0][5], 2)} จุด)")
    if separate:
        # a separate package can be cheaper than the same bank's home rate (GHB สินเชื่อพร้อมใช้, Dec 2026): say which way
        def side(pp):
            return f"{'ถูกกว่า' if pp < 0 else 'แพงกว่า'} {_fmt(abs(pp), 2)} จุด"
        ins.findings.append(
            f"แพ็กเกจอเนกประสงค์แยก ({', '.join(r[0] for r in separate)}) เทียบกับสินเชื่อบ้านของธนาคารเดียวกัน: "
            + ", ".join(f"{r[0]} {side(r[5])} (หนี้ 500,000 บาท ดอกเบี้ย{'น้อยกว่า' if r[5] < 0 else 'มากกว่า'}"
                        f"ประมาณ {_fmt(abs(r[5]) / 100 * loan, 0)} บาทต่อปี)" for r in separate))
    few = n_banks * 2 <= total_banks
    ins.findings.append(
        f"{'มีเพียง' if few else 'มี'} {n_banks} จาก {total_banks} ธนาคารที่รับย้ายหนี้อเนกประสงค์เดิม "
        + ("ผู้กู้ที่มีหนี้อเนกประสงค์ค้างอยู่จึงมีทางเลือกรีไฟแนนซ์น้อยกว่าผู้กู้ที่มีแต่หนี้บ้าน" if few else
           "ผู้กู้ที่มีหนี้อเนกประสงค์ค้างอยู่ยังเลือกได้ไม่ครบทุกธนาคาร" if n_banks < total_banks else
           "ผู้กู้ที่มีหนี้อเนกประสงค์ค้างอยู่เลือกได้ทุกธนาคาร"))
    ins.actions = []
    if combined and separate and separate[0][5] > combined[0][5]:
        ins.actions.append({
            "priority": 1, "impact_baht": (separate[0][5] - combined[0][5]) / 100 * LOAN_FOR_IMPACT,
            "action": f"ผู้กู้ที่มีหนี้อเนกประสงค์ ให้ลองรวมหนี้เข้าวงเงินบ้านก่อน (เช่น {combined[0][0]}) ถ้าผ่านเงื่อนไขวงเงินและ LTV รวม "
                      "(ระบบทำแล้ว: ทางเลือกที่มีป้าย \"(รวมหนี้)\" ในผลวิเคราะห์)",
            "basis": f"รวมหนี้ได้อัตราบ้าน แพ็กเกจแยกที่ถูกที่สุด ({separate[0][0]}) ยังแพงกว่า {_fmt(separate[0][5], 2)} pp"})
    elif combined and separate:
        ins.actions.append({
            "priority": 1, "impact_baht": (combined[0][5] - separate[0][5]) / 100 * LOAN_FOR_IMPACT,
            "action": f"ผู้กู้ที่มีหนี้อเนกประสงค์ ให้เทียบแพ็กเกจแยกที่ถูกกว่าอัตราบ้าน (เช่น {separate[0][0]}) ก่อนรวมหนี้เข้าวงเงินบ้าน "
                      "(ระบบทำแล้ว: ผลวิเคราะห์แสดงทั้งทางเลือกรวมหนี้และแพ็กเกจแยก)",
            "basis": f"แพ็กเกจแยกของ {separate[0][0]} ถูกกว่าสินเชื่อบ้านของธนาคารเดียวกัน {_fmt(-separate[0][5], 2)} pp"})
    if len(separate) > 1:
        ins.actions.append({
            "priority": 2, "impact_baht": (separate[-1][5] - separate[0][5]) / 100 * LOAN_FOR_IMPACT,
            "action": f"ถ้ารวมหนี้ไม่ได้ ให้เลือกแพ็กเกจแยกที่ส่วนต่างต่ำ เช่น {separate[0][0]} และหลีกเลี่ยง {separate[-1][0]}",
            "basis": f"ส่วนต่าง {separate[0][0]} {_fmt(separate[0][5], 2)} pp เทียบกับ {separate[-1][0]} {_fmt(separate[-1][5], 2)} pp"})
    if separate and (mean_sep or 0) > 0:
        ins.actions.append({
            "priority": 3, "impact_baht": mean_sep / 100 * LOAN_FOR_IMPACT,
            "action": "ถ้ามีเงินก้อน ให้ปิดหรือลดยอดสินเชื่ออเนกประสงค์ก่อนรีไฟแนนซ์ เพราะเป็นส่วนที่ดอกเบี้ยสูงที่สุด",
            "basis": f"ส่วนต่างเฉลี่ยของแพ็กเกจแยก {_fmt(mean_sep, 2)} pp"})
    ins.limitations = ["การรวมหนี้ยืดหนี้อเนกประสงค์ไปตามระยะสินเชื่อบ้าน ดอกเบี้ยรวมตลอดสัญญาจึงอาจไม่ลดลงเท่าส่วนต่างอัตรา",
                       "ฐานข้อมูลมีแพ็กเกจอเนกประสงค์แยกเพียงไม่กี่แพ็กเกจ ผลจึงเป็นข้อสังเกตเบื้องต้น",
                       "สินเชื่อวงเงินกู้เพิ่ม (TOP_UP_LOAN) ไม่นับ เพราะ rule ไม่ให้ใช้ย้ายหนี้อเนกประสงค์เดิม"]
    return ins


INSIGHTS = [insight_rate_shock, insight_teaser_vs_longrun, insight_mrta, insight_loan_size, insight_multipurpose]


def run_all(db) -> list[Insight]:
    return [fn(db) for fn in INSIGHTS]


def prioritized_actions(insights: list[Insight]) -> list[dict]:
    """All action items, ordered by estimated baht impact per 1M loan per year (unknown impact last)."""
    items = []
    for ins in insights:
        for a in ins.actions:
            items.append({**a, "insight": ins.title})
    items.sort(key=lambda a: (a["impact_baht"] is None, -(a["impact_baht"] or 0), a["priority"]))
    return items


# ---------------------------------------------------------------------------
# Historical snapshots: record today's rates, then track how they change
# ---------------------------------------------------------------------------
SQL_TAKE_SNAPSHOT = """
INSERT INTO historical_package_rates
    (snapshot_code, package_code, snapshot_date, eir_percent,
     year1_average_rate_percent, year2_average_rate_percent, year3_average_rate_percent, source_url)
SELECT CONCAT(p.package_code, '_', DATE_FORMAT(:snapshot_date, '%Y%m%d')),
       p.package_code,
       :snapshot_date,
       p.eir_percent,
       ROUND(AVG(CASE WHEN m.month_no BETWEEN 1 AND 12 THEN m.rate END), 3),
       ROUND(AVG(CASE WHEN m.month_no BETWEEN 13 AND 24 THEN m.rate END), 3),
       ROUND(AVG(CASE WHEN m.month_no BETWEEN 25 AND 36 THEN m.rate END), 3),
       p.source_url
FROM refinance_packages p
JOIN v_monthly_rates m
  ON m.package_code = p.package_code
 AND m.loan_type = (SELECT MIN(t.loan_type) FROM package_interest_tiers t WHERE t.package_code = p.package_code)
WHERE p.active_status = 1
  AND NOT EXISTS (SELECT 1 FROM historical_package_rates h      -- a package is recorded once per day
                  WHERE h.snapshot_code = CONCAT(p.package_code, '_', DATE_FORMAT(:snapshot_date, '%Y%m%d')))
GROUP BY p.package_code;
"""

SQL_RATE_CHANGES = """
WITH s AS (
    SELECT h.*,
           LAG(snapshot_date)              OVER w AS prev_date,
           LAG(year1_average_rate_percent) OVER w AS prev_y1,
           LAG(year3_average_rate_percent) OVER w AS prev_y3,
           LAG(eir_percent)                OVER w AS prev_eir,
           ROW_NUMBER() OVER (PARTITION BY package_code ORDER BY snapshot_date DESC) AS rn
    FROM historical_package_rates h
    WINDOW w AS (PARTITION BY package_code ORDER BY snapshot_date))
SELECT g.bank_code AS bank, s.package_code, s.prev_date, s.snapshot_date,
       ROUND(s.year1_average_rate_percent - s.prev_y1, 3) AS change_year1_pp,
       ROUND(s.year3_average_rate_percent - s.prev_y3, 3) AS change_year3_pp,
       ROUND(s.eir_percent - s.prev_eir, 3)               AS change_eir_pp
FROM s
JOIN refinance_packages p ON p.package_code = s.package_code
JOIN package_groups g ON g.group_code = p.group_code
WHERE s.rn = 1 AND s.prev_date IS NOT NULL
ORDER BY ABS(COALESCE(s.year1_average_rate_percent - s.prev_y1, 0)) DESC, s.package_code;
"""

SQL_SNAPSHOT_SUMMARY = """
SELECT COUNT(DISTINCT snapshot_date), MIN(snapshot_date), MAX(snapshot_date), COUNT(*),
       COUNT(DISTINCT package_code)
FROM historical_package_rates;
"""

SQL_BANK_CHANGES = """
WITH c AS ({changes})
SELECT bank, COUNT(*) AS packages_compared,
       SUM(change_year1_pp <> 0 OR change_year3_pp <> 0) AS packages_changed,
       ROUND(AVG(change_year1_pp), 3) AS avg_change_year1_pp
FROM c GROUP BY bank ORDER BY avg_change_year1_pp DESC;
"""


def take_snapshot(db, snapshot_date: str) -> int:
    cur = db.conn.execute(SQL_TAKE_SNAPSHOT, {"snapshot_date": snapshot_date})
    db.conn.commit()
    return cur.rowcount


def rate_history_report(db) -> Insight:
    ins = Insight("history", "รายงาน: การเปลี่ยนแปลงอัตราจาก snapshot (historical_package_rates)",
                  "เทียบ snapshot ล่าสุดของแต่ละแพ็กเกจกับ snapshot ก่อนหน้า ธนาคารใดปรับอัตราขึ้นหรือลง",
                  SQL_RATE_CHANGES)
    ins.columns, ins.rows = _run(db, SQL_RATE_CHANGES)
    dates, first, last, rows, packages = _one(db, SQL_SNAPSHOT_SUMMARY)
    bank_cols, bank_rows = _run(db, SQL_BANK_CHANGES.format(changes=SQL_RATE_CHANGES.strip().rstrip(";")))
    changed = sum(r[2] or 0 for r in bank_rows)
    ins.stats = [("จำนวนวันที่มี snapshot", f"{dates}"), ("ช่วงวันที่", f"{first} ถึง {last}"),
                 ("จำนวนแถว / แพ็กเกจ", f"{rows} / {packages}"),
                 ("แพ็กเกจที่มี snapshot ให้เทียบ", f"{len(ins.rows)}"), ("แพ็กเกจที่อัตราเปลี่ยน", f"{changed}")]
    ins.chart_title = "อัตราปีที่ 1 เปลี่ยนเฉลี่ยรายธนาคาร (จุดเปอร์เซ็นต์) เทียบ snapshot ก่อนหน้า"
    ins.chart_labels = [r[0] for r in bank_rows]
    ins.chart_values = [r[3] for r in bank_rows]
    if not ins.rows:
        ins.findings = ["ทุกแพ็กเกจยังมี snapshot เพียงครั้งเดียว จึงยังไม่มีอะไรให้เทียบ "
                        "กดปุ่ม \"บันทึก snapshot อัตราวันนี้\" หลังทีมอัปเดตอัตราแต่ละรอบ เพื่อสะสมประวัติ"]
    else:
        up = [r for r in bank_rows if (r[3] or 0) > 0]
        down = [r for r in bank_rows if (r[3] or 0) < 0]
        ins.findings = [f"เทียบได้ {len(ins.rows)} แพ็กเกจ มี {changed} แพ็กเกจที่อัตราเปลี่ยน",
                        "ธนาคารที่ปรับอัตราปีแรกขึ้น: " + (", ".join(r[0] for r in up) or "ไม่มี"),
                        "ธนาคารที่ปรับอัตราปีแรกลง: " + (", ".join(r[0] for r in down) or "ไม่มี")]
    ins.limitations = ["snapshot เก็บค่าเฉลี่ยรายปีจาก tier ณ วันที่บันทึก จึงเห็นการเปลี่ยนแปลงเฉพาะเมื่อทีมอัปเดตข้อมูลแล้วบันทึก snapshot ใหม่"]
    return ins
