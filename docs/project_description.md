# Mortgage Refinance & Retention Decision Support System

## Course

Programming Project

---

# 1. Project Overview

Mortgage Refinance & Retention Decision Support System
เป็นระบบช่วยสนับสนุนการตัดสินใจสำหรับผู้กู้สินเชื่อบ้านที่ต้องการเปรียบเทียบ
ระหว่าง

- การคงสัญญาเดิม (Current Loan)
- การเจรจา Retention กับธนาคารเดิม
- การ Refinance ไปยังธนาคารอื่น

โดยคำนึงถึงต้นทุนที่แท้จริงทั้งหมด
ไม่ใช่เพียงอัตราดอกเบี้ยที่ต่ำที่สุด

---

# 2. Business Problem

ผู้กู้ส่วนใหญ่มักตัดสินใจจากอัตราดอกเบี้ยเพียงอย่างเดียว

แต่ในความเป็นจริงยังมีต้นทุนอื่น ๆ เช่น

- ค่าใช้จ่ายในการรีไฟแนนซ์
- ค่าประเมินหลักทรัพย์
- ค่าจดจำนอง
- ค่า MRTA
- Cashback
- โปรโมชั่นจากธนาคาร
- ดอกเบี้ยสินเชื่ออเนกประสงค์

ทำให้การเปรียบเทียบมีความซับซ้อน

ระบบนี้จึงถูกออกแบบเพื่อช่วยวิเคราะห์
และแนะนำทางเลือกที่เหมาะสมที่สุดสำหรับผู้กู้แต่ละราย

---

# 3. Objectives

1. เปรียบเทียบ Refinance และ Retention
2. คำนวณต้นทุนรวมในช่วงเวลาที่กำหนด
3. วิเคราะห์ Break-even Point
4. จัดอันดับธนาคารที่คุ้มค่าที่สุด
5. สร้าง Insight เพื่อสนับสนุนการตัดสินใจ

---

# 4. Project Scope

## Included

- Home Loan
- Multipurpose Loan (Home for Cash)
- Refinance Analysis
- Retention Analysis
- Cost Analysis
- Break-even Analysis
- Ranking Engine
- Dashboard Visualization

## Excluded

- Credit Scoring
- Loan Approval Prediction
- AI Chatbot
- Real-time Interest Fetching

---

# 5. Core Assumptions

## 5.1 Refinance Rule

หากผู้กู้มี

- Home Loan
- Multipurpose Loan

ภายใต้หลักประกันเดียวกัน

การ Refinance จะต้องย้ายทั้งสองสัญญาไปพร้อมกัน

---

## 5.2 Retention Rule

Retention เป็นข้อเสนอเฉพาะลูกค้า

จึงไม่ถูกเก็บเป็น Master Data

แต่ผู้ใช้งานจะต้องกรอกข้อมูล Retention ด้วยตนเอง

เช่น

- Home Loan Rate
- Multipurpose Loan Rate
- Cashback
- Fee

---

## 5.3 MRTA

MRTA ใช้ข้อมูลประมาณการ

โดยอิงจาก

- อายุ
- ยอดเงินกู้
- ระยะเวลาคุ้มครอง

---

# 6. Cost Components

ต้นทุนรวมคำนวณจาก

Total Cost

=

Interest Cost

+

Appraisal Fee

+

Mortgage Registration Fee

+

MRTA

-

Cashback

-

Bank Subsidy

---

# 7. Decision Criteria

ธนาคารที่ดีที่สุด

ไม่ใช่ธนาคารที่ดอกเบี้ยต่ำที่สุด

แต่เป็นธนาคารที่มี

Lowest Economic Cost

ภายในช่วงเวลาที่ผู้ใช้เลือก

---

# 8. Insight Requirements

ระบบจะต้องตอบคำถามดังต่อไปนี้

## Insight #1

ธนาคารใดให้ต้นทุนรวมต่ำที่สุด

---

## Insight #2

Retention หรือ Refinance คุ้มค่ากว่ากัน

---

## Insight #3

Break-even อยู่ที่เดือนใด

---

## Insight #4

ผู้กู้ที่มียอดหนี้ต่ำกว่า 1 ล้านบาท

ควร Refinance หรือไม่

---

## Insight #5

สินเชื่ออเนกประสงค์ส่งผลต่อผลลัพธ์อย่างไร

---

# 9. Database Design

## Main Tables

### banks

เก็บข้อมูลธนาคาร

---

### reference_rates

เก็บ

- MRR
- MLR
- MOR

---

### package_groups

กลุ่มผลิตภัณฑ์

- REFINANCE
- HOME_FOR_CASH

---

### refinance_packages

เก็บข้อมูลแพ็กเกจ

---

### package_interest_tiers

เก็บดอกเบี้ยแต่ละช่วง

---

### package_promotions

เก็บโปรโมชั่น

---

### package_eligibility_rules

เก็บเงื่อนไขการสมัคร

---

### historical_package_rates

เก็บข้อมูลอัตราดอกเบี้ยย้อนหลัง

---

### retention_offers

เก็บข้อมูล Retention
ที่ผู้ใช้กรอกเอง

---

# 10. CRUD Functions

## Create

- Add Bank
- Add Package
- Add Promotion
- Add Eligibility Rule

---

## Read

- Search Package
- View Package
- Compare Package

---

## Update

- Update Package
- Update Promotion
- Update Reference Rate

---

## Delete

- Delete Package
- Delete Promotion
- Disable Package

---

# 11. Analytics

## Monthly Payment

คำนวณค่างวดใหม่

---

## Total Interest

คำนวณดอกเบี้ยรวม

---

## Remaining Balance

คำนวณยอดหนี้คงเหลือ

---

## Break-even Point

คำนวณเดือนที่คุ้มทุน

---

## Ranking Engine

จัดอันดับแพ็กเกจ

---

# 12. Visualizations

## Dashboard 1

Monthly Payment Comparison

---

## Dashboard 2

Total Cost Comparison

---

## Dashboard 3

Outstanding Balance Projection

---

## Dashboard 4

Break-even Analysis

---

# 13. Technology Stack

Backend

- Python 3.10 ขึ้นไป (main.py เป็น module หลักที่เรียก module ย่อยในโฟลเดอร์ app/)

Database

- MySQL 8.4 LTS (InnoDB) เชื่อมต่อด้วย PyMySQL
- 13 ตาราง, Primary Key ทุกตาราง, Foreign Key 15 จุด, CHECK constraint 39 จุด, view 3 ตัว

Frontend

- Tkinter (ttk)

Data Processing

- SQL ใน MySQL (CTE, window function, view) สำหรับคัดกรองแพ็กเกจ สถิติของ Insight และ snapshot อัตรา
- Python มาตรฐานสำหรับคำนวณตารางผ่อน ต้นทุน และจุดคุ้มทุน
- openpyxl สำหรับนำเข้าข้อมูลธนาคารจาก Excel
- ไม่ใช้ Pandas เพราะงานคำนวณหลักทำด้วย SQL อยู่แล้ว

Visualization

- กราฟแท่งและกราฟเส้นวาดด้วย Tkinter Canvas (app/gui_widgets.py)
- ไม่ใช้ Matplotlib เพื่อไม่ต้องติดตั้งไลบรารีเพิ่ม และให้กราฟแสดงชื่อแพ็กเกจภาษาไทยได้ครบในหน้าจอเดียวกับโปรแกรม

Version Control และ AI Coding

- Git และ GitHub (Pull Request, Issue, GitHub Actions รันชุดตรวจระบบอัตโนมัติ)
- Claude (Agentic AI coding)

---

# 14. Expected Benefits

สำหรับผู้กู้

- เปรียบเทียบธนาคารได้ง่ายขึ้น
- ลดความเสี่ยงในการตัดสินใจผิดพลาด
- ทราบจุดคุ้มทุนที่แท้จริง

สำหรับสถาบันการศึกษา

- แสดงการประยุกต์
  - Database
  - SQL
  - Python Programming
  - Data Analytics
  - Visualization

ในระบบเดียว

---

# 15. Future Improvements

- API เชื่อมต่อธนาคาร
- Real-time Interest Update
- Predictive Interest Model
- Web Application
- Mobile Application
