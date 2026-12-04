"""Thai names (with units) for tables and columns, shown in the CRUD window and in error messages (DB11).

The database keeps English column names; only what the user sees is translated.
"""
from __future__ import annotations

TABLE_LABELS = {
    "banks": "ธนาคาร", "reference_rates": "อัตราอ้างอิง (MRR/MLR/MOR)", "package_groups": "กลุ่มแพ็กเกจ",
    "refinance_packages": "แพ็กเกจสินเชื่อ", "package_interest_tiers": "อัตราดอกเบี้ยรายช่วง",
    "package_promotions": "โปรโมชั่น", "package_eligibility_rules": "เงื่อนไขผู้กู้",
    "historical_package_rates": "ประวัติอัตรา (snapshot)", "borrowers": "ผู้กู้", "existing_loans": "สินเชื่อเดิม",
    "retention_offers": "ข้อเสนอ Retention", "analysis_runs": "รอบการวิเคราะห์", "analysis_results": "ผลการวิเคราะห์",
}

# Columns that mean the same thing in every table
COMMON = {
    "bank_code": "รหัสธนาคาร", "package_code": "รหัสแพ็กเกจ", "group_code": "รหัสกลุ่มแพ็กเกจ",
    "borrower_id": "รหัสผู้กู้", "analysis_id": "รหัสรอบวิเคราะห์", "active_status": "ใช้งาน (1/0)",
    "source_url": "แหล่งข้อมูล (URL)", "data_collected_date": "วันที่เก็บข้อมูล", "description": "คำอธิบาย",
    "notes": "หมายเหตุ", "created_at": "บันทึกเมื่อ", "effective_date": "วันที่มีผล", "eir_percent": "EIR (%)",
    "current_bank_code": "ธนาคารปัจจุบัน", "loan_type": "ประเภทสินเชื่อ", "rate_type": "ประเภทอัตรา",
}

COLUMN_LABELS = {
    "banks": {"bank_name": "ชื่อธนาคาร", "website_url": "เว็บไซต์", "contact_information": "ช่องทางติดต่อ"},
    "reference_rates": {"reference_rate_code": "รหัสอัตราอ้างอิง", "rate_value_percent": "อัตรา (% ต่อปี)"},
    "package_groups": {"group_name": "ชื่อกลุ่ม", "loan_category": "หมวดสินเชื่อ"},
    "refinance_packages": {
        "package_name": "ชื่อแพ็กเกจ", "minimum_loan_amount_baht": "วงเงินต่ำสุด (บาท)",
        "maximum_loan_amount_baht": "วงเงินสูงสุด (บาท)", "maximum_ltv_percent": "LTV สูงสุด (%)",
        "maximum_term_months": "ระยะกู้สูงสุด (เดือน)", "maximum_borrower_age_at_end": "อายุสูงสุดเมื่อครบสัญญา (ปี)",
        "accepts_home_loan": "รับสินเชื่อบ้าน (1/0)", "accepts_multipurpose_loan": "รับสินเชื่ออเนกประสงค์ (1/0)",
        "accepts_top_up_loan": "รับวงเงินกู้เพิ่ม (1/0)", "mrta_required": "บังคับทำ MRTA (1/0)",
        "expiry_date": "วันหมดอายุ",
        "low_payment_per_million_baht": "ค่างวดผ่อนต่ำต่อวงเงิน 1 ล้าน (บาท)", "low_payment_months": "ช่วงผ่อนต่ำ (เดือน)"},
    "package_interest_tiers": {
        "rate_tier_code": "รหัสช่วงอัตรา", "start_month": "เริ่มเดือนที่", "end_month": "ถึงเดือนที่",
        "reference_rate_name": "อัตราอ้างอิง", "reference_rate_code": "รหัสอัตราอ้างอิง",
        "spread_percent": "ส่วนต่าง (%)", "effective_rate_percent": "อัตราที่ใช้จริง (%)"},
    "package_promotions": {
        "promotion_code": "รหัสโปรโมชั่น", "promotion_type": "ประเภทโปรโมชั่น", "calculation_method": "วิธีคิดมูลค่า",
        "promotion_value": "มูลค่า", "maximum_benefit_baht": "มูลค่าสูงสุด (บาท)", "condition_text": "เงื่อนไข",
        "start_date": "วันเริ่ม", "end_date": "วันสิ้นสุด", "clawback_months": "เรียกคืนถ้าปิดก่อน (เดือน)"},
    "package_eligibility_rules": {
        "rule_code": "รหัสเงื่อนไข", "rule_type": "ประเภทเงื่อนไข", "operator": "ตัวเปรียบเทียบ",
        "rule_value": "ค่าเงื่อนไข", "unit": "หน่วย"},
    "historical_package_rates": {
        "snapshot_code": "รหัส snapshot", "snapshot_date": "วันที่บันทึก",
        "year1_average_rate_percent": "อัตราเฉลี่ยปีที่ 1 (%)", "year2_average_rate_percent": "อัตราเฉลี่ยปีที่ 2 (%)",
        "year3_average_rate_percent": "อัตราเฉลี่ยปีที่ 3 (%)"},
    "borrowers": {
        "borrower_name": "ชื่อหรือรหัสลูกค้า", "age": "อายุ (ปี)", "monthly_income": "รายได้ต่อเดือน (บาท)",
        "other_debt_payment": "ภาระหนี้อื่นต่อเดือน (บาท)", "maximum_affordable_payment": "ค่างวดสูงสุดที่รับได้ (บาท)",
        "property_appraised_value": "ราคาประเมินบ้าน (บาท)", "expected_holding_months": "ระยะที่ตั้งใจถือ (เดือน)"},
    "existing_loans": {
        "loan_id": "รหัสสินเชื่อ", "outstanding_balance": "ยอดหนี้คงเหลือ (บาท)",
        "current_interest_rate": "ดอกเบี้ยปัจจุบัน (%)", "current_monthly_payment": "ค่างวดปัจจุบัน (บาท)",
        "remaining_months": "ระยะเวลาคงเหลือ (เดือน)"},
    "retention_offers": {
        "retention_id": "รหัสข้อเสนอ", "home_rate": "อัตราบ้าน (%)", "multipurpose_rate": "อัตราอเนกประสงค์ (%)",
        "term_months": "ระยะเวลา (เดือน)", "upfront_fee": "ค่าธรรมเนียม (บาท)", "cashback": "Cashback (บาท)"},
    "analysis_runs": {
        "comparison_months": "ช่วงเปรียบเทียบ (เดือน)", "new_term_months": "ระยะสัญญาใหม่ (เดือน)",
        "mortgage_fee_percent": "ค่าจดจำนอง (%)", "stamp_duty_percent": "อากรแสตมป์ (%)",
        "appraisal_fee_baht": "ค่าประเมิน (บาท)", "mrta_premium_baht": "ค่าเบี้ย MRTA (บาท)",
        "exclude_mrta_required": "ไม่ทำ MRTA (1/0)", "dsr_limit_percent": "เพดาน DSR (ไม่ใช้แล้ว)",
        "analysis_date": "วันที่วิเคราะห์"},
    "analysis_results": {
        "result_id": "รหัสผลลัพธ์", "option_code": "รหัสทางเลือก", "option_name": "ชื่อทางเลือก",
        "scenario_type": "ประเภททางเลือก", "first_monthly_payment": "ค่างวดเดือนแรก (บาท)",
        "max_monthly_payment": "ค่างวดสูงสุด (บาท)", "interest_cost": "ดอกเบี้ยรวม (บาท)",
        "upfront_cost": "ค่าใช้จ่ายเริ่มต้น (บาท)", "ending_balance": "ยอดคงเหลือ (บาท)",
        "economic_cost": "ต้นทุนรวม (บาท)", "break_even_month": "จุดคุ้มทุน (เดือน)", "eligible": "ผ่านเงื่อนไข (1/0)",
        "reason": "เหตุผล", "rank_number": "อันดับ", "practical_recommendation": "ข้อแนะนำ"},
}


def column_label(table: str, column: str) -> str:
    """Thai label of a column, e.g. column_label('borrowers', 'age') -> 'อายุ (ปี)'. Falls back to the column name."""
    return COLUMN_LABELS.get(table, {}).get(column) or COMMON.get(column) or column


def table_label(table: str) -> str:
    return TABLE_LABELS.get(table, table)
