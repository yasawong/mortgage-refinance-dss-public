# แนวทางทำงานร่วมกันใน repository นี้

## ตั้งค่าครั้งแรก (ทุกคน)

```bash
git clone https://github.com/yasawong/mortgage-refinance-dss-public.git
cd mortgage-refinance-dss-public
git config user.name  "ชื่อ นามสกุล"
git config user.email "อีเมลที่ใช้กับ GitHub"
python -m pip install -r requirements.txt
python main.py --setup-db --check
```

ต้องติดตั้ง MySQL Server 8.4 LTS และเปิดบริการไว้ก่อน `--setup-db` จะถาม host, user และรหัสผ่าน MySQL
แล้วเก็บใน `db_config.ini` บนเครื่องตัวเอง (ไฟล์นี้อยู่ใน `.gitignore` ห้าม commit)

`user.name` และ `user.email` ต้องเป็นของตัวเอง เพราะประวัติ commit คือหลักฐานว่าใครพัฒนาส่วนไหน
และอาจารย์ใช้ประเมินว่าแต่ละคนมีส่วนร่วมเท่าไร

## ขั้นตอนทำงาน

1. ดึงโค้ดล่าสุด: `git checkout main` แล้ว `git pull` (ถ้า `requirements.txt` เปลี่ยน ให้รัน `python -m pip install -r requirements.txt` อีกครั้ง)
2. แตก branch ตามงาน: `git checkout -b <ชื่อ>/<งาน>` เช่น `somchai/insight-mrta`
3. แก้โค้ด แล้วรัน `python main.py --check` ให้ผ่านทุกข้อ
4. commit เป็นชิ้นเล็กๆ ข้อความบอกว่าทำอะไร: `git commit -m "แสดงค่าเบี้ย MRTA สูงสุดที่คุ้มในหน้าผลลัพธ์"`
5. `git push -u origin <ชื่อ branch>` แล้วเปิด Pull Request
6. ให้สมาชิกอีกคนอ่านและกด Approve ก่อน merge เข้า `main`
7. GitHub Actions จะรันชุดตรวจอัตโนมัติทุกครั้งที่ push ถ้าขึ้นกากบาทสีแดง ให้แก้ก่อน merge

## ห้าม commit

- ข้อมูลผู้กู้จริง, โฟลเดอร์ `backups/`, ไฟล์ `.sql` ที่ dump จากฐานข้อมูลที่มีข้อมูลผู้กู้
  (`.gitignore` กันไว้แล้ว แต่ให้ตรวจ `git status` ก่อน commit ทุกครั้ง)
- `db_config.ini` (มีรหัสผ่าน MySQL ของเครื่องตัวเอง), รหัสผ่านหรือ token ใดๆ

## การใช้ AI coding

เมื่อใช้ AI ช่วยเขียนโค้ด ให้ระบุในข้อความ commit หรือ Pull Request ว่าส่วนไหน AI ช่วย และตรวจอย่างไร
ข้อมูลนี้ใช้เขียนไฟล์ AI.pdf ที่ต้องส่งอาจารย์
