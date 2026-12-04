-- Mortgage Refinance DSS schema (MySQL 8.0.19+). Generated from app/database.py by tools/make_er_diagram.py
-- 13 tables with primary keys, foreign keys and CHECK constraints, plus 3 views.

CREATE DATABASE IF NOT EXISTS refinance_dss CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE refinance_dss;

CREATE TABLE IF NOT EXISTS banks (
    bank_code            VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    bank_name            VARCHAR(255) NOT NULL,
    website_url          TEXT,
    contact_information  TEXT,
    active_status        TINYINT NOT NULL DEFAULT 1 CHECK (active_status IN (0, 1)),
    PRIMARY KEY (bank_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS reference_rates (
    reference_rate_code  VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    bank_code            VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    rate_type            VARCHAR(10) NOT NULL CHECK (rate_type IN ('MRR', 'MLR', 'MOR')),
    rate_value_percent   DOUBLE NOT NULL CHECK (rate_value_percent >= 0),
    effective_date       DATE NOT NULL,
    source_url           TEXT,
    data_collected_date  DATE,
    PRIMARY KEY (reference_rate_code),
    FOREIGN KEY (bank_code) REFERENCES banks (bank_code) ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS package_groups (
    group_code     VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    bank_code      VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    group_name     VARCHAR(255) NOT NULL,
    loan_category  VARCHAR(20) NOT NULL CHECK (loan_category IN ('REFINANCE', 'HOME_FOR_CASH')),
    description    TEXT,
    active_status  TINYINT NOT NULL DEFAULT 1 CHECK (active_status IN (0, 1)),
    PRIMARY KEY (group_code),
    FOREIGN KEY (bank_code) REFERENCES banks (bank_code) ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS refinance_packages (
    package_code                 VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    group_code                   VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS package_interest_tiers (
    rate_tier_code          VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    package_code            VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    loan_type               VARCHAR(20) NOT NULL CHECK (loan_type IN ('HOME_LOAN', 'MULTIPURPOSE_LOAN', 'TOP_UP_LOAN')),
    start_month             INT NOT NULL CHECK (start_month >= 1),
    end_month               INT,
    rate_type               VARCHAR(20) NOT NULL CHECK (rate_type IN ('FIXED', 'REFERENCE_MINUS', 'REFERENCE_PLUS')),
    reference_rate_name     VARCHAR(10) CHECK (reference_rate_name IS NULL OR reference_rate_name IN ('MRR', 'MLR', 'MOR')),
    reference_rate_code     VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin,
    spread_percent          DOUBLE,
    effective_rate_percent  DOUBLE NOT NULL,
    notes                   TEXT,
    PRIMARY KEY (rate_tier_code),
    KEY idx_tiers_package (package_code, loan_type, start_month),
    CONSTRAINT chk_tier_months CHECK (end_month IS NULL OR end_month >= start_month),
    FOREIGN KEY (package_code) REFERENCES refinance_packages (package_code) ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (reference_rate_code) REFERENCES reference_rates (reference_rate_code) ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS package_promotions (
    promotion_code        VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    package_code          VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS package_eligibility_rules (
    rule_code      VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    package_code   VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS historical_package_rates (
    snapshot_code               VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    package_code                VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    snapshot_date               DATE NOT NULL,
    eir_percent                 DOUBLE,
    year1_average_rate_percent  DOUBLE,
    year2_average_rate_percent  DOUBLE,
    year3_average_rate_percent  DOUBLE,
    source_url                  TEXT,
    PRIMARY KEY (snapshot_code),
    FOREIGN KEY (package_code) REFERENCES refinance_packages (package_code) ON UPDATE CASCADE ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS existing_loans (
    loan_id                  INT NOT NULL AUTO_INCREMENT,
    borrower_id              INT NOT NULL,
    loan_type                VARCHAR(20) NOT NULL CHECK (loan_type IN ('HOME_LOAN', 'MULTIPURPOSE_LOAN')),
    current_bank_code        VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    outstanding_balance      DOUBLE NOT NULL CHECK (outstanding_balance > 0),
    current_interest_rate    DOUBLE NOT NULL CHECK (current_interest_rate >= 0),
    current_monthly_payment  DOUBLE,
    remaining_months         INT NOT NULL CHECK (remaining_months > 0),
    created_at               DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (loan_id),
    FOREIGN KEY (borrower_id) REFERENCES borrowers (borrower_id) ON DELETE CASCADE,
    FOREIGN KEY (current_bank_code) REFERENCES banks (bank_code) ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS retention_offers (
    retention_id       INT NOT NULL AUTO_INCREMENT,
    borrower_id        INT NOT NULL,
    current_bank_code  VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS analysis_results (
    result_id                 INT NOT NULL AUTO_INCREMENT,
    analysis_id               INT NOT NULL,
    option_code               VARCHAR(120) NOT NULL,
    option_name               TEXT,
    bank_code                 VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin,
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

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
CREATE OR REPLACE VIEW v_schema_version AS SELECT 4 AS schema_version;
