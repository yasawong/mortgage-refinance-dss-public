"""Main window: borrower input, analysis results, charts, and buttons that open the other screens."""
from __future__ import annotations

import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .borrower_import import CsvFormatError
from .engine import CostInputs
from .gui_crud import CrudWindow
from .gui_insights import InsightWindow
from .validation import InputError, check_borrower_form, check_cost_form, thai_date
from .chart_labels import distinct_labels, option_label
from .gui_widgets import BG, FONT, NAVY, SCENARIO_COLORS, BarChart, LineChart, ScrollableFrame, scrolled_tree

FIELDS = {  # key: (label, default)
    "name": ("ชื่อผู้กู้ (หรือรหัส)", "ผู้กู้ตัวอย่าง"), "age": ("อายุ (ปี)", "38"),
    "income": ("รายได้ต่อเดือน (บาท)", "90000"), "other": ("ภาระหนี้อื่นต่อเดือน (บาท, ข้อมูลประกอบ)", "0"),
    "property": ("ราคาประเมินหลักทรัพย์ (บาท)", "4000000"), "maxpay": ("ค่างวดสูงสุดที่รับได้ (บาท)", "25000"),
    "holding": ("ตั้งใจถือสัญญาใหม่ (เดือน)", "36"),
    "bank": ("ธนาคารเดิม", "BBL"), "hbal": ("ยอดหนี้บ้าน (บาท)", "2500000"),
    "hrate": ("ดอกเบี้ยบ้านปัจจุบัน (%)", "4.50"), "hmonths": ("ระยะเวลาคงเหลือ (เดือน)", "228"),
    "mbal": ("ยอดหนี้อเนกประสงค์ (บาท)", "500000"), "mrate": ("ดอกเบี้ยอเนกประสงค์ (%)", "6.00"),
    "mmonths": ("ระยะเวลาคงเหลือ (เดือน)", "228"),
    "rhome": ("Retention บ้าน (%)", ""), "rmulti": ("Retention อเนกประสงค์ (%)", ""),
    "rterm": ("ระยะผ่อนหลังรับ Retention (เดือน, ว่าง=เท่าระยะคงเหลือ)", ""), "rfee": ("ค่าธรรมเนียม Retention (บาท)", "0"),
    "rcash": ("Cashback Retention (บาท)", "0"),
    "compare": ("ช่วงเปรียบเทียบ (เดือน)", "36"), "term": ("ระยะสัญญาใหม่ (เดือน)", "240"),
    "mort": ("ค่าจดจำนอง (% ของวงเงิน)", "1.0"), "stamp": ("อากรแสตมป์ (% ของวงเงิน)", "0.05"),
    # appraisal: replaced at start-up by the average from the data (Issue #8)
    "appraisal": ("ค่าประเมินหลักทรัพย์ (บาท)", "0"),
    # team decision 4 Dec 2026: the user enters the premium; it is added to the cost (and the rank) of every package
    # that requires MRTA. No premium data exists for the banks, so there is no estimate when it is left at 0
    "mrta": ("ค่าเบี้ย MRTA (บาท, ผู้ใช้กรอก)", "0"),
    # Issue #19: filled at start-up with the date the bank data was collected; packages valid on it are compared
    "asof": ("วันที่ใช้ข้อมูล (ค.ศ. YYYY-MM-DD)", ""),
}
CHART_BARS = 6     # bars per chart incl. the current contract; each carries the full package name, so few bars
CHART_LINES = 4    # options drawn next to the current contract in the line charts
LINE_COLORS = ["#1F4E79", "#ED7D31", "#8064A2", "#C00000", "#2E75B6", "#FFC000"]   # not the grey/green of CURRENT/RETENTION
COST_KEYS = ("compare", "term", "mort", "stamp", "appraisal", "mrta", "asof")   # calculation assumptions, not borrower data
SECTIONS = [
    ("ข้อมูลผู้กู้", ["name", "age", "income", "other", "property", "maxpay", "holding"]),
    ("สัญญาบ้านปัจจุบัน", ["bank", "hbal", "hrate", "hmonths"]),
    ("multi", ["mbal", "mrate", "mmonths"]),
    ("ret", ["rhome", "rmulti", "rterm", "rfee", "rcash"]),
    ("สมมติฐานการคำนวณ", ["compare", "term", "mort", "stamp", "appraisal", "mrta", "asof"]),
]


class MainWindow(tk.Tk):
    def __init__(self, controller):
        super().__init__()
        self.ctl = controller
        self.title("Mortgage Refinance & Retention Decision Support System")
        self.geometry("1480x920")
        self.minsize(1200, 760)
        self.configure(bg=BG)
        self.status = tk.StringVar(value="พร้อมใช้งาน")
        self.v = {k: tk.StringVar(value=d) for k, (_, d) in FIELDS.items()}
        self.multi_var, self.ret_var = tk.BooleanVar(value=True), tk.BooleanVar(value=False)
        self.use_holding = tk.BooleanVar(value=True)
        self.no_mrta = tk.BooleanVar(value=False)   # P6
        self.borrower_id = None
        self.saved_signature = None
        self.last = []
        self._style()
        self._build()
        self.after(200, self.check_database)

    # -- layout ------------------------------------------------------------------
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure("TFrame", background=BG)
        s.configure("TButton", padding=6, font=(FONT, 9, "bold"))
        s.configure("Treeview", rowheight=26, font=(FONT, 9))
        s.configure("Treeview.Heading", font=(FONT, 9, "bold"), background="#D9D7D2")
        s.map("Treeview", background=[("selected", "#D9EAF7")], foreground=[("selected", "#111827")])

    def _build(self):
        header = tk.Frame(self, bg=NAVY, height=78)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text="Mortgage Refinance & Retention Decision Support", bg=NAVY, fg="white",
                 font=(FONT, 20, "bold")).pack(anchor="w", padx=24, pady=(10, 0))
        tk.Label(header, text="เปรียบเทียบอยู่สัญญาเดิม Retention และ Refinance จากฐานข้อมูลแพ็กเกจของธนาคาร",
                 bg=NAVY, fg="#D9EAF7", font=(FONT, 10)).pack(anchor="w", padx=26)

        toolbar = tk.Frame(self, bg="#FFF4CE", height=48)
        toolbar.pack(fill="x", padx=16, pady=(10, 4))
        toolbar.pack_propagate(False)
        for text, cmd in [("ดู Log", self.open_log), ("Backup ฐานข้อมูล (.sql)", self.backup),
                          ("จัดการฐานข้อมูล (CRUD)", self.open_crud), ("Insight (SQL Analytics)", self.open_insights),
                          ("Import ผู้กู้ (CSV)", self.import_borrowers), ("Import Excel", self.import_excel)]:
            ttk.Button(toolbar, text=text, command=cmd).pack(side="right", padx=4, pady=7)
        tk.Label(toolbar, text="ค่า MRTA และค่าประเมินเป็นค่าที่ผู้ใช้กรอก ผลจริงขึ้นกับข้อเสนอของธนาคาร",
                 bg="#FFF4CE", fg="#7A4E00", font=(FONT, 9)).pack(side="left", padx=12)

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=8)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        left = ScrollableFrame(body, bg="white", width=340)
        left.grid(row=0, column=0, sticky="nsw", padx=(0, 12))
        self._build_inputs(left.inner)
        right = tk.Frame(body, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        self._build_results(right)
        tk.Label(self, textvariable=self.status, bg="#E8F1FB", fg=NAVY, anchor="w", padx=14, pady=6).pack(fill="x")

    def _build_inputs(self, parent):
        self.toggle_widgets = {"multi": [], "ret": []}
        row = 0
        for title, keys in SECTIONS:
            if title == "multi":
                ttk.Checkbutton(parent, text="มีสินเชื่ออเนกประสงค์ (หลักประกันเดียวกัน)", variable=self.multi_var,
                                command=self.toggle).grid(row=row, column=0, columnspan=2, sticky="w", padx=12, pady=(10, 2))
            elif title == "ret":
                ttk.Checkbutton(parent, text="มีข้อเสนอ Retention จากธนาคารเดิม", variable=self.ret_var,
                                command=self.toggle).grid(row=row, column=0, columnspan=2, sticky="w", padx=12, pady=(10, 2))
            else:
                tk.Label(parent, text=title, bg="white", fg=NAVY, font=(FONT, 11, "bold")).grid(
                    row=row, column=0, columnspan=2, sticky="w", padx=12, pady=(12, 4))
            row += 1
            for key in keys:
                # long labels wrap to a second line so the entry column keeps its width (panel is 340 px)
                lab = tk.Label(parent, text=FIELDS[key][0], bg="white", font=(FONT, 9), anchor="w",
                               wraplength=190, justify="left")
                lab.grid(row=row, column=0, sticky="w", padx=(12, 4), pady=2)
                if key == "bank":
                    w = ttk.Combobox(parent, textvariable=self.v[key], width=14, values=self.ctl.bank_codes())
                    self.bank_box = w
                else:
                    w = ttk.Entry(parent, textvariable=self.v[key], width=16, justify="right")
                w.grid(row=row, column=1, sticky="ew", padx=(0, 12), pady=2)
                if title in self.toggle_widgets:
                    self.toggle_widgets[title] += [lab, w]
                if key == "mrta":
                    self.mrta_widgets = [lab, w]
                row += 1
                if key == "mrta":   # P6: no MRTA at all, so packages that require it are not offered
                    ttk.Checkbutton(parent, text="ไม่ทำ MRTA (ตัดแพ็กเกจที่บังคับทำประกันออก)", variable=self.no_mrta,
                                    command=self.toggle).grid(row=row, column=0, columnspan=2, sticky="w",
                                                              padx=12, pady=(2, 2))
                    row += 1
        ttk.Checkbutton(parent, text="ใช้ระยะที่ตั้งใจถือเป็นช่วงเปรียบเทียบ", variable=self.use_holding).grid(
            row=row, column=0, columnspan=2, sticky="w", padx=12, pady=(6, 2))
        row += 1
        for text, cmd in [("บันทึกข้อมูลผู้กู้", self.save_case), ("เรียกข้อมูลผู้กู้ที่บันทึกไว้", self.open_loader),
                          ("คำนวณและจัดอันดับ", self.analyze), ("Export ผลลัพธ์ CSV", self.export_csv)]:
            b = ttk.Button(parent, text=text, command=cmd)
            b.grid(row=row, column=0, columnspan=2, sticky="ew", padx=12, pady=3)
            if text.startswith("คำนวณ"):
                self.analyze_btn = b
            row += 1
        parent.grid_columnconfigure(1, weight=1)
        self.toggle()

    def _build_results(self, parent):
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)
        self.summary = tk.Label(parent, bg="white", fg=NAVY, anchor="w", justify="left", padx=16, pady=10,
                                font=(FONT, 10), wraplength=1050, text="กรอกข้อมูลแล้วกด \"คำนวณและจัดอันดับ\"")
        self.summary.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        # wrap at the real width of the panel, so the last part of a long line is never cut off
        self.summary.bind("<Configure>", lambda e: self.summary.config(wraplength=max(e.width - 40, 300)))
        # table and charts share the space; drag the divider to give the charts more room
        split = ttk.PanedWindow(parent, orient="vertical")
        split.grid(row=1, column=0, sticky="nsew")
        table = tk.Frame(split, bg=BG)
        split.add(table, weight=1)
        table.grid_columnconfigure(0, weight=1)
        table.grid_rowconfigure(1, weight=1)
        bar = tk.Frame(table, bg=BG)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.all_btn = ttk.Button(bar, text="แสดงทุกทางเลือก", command=self.show_all_options)
        self.all_btn.pack(side="right", padx=2)
        self.bank_btn = ttk.Button(bar, text="ดูทุกทางเลือกของธนาคารที่เลือก", command=self.show_bank_options)
        self.bank_btn.pack(side="right", padx=2)
        self.best_btn = ttk.Button(bar, text="ธนาคารละ 1 แถว", command=self.show_best_per_bank)
        self.best_btn.pack(side="right", padx=2)
        # packed after the buttons, so a long caption shrinks and wraps instead of hiding a button
        self.view_label = tk.Label(bar, bg=BG, fg=NAVY, font=(FONT, 9, "bold"), text="", anchor="w", justify="left")
        self.view_label.pack(side="left", fill="x", expand=True)
        self.view_label.bind("<Configure>", lambda e: self.view_label.config(wraplength=max(e.width - 4, 150)))
        box, self.results = scrolled_tree(table, height=10)
        box.grid(row=1, column=0, sticky="nsew")
        self.all_rows, self.view_rows, self.run_inputs = [], [], None
        cols = {"rank": ("อันดับ", 50), "option": ("รหัสแพ็กเกจ", 230), "bank": ("ธนาคาร", 70),
                "rate3": ("อัตราเฉลี่ย 3 ปี", 95), "rate37": ("อัตราเดือนที่ 37", 95),
                "first": ("ค่างวดเดือนแรก", 100), "maxpay": ("ค่างวดสูงสุดในช่วง", 115), "interest": ("ดอกเบี้ยรวม", 100),
                "upfront": ("ค่าใช้จ่ายเริ่มต้น", 105), "cost": ("ต้นทุนรวม", 100), "be": ("BE (เดือน)", 70),
                "practical": ("คำแนะนำเชิงปฏิบัติ", 230), "warn": ("ข้อควรระวัง", 260)}
        self.results["columns"] = list(cols)
        for k, (t, w) in cols.items():
            self.results.heading(k, text=t)
            self.results.column(k, width=w, anchor="w" if k in ("option", "practical", "warn") else "center")
        self.results.tag_configure("best", background="#E2F0D9")
        self.results.tag_configure("warn", foreground="#9C5700")
        self.results.bind("<<TreeviewSelect>>", self.show_detail)

        tabs = ttk.Notebook(split)
        split.add(tabs, weight=1)
        self.pay_chart = BarChart(tabs, bg="white", highlightthickness=0)
        self.cost_chart = BarChart(tabs, bg="white", highlightthickness=0)
        self.bal_chart = LineChart(tabs, bg="white", highlightthickness=0)
        self.be_chart = LineChart(tabs, bg="white", highlightthickness=0)
        tabs.add(self.pay_chart, text="ค่างวด")
        tabs.add(self.cost_chart, text="ต้นทุนรวม")
        tabs.add(self.bal_chart, text="ยอดหนี้คงเหลือ")
        tabs.add(self.be_chart, text="จุดคุ้มทุน (Break-even)")
        rej_frame = tk.Frame(tabs, bg="white")
        rej_box, self.rejected_tree = scrolled_tree(rej_frame, height=6)
        rej_box.pack(fill="both", expand=True)
        self.rejected_tree["columns"] = ["bank", "code", "reason"]
        for k, t, w in (("bank", "ธนาคาร", 80), ("code", "แพ็กเกจ", 220), ("reason", "เหตุผลที่ไม่ผ่าน", 760)):
            self.rejected_tree.heading(k, text=t)
            self.rejected_tree.column(k, width=w, anchor="w")
        tabs.add(rej_frame, text="ไม่ผ่านเงื่อนไข")
        self.tabs = tabs
        self.detail = tk.StringVar(value=DETAIL_HINT)
        detail = tk.Label(parent, textvariable=self.detail, bg="#E8F1FB", fg=NAVY, anchor="w", justify="left",
                          padx=10, pady=6, wraplength=1050)
        detail.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        detail.bind("<Configure>", lambda e: detail.config(wraplength=max(e.width - 30, 300)))

    def toggle(self):
        for w in getattr(self, "mrta_widgets", []):   # the premium means nothing when no MRTA is bought
            w.configure(state="disabled" if self.no_mrta.get() else "normal")
        for key, var in (("multi", self.multi_var), ("ret", self.ret_var)):
            for w in self.toggle_widgets[key]:
                try:
                    w.configure(state="normal" if var.get() else "disabled")
                except tk.TclError:
                    pass

    # -- toolbar actions ---------------------------------------------------------
    def check_database(self):
        self.set_default_appraisal()
        self.set_default_as_of()
        if self.ctl.package_count() == 0:
            if messagebox.askyesno("ยังไม่มีข้อมูลแพ็กเกจ", "ฐานข้อมูลยังว่าง ต้องการ Import ไฟล์ Excel ข้อมูลธนาคารหรือไม่?"):
                self.import_excel()

    def import_excel(self):
        path = filedialog.askopenfilename(filetypes=[("Excel Workbook", "*.xlsx")])
        if not path:
            return
        if not messagebox.askyesno("ยืนยัน Import", "ข้อมูลธนาคารในฐานข้อมูลจะถูกปรับให้ตรงกับไฟล์ Excel\n"
                                   "แถวที่ไม่มีในไฟล์จะถูกลบ (ยกเว้นประวัติ snapshot) ข้อมูลผู้กู้ไม่ถูกแตะ ต้องการทำต่อหรือไม่?"):
            return
        try:
            out = self.ctl.import_excel(path)
        except Exception as exc:
            messagebox.showerror("Import ไม่สำเร็จ", str(exc))
            return
        text = "\n".join(f"{t}: {v['rows']} แถว (ลบ {v['deleted']})" for t, v in out["summary"].items())
        if out["warnings"]:
            text += "\n\nข้อสังเกตจากการตรวจข้อมูล:\n" + "\n".join(out["warnings"])
        messagebox.showinfo("Import สำเร็จ", text)
        self.bank_box["values"] = self.ctl.bank_codes()
        self.set_default_appraisal()
        self.set_default_as_of()
        self.status.set("Import สำเร็จ")

    def import_borrowers(self):
        """Add borrowers from a CSV file, e.g. the Google Form responses downloaded as CSV."""
        path = filedialog.askopenfilename(filetypes=[("CSV", "*.csv")])
        if not path:
            return
        try:   # Issue #20: a file without a consent column is imported only after the user confirms
            count, has_consent = self.ctl.borrower_csv_preview(path)
        except (CsvFormatError, OSError) as exc:
            messagebox.showerror("Import ผู้กู้ไม่สำเร็จ", str(exc), parent=self)
            return
        if not has_consent and not messagebox.askyesno(
                "ไฟล์ไม่มีคอลัมน์ความยินยอม",
                f"ไฟล์นี้ไม่มีคอลัมน์ \"ความยินยอมในการใช้ข้อมูล\" ระบบจึงตรวจไม่ได้ว่าผู้กู้ {count} รายในไฟล์ยินยอมให้ใช้ข้อมูล\n\n"
                "นำเข้าต่อเฉพาะเมื่อมีหลักฐานความยินยอมของทุกรายแล้ว ต้องการนำเข้าหรือไม่?", icon="warning",
                default="no", parent=self):
            self.status.set("ยกเลิก Import ผู้กู้: ไฟล์ไม่มีคอลัมน์ความยินยอม")
            return
        analyze = messagebox.askyesno("Import ผู้กู้ (CSV)",
                                      "วิเคราะห์ผู้กู้ที่นำเข้าทุกรายเลยหรือไม่?\n\n"
                                      "ใช้สมมติฐานค่าเริ่มต้น ยกเว้น 3 ข้อที่ใช้คำตอบของผู้กู้: ช่วงเปรียบเทียบ = ระยะที่ตั้งใจถือ, "
                                      "ระยะสัญญาใหม่ = ที่ผู้กู้ระบุ (ว่าง = เท่าระยะหนี้บ้านที่เหลือ) และตัดแพ็กเกจบังคับ MRTA ถ้าผู้กู้ไม่ทำ MRTA",
                                      parent=self)
        self.config(cursor="watch")
        self.status.set("กำลัง Import ผู้กู้...")

        def work():
            try:
                text = self.ctl.format_borrower_import(self.ctl.import_borrowers_csv(path, analyze=analyze))
                self.after(0, lambda: done(text, None))
            except Exception as exc:
                error = str(exc) if isinstance(exc, (CsvFormatError, OSError)) else self.ctl.db.explain_error(exc)
                self.after(0, lambda: done(None, error))

        def done(text, error):
            self.config(cursor="")
            if error:
                self.status.set("Import ผู้กู้ไม่สำเร็จ")
                messagebox.showerror("Import ผู้กู้ไม่สำเร็จ", error, parent=self)
            else:
                self.status.set(text.splitlines()[0])
                messagebox.showinfo("Import ผู้กู้ (CSV)", text, parent=self)

        threading.Thread(target=work, daemon=True).start()

    def set_default_as_of(self):
        """Issue #19: start "data as of" at the date the bank data was collected (kept if the user typed another)."""
        current = self.v["asof"].get().strip()
        if current in ("", getattr(self, "_auto_as_of", "")):
            self._auto_as_of = self.ctl.data_as_of() or ""
            self.v["asof"].set(self._auto_as_of)

    def set_default_appraisal(self):
        """Issue #8: start the appraisal fee at the banks' own typical amount (average of their free-appraisal
        promotions), unless the user already typed a value."""
        current = self.v["appraisal"].get().strip().replace(",", "")
        if current in ("", "0", "0.0", getattr(self, "_auto_appraisal", "")):
            value = self.ctl.default_appraisal_fee()
            self._auto_appraisal = f"{value:.0f}"
            self.v["appraisal"].set(self._auto_appraisal)

    def open_crud(self):
        CrudWindow(self, self.ctl, self.status)

    def open_insights(self):
        if self.ctl.package_count() == 0:
            messagebox.showinfo("Insight", "กรุณา Import ข้อมูลธนาคารก่อน")
            return
        InsightWindow(self, self.ctl)

    def backup(self):
        path = filedialog.asksaveasfilename(defaultextension=".sql", initialfile=self.ctl.default_backup_name(),
                                            filetypes=[("SQL dump", "*.sql")])
        if path:
            self.ctl.backup(path)
            messagebox.showinfo("Backup สำเร็จ", f"บันทึกฐานข้อมูลเป็นไฟล์ข้อความ\n{path}")

    def open_log(self):
        LogWindow(self, self.ctl)

    # -- borrower input ----------------------------------------------------------
    def signature(self):
        """The borrower data on screen, for "has it changed since it was saved or loaded?" (DB4).
        Calculation assumptions are not borrower data, so changing them never asks to save a new borrower,
        and values are compared after conversion, so 2,500,000 and 2500000 are the same."""
        f = self.form()
        flags = (f["has_multi"], f["has_retention"])
        try:
            return tuple(sorted(check_borrower_form(f).items())) + flags
        except InputError:
            return tuple(f[k] for k in FIELDS if k not in COST_KEYS) + flags

    def form(self) -> dict:
        data = {k: self.v[k].get().strip() for k in FIELDS}
        data["has_multi"], data["has_retention"] = self.multi_var.get(), self.ret_var.get()
        return data

    def save_case(self):
        try:
            bid = self.ctl.save_borrower(self.form())
        except InputError as exc:
            messagebox.showerror("ข้อมูลไม่ถูกต้อง", str(exc), parent=self)
            return None
        except Exception as exc:
            messagebox.showerror("บันทึกไม่สำเร็จ", "บันทึกข้อมูลผู้กู้ไม่สำเร็จ\n" + self.ctl.db.explain_error(exc, "borrowers"),
                                 parent=self)
            return None
        self.borrower_id, self.saved_signature = bid, self.signature()
        self.status.set(f"บันทึกผู้กู้ ID {bid} แล้ว")
        return bid

    def open_loader(self):
        BorrowerLoader(self, self.ctl, self.load_borrower)

    def load_borrower(self, borrower_id):
        data = self.ctl.load_borrower(borrower_id)
        for k, v in data["fields"].items():
            self.v[k].set(v)
        self.multi_var.set(data["has_multi"])
        self.ret_var.set(data["has_retention"])
        self.toggle()
        self.borrower_id, self.saved_signature = borrower_id, self.signature()
        self.status.set(f"โหลดผู้กู้ ID {borrower_id} แล้ว")

    # -- analysis ----------------------------------------------------------------
    def cost_inputs(self) -> CostInputs:
        """Calculation assumptions as int/float; raises InputError (Thai message) if a value is wrong."""
        c = check_cost_form(self.form(), self.use_holding.get())
        return CostInputs(comparison_months=c["horizon"], new_term_months=c["term"],
                          mortgage_fee_percent=c["mort"], stamp_duty_percent=c["stamp"],
                          appraisal_fee_baht=c["appraisal"],
                          mrta_premium_baht=0.0 if self.no_mrta.get() else c["mrta"],
                          exclude_mrta_required=self.no_mrta.get(),
                          as_of_date=c["asof"] or self.ctl.data_as_of())

    def analyze(self):
        if self.ctl.package_count() == 0:
            messagebox.showinfo("ยังไม่มีข้อมูล", "กรุณา Import ข้อมูลธนาคารก่อน")
            return
        # Check every field first, so nothing is saved or calculated from a wrong value (DB3).
        problems = []
        for check in (lambda: check_borrower_form(self.form(), set(self.ctl.bank_codes())), self.cost_inputs):
            try:
                check()
            except InputError as exc:
                problems += exc.problems
        if problems:
            messagebox.showerror("ข้อมูลไม่ถูกต้อง", str(InputError(problems)), parent=self)
            return
        inputs = self.cost_inputs()
        temporary = None
        if self.borrower_id is None:
            if self.save_case() is None:          # a new borrower is saved, as before
                return
        elif self.signature() != self.saved_signature:
            choice = ChangedBorrowerDialog(self, self.borrower_id).result
            if choice is None:
                return
            if choice == "new" and self.save_case() is None:
                return
            if choice == "update" and not self.update_case():
                return
            if choice == "temp":
                temporary = self.form()
        self.analyze_btn.state(["disabled"])
        self.config(cursor="watch")
        self.status.set("กำลังคำนวณ...")
        threading.Thread(target=self._worker, args=(self.borrower_id, inputs, temporary), daemon=True).start()

    def update_case(self) -> bool:
        try:
            self.ctl.update_borrower(self.borrower_id, self.form())
        except InputError as exc:
            messagebox.showerror("ข้อมูลไม่ถูกต้อง", str(exc), parent=self)
            return False
        except Exception as exc:
            messagebox.showerror("บันทึกไม่สำเร็จ", "อัปเดตข้อมูลผู้กู้ไม่สำเร็จ\n" + self.ctl.db.explain_error(exc, "borrowers"),
                                 parent=self)
            return False
        self.saved_signature = self.signature()
        self.status.set(f"อัปเดตผู้กู้ ID {self.borrower_id} แล้ว")
        return True

    def _worker(self, bid, inputs, temporary=None):
        try:
            if temporary is not None:
                run_id, rows = self.ctl.analyze_unsaved(temporary, inputs)
            else:
                run_id, rows = self.ctl.analyze(bid, inputs)
            self.after(0, lambda: self.analysis_done(run_id, rows, inputs))
        except Exception as exc:
            error, detail = self.ctl.db.explain_error(exc), traceback.format_exc()
            self.after(0, lambda: self.analysis_failed(error, detail))

    def analysis_failed(self, error, detail):
        self.analyze_btn.state(["!disabled"])
        self.config(cursor="")
        print(detail)
        messagebox.showerror("วิเคราะห์ไม่สำเร็จ", error, parent=self)

    def analysis_done(self, run_id, rows, inputs):
        self.analyze_btn.state(["!disabled"])
        self.config(cursor="")
        self.all_rows = [r for r in rows if r.eligible]
        self.run_inputs = inputs
        self.detail.set(DETAIL_HINT)   # P7: the detail of the previous run no longer applies
        rejected = self.ctl.last_rejected()
        self.fill_rejected(rejected)
        visible = self.all_rows
        best = visible[0] if visible else None
        practical = practical_best(visible)
        lines = []
        if best:
            lines.append(f"อันดับต้นทุน 1: {best.code} ({best.bank}) ต้นทุน {best.cost:,.0f} บาท ใน {inputs.comparison_months} เดือน "
                         f"| ค่างวดเดือนแรก {best.first_payment:,.0f} สูงสุด {best.max_payment:,.0f} | BE {best.be or '-'} เดือน")
            if practical is not None and practical is not best:
                lines.append(f"คำแนะนำเชิงปฏิบัติ: {practical.code} ({practical.bank}) ต้นทุนเพิ่ม {practical.cost - best.cost:,.0f} บาท "
                             f"แต่ใช้เงินเริ่มต้นเพียง {practical.upfront:,.0f} บาท")
            if best.warnings:
                lines.append("ข้อควรระวังของอันดับ 1: " + "; ".join(best.warnings))
        refinance_ok = [r for r in visible if r.scenario == "REFINANCE"]
        if not refinance_ok:
            top = most_common_reasons(rejected)
            current = next((r for r in rows if r.scenario == "CURRENT"), None)
            bank = current.bank if current else "ธนาคารเดิม"
            lines.append(f"ไม่มีแพ็กเกจรีไฟแนนซ์ที่ผ่านเงื่อนไข" + (f" (เหตุผลที่พบบ่อย: {top})" if top else "")
                         + f" ลองขอข้อเสนอ Retention จาก {bank} แล้วกรอกในช่อง Retention เพื่อเปรียบเทียบ")
        if inputs.exclude_mrta_required:   # P6
            dropped = sum("เลือกไม่ทำ MRTA" in why for _, _, why in rejected)
            lines.append(f"เลือกไม่ทำ MRTA: ตัดแพ็กเกจที่บังคับทำประกันออก {dropped} แพ็กเกจ")
        collected = self.ctl.data_as_of()
        as_of = inputs.as_of_date or collected
        lines.append(f"ใช้แพ็กเกจและโปรโมชั่นที่ยังไม่หมดอายุ ณ {thai_date(as_of)} (ข้อมูลธนาคารเก็บระหว่าง {self.ctl.data_collected_text()})"
                     + (" อัตราของธนาคารอาจเปลี่ยนไปแล้ว ตรวจกับธนาคารก่อนตัดสินใจ" if collected and as_of > collected else ""))
        lines.append(f"ผ่านเงื่อนไข {len(visible)} ทางเลือก (รีไฟแนนซ์ {len(refinance_ok)} ทางเลือกจาก "
                     f"{len({r.bank for r in refinance_ok})} ธนาคาร) "
                     f"| ไม่ผ่าน {len(rejected)} แพ็กเกจ (ดูเหตุผลในแท็บ \"ไม่ผ่านเงื่อนไข\") | "
                     + (f"บันทึกเป็น analysis_id {run_id}" if run_id is not None else "คำนวณอย่างเดียว ไม่ได้บันทึก"))
        self.summary.config(text="\n".join(lines))
        self.show_best_per_bank()
        self.status.set(f"วิเคราะห์เสร็จ: {len(visible)} ทางเลือกผ่านเงื่อนไข")

    # -- result views (P9): one row per bank by default, all options on request -------------
    def show_best_per_bank(self):
        seen, rows = set(), []
        for r in self.all_rows:                   # already sorted by rank
            key = r.bank if r.scenario == "REFINANCE" else r.scenario
            if key not in seen:
                seen.add(key)
                rows.append(r)
        self.fill_results(rows, f"มุมมอง: ธนาคารละ 1 แถว (ทางเลือกที่ต้นทุนต่ำสุดของแต่ละธนาคาร) {len(rows)} แถว "
                                f"จากทั้งหมด {len(self.all_rows)} ทางเลือก")

    def show_all_options(self):
        self.fill_results(self.all_rows, f"มุมมอง: ทุกทางเลือก {len(self.all_rows)} แถว")

    def show_bank_options(self):
        sel = self.results.selection()
        if not sel:
            messagebox.showinfo("เลือกธนาคาร", "คลิกแถวของธนาคารที่ต้องการในตารางก่อน", parent=self)
            return
        bank = self.view_rows[int(sel[0][1:])].bank
        rows = [r for r in self.all_rows if r.bank == bank and r.scenario == "REFINANCE"]
        self.fill_results(rows, f"มุมมอง: ทุกทางเลือกของ {bank} {len(rows)} แถว (อันดับในคอลัมน์แรกคืออันดับรวมทุกธนาคาร)")

    def fill_results(self, rows, caption):
        self.view_rows = self.last = rows
        self.view_label.config(text=caption)
        labels = practical_labels(self.all_rows)
        self.results.delete(*self.results.get_children())
        for i, r in enumerate(rows):
            tags = ("best",) if r.rank == 1 else (("warn",) if r.warnings else ())
            self.results.insert("", "end", iid=f"r{i}", tags=tags, values=(
                r.rank, r.code + (" (รวมหนี้)" if r.name.endswith("(รวมหนี้อเนกประสงค์ในวงเงินเดียว)") else ""), r.bank, pct(r.avg_rate_3y), pct(r.rate_month_37), f"{r.first_payment:,.0f}", f"{r.max_payment:,.0f}", f"{r.interest:,.0f}",
                f"{r.upfront:,.0f}", f"{r.cost:,.0f}", r.be or "-", labels.get(id(r), ""), "; ".join(r.warnings)))
        self.detail.set(DETAIL_HINT)
        self.draw_charts(rows)

    def draw_charts(self, rows):
        """All four charts show the options of the current table view (P9), named by the bank's real
        package names (not codes) in full, so no two bars or lines carry the same label."""
        months = self.run_inputs.comparison_months if self.run_inputs else ""
        current = next((r for r in self.all_rows if r.scenario == "CURRENT"), None)
        top = rows[:CHART_BARS]
        if current is not None and current not in top:   # keep the current contract as the baseline bar
            top = rows[:CHART_BARS - 1] + [current]
        labels = distinct_labels([option_label(r) for r in top], [r.code for r in top])
        colors = [SCENARIO_COLORS[r.scenario] for r in top]
        self.pay_chart.after(60, lambda: self.pay_chart.draw(labels, [r.first_payment for r in top],
                                                             "ค่างวดเดือนแรก (บาท)", colors=colors))
        self.cost_chart.after(60, lambda: self.cost_chart.draw(labels, [r.cost for r in top],
                                                               f"ต้นทุนรวมใน {months} เดือน (บาท)", colors=colors))
        # line charts: the current contract (always, as the baseline) + the first options of this view
        lines_for = ([current] if current else []) + [r for r in rows if r.scenario != "CURRENT"][:CHART_LINES]
        names = distinct_labels([option_label(r) for r in lines_for], [r.code for r in lines_for])
        line_colors, k = [], 0
        for r in lines_for:
            if r.scenario == "REFINANCE":
                line_colors.append(LINE_COLORS[k % len(LINE_COLORS)])
                k += 1
            else:
                line_colors.append(SCENARIO_COLORS[r.scenario])
        dashes = [r.scenario == "CURRENT" for r in lines_for]
        self.bal_chart.after(60, lambda: self.bal_chart.draw(
            [(nm, [s["balance"] for s in r.schedule]) for nm, r in zip(names, lines_for)],
            "ยอดหนี้คงเหลือรายเดือน", colors=line_colors, dashes=dashes))
        self.be_chart.after(60, lambda: self.be_chart.draw(
            [(nm, [s["burden"] for s in r.schedule]) for nm, r in zip(names, lines_for)],
            "ภาระสะสม (ค่างวดสะสม + ยอดหนี้ + ค่าใช้จ่ายเริ่มต้น): เส้นที่ตัดลงใต้เส้นประ (สัญญาเดิม) คือจุดคุ้มทุน",
            colors=line_colors, dashes=dashes))

    def fill_rejected(self, rejected):
        self.rejected_tree.delete(*self.rejected_tree.get_children())
        for i, (bank, code, reason) in enumerate(rejected):
            self.rejected_tree.insert("", "end", iid=f"x{i}", values=(bank, code, reason))

    def show_detail(self, _=None):
        """P13: reason, warnings, itemised upfront cost and clawback conditions of the selected option."""
        sel = self.results.selection()
        if not sel:
            return
        r = self.last[int(sel[0][1:])]
        lines = [f"{r.code}: {r.name} | {r.reason} | BE เทียบสัญญาเดิม: {r.be or 'ไม่พบในช่วงวิเคราะห์'}"]
        d = r.upfront_detail
        if d and "costs" in d:
            names = {"mortgage_fee": "ค่าจดจำนอง", "stamp_duty": "อากรแสตมป์", "appraisal": "ค่าประเมิน", "mrta": "ค่าเบี้ย MRTA"}
            parts = [f"{names[k]} {v:,.0f}" for k, v in d["costs"].items()]
            parts += [f"หัก{names[k]}ฟรี −{v:,.0f}" for k, v in d["offsets"].items() if v]
            if d["cash"]:
                parts.append(f"cashback −{d['cash']:,.0f}")
            lines.append("ค่าใช้จ่ายเริ่มต้น: " + " | ".join(parts) + f" | สุทธิ {d['net']:,.0f} บาท")
            if d["clawbacks"]:
                lines.append("เงื่อนไขเรียกคืน: " + "; ".join(d["clawbacks"]))
        elif d:
            lines.append(f"ค่าใช้จ่ายเริ่มต้น: ค่าธรรมเนียม {d['retention_fee']:,.0f} | cashback −{d['cash']:,.0f} "
                         f"| สุทธิ {d['net']:,.0f} บาท")
        if r.warnings:
            lines.append("ข้อควรระวัง: " + "; ".join(r.warnings))
        self.detail.set("\n".join(lines))

    def export_csv(self):
        if not self.all_rows:
            messagebox.showinfo("Export", "ยังไม่มีผลการวิเคราะห์")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="analysis_results.csv",
                                            filetypes=[("CSV", "*.csv")])
        if path:
            self.ctl.export_results_csv(self.all_rows, path)   # every eligible option, not only the rows on screen
            self.status.set(f"Export แล้ว: {path}")


DETAIL_HINT = "เลือกทางเลือกในตารางเพื่อดูรายละเอียดค่าใช้จ่ายเริ่มต้นและข้อควรระวัง"


def most_common_reasons(rejected, n=2):
    """The most frequent reasons in the rejected list, shortened, for the summary line (R4)."""
    from collections import Counter
    keys = Counter()
    for _, _, reason in rejected:
        for part in reason.replace("สินเชื่อบ้าน: ", "").replace("สินเชื่ออเนกประสงค์: ", "").split(" | "):
            keys[part.split(" เกิน")[0].split(" ต่ำกว่า")[0].strip()] += 1
    return ", ".join(k for k, _ in keys.most_common(n))


def pct(x):
    return "-" if x is None else f"{x:.2f}%"


def practical_labels(rows):
    """Plain-language labels; the financial rank itself is not changed."""
    if not rows:
        return {}
    min_cost = min(r.cost for r in rows)
    close = max(1000.0, min_cost * 0.001)
    min_pay = min(r.first_payment for r in rows)
    min_up = min(r.upfront for r in rows)
    bes = [r.be for r in rows if r.be is not None]
    min_be = min(bes) if bes else None
    out = {}
    for r in rows:
        parts, gap = [], r.cost - min_cost
        if abs(gap) < 0.01:
            parts.append("ต้นทุนรวมต่ำที่สุด")
        elif gap <= close:
            parts.append(f"ต้นทุนใกล้อันดับ 1 (+{gap:,.0f})")
        if abs(r.first_payment - min_pay) < 0.01:
            parts.append("ค่างวดต่ำที่สุด")
        if abs(r.upfront - min_up) < 0.01:
            parts.append("เงินเริ่มต้นต่ำที่สุด")
        if min_be is not None and r.be == min_be:
            parts.append("คืนทุนเร็วที่สุด")
        out[id(r)] = " | ".join(parts)
    return out


def practical_best(rows):
    """Among options whose cost is practically tied with rank 1, prefer the lowest upfront cash."""
    if not rows:
        return None
    ranked = sorted(rows, key=lambda r: r.cost)
    close = max(1000.0, ranked[0].cost * 0.001)
    tied = [r for r in ranked if r.cost - ranked[0].cost <= close]
    return min(tied, key=lambda r: (r.upfront, r.be or 10**6, r.first_payment))


class ChangedBorrowerDialog(tk.Toplevel):
    """Asked when the screen differs from the borrower that was saved or loaded (DB4).
    result: "update", "new", "temp" or None (cancel)."""

    CHOICES = [
        ("update", "อัปเดตผู้กู้เดิม", "แก้ข้อมูลผู้กู้ ID {bid} ให้ตรงกับหน้าจอ แล้ววิเคราะห์ "
                                      "(ผลวิเคราะห์ครั้งก่อนยังอยู่ แต่คำนวณจากข้อมูลเดิม)"),
        ("new", "บันทึกเป็นผู้กู้ใหม่", "เก็บผู้กู้ ID {bid} ไว้ตามเดิม และบันทึกหน้าจอนี้เป็นผู้กู้รายใหม่"),
        ("temp", "คำนวณโดยไม่บันทึก", "ลองตัวเลขดูเฉย ๆ ไม่เพิ่มหรือแก้ข้อมูลในฐานข้อมูล"),
    ]

    def __init__(self, master, bid):
        super().__init__(master)
        self.result = None
        self.title("ข้อมูลผู้กู้เปลี่ยน")
        self.transient(master)
        self.resizable(False, False)
        box = ttk.Frame(self, padding=14)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text=f"ข้อมูลบนหน้าจอต่างจากผู้กู้ ID {bid} ที่บันทึกไว้ ต้องการทำอย่างไร?",
                  font=(FONT, 11, "bold")).pack(anchor="w", pady=(0, 10))
        for key, text, note in self.CHOICES:
            row = ttk.Frame(box)
            row.pack(fill="x", pady=3)
            ttk.Button(row, text=text, width=20, command=lambda k=key: self.pick(k)).pack(side="left")
            ttk.Label(row, text=note.format(bid=bid), wraplength=430, foreground="#444").pack(side="left", padx=8)
        ttk.Button(box, text="ยกเลิก", command=self.destroy).pack(anchor="e", pady=(10, 0))
        self.bind("<Escape>", lambda e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.update_idletasks()
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_width()) // 2
        y = master.winfo_rooty() + (master.winfo_height() - self.winfo_height()) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self.grab_set()
        self.wait_window()

    def pick(self, key):
        self.result = key
        self.destroy()


class BorrowerLoader(tk.Toplevel):
    def __init__(self, master, controller, on_choose):
        super().__init__(master)
        self.title("เลือกผู้กู้ที่บันทึกไว้")
        self.geometry("1000x520")
        self.ctl, self.on_choose = controller, on_choose
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="ค้นหา:").pack(side="left")
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *a: self.refresh())
        ttk.Entry(top, textvariable=self.search, width=35).pack(side="left", padx=6)
        box, self.tree = scrolled_tree(self, height=14)
        box.pack(fill="both", expand=True, padx=10)
        self.tree.bind("<Double-1>", lambda e: self.choose())
        bar = ttk.Frame(self, padding=10)
        bar.pack(fill="x")
        ttk.Button(bar, text="โหลดข้อมูลผู้กู้", command=self.choose).pack(side="right", padx=4)
        ttk.Button(bar, text="ยกเลิก", command=self.destroy).pack(side="right")
        self.refresh()

    def refresh(self):
        cols, rows = self.ctl.search_borrowers(self.search.get().strip())
        self.tree.delete(*self.tree.get_children())
        self.tree["columns"] = cols
        for c in cols:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=130, anchor="center")
        for r in rows:
            self.tree.insert("", "end", iid=str(r[0]), values=[("" if v is None else v) for v in r])

    def choose(self):
        sel = self.tree.selection()
        if sel:
            self.on_choose(int(sel[0]))
            self.destroy()


class LogWindow(tk.Toplevel):
    """Reads logs/app.log (text file) back into the program."""

    def __init__(self, master, controller):
        super().__init__(master)
        self.title("Activity log (logs/app.log)")
        self.geometry("1100x600")
        self.ctl = controller
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="หมวด:").pack(side="left")
        self.cat = tk.StringVar(value="ทั้งหมด")
        box = ttk.Combobox(top, textvariable=self.cat, width=14, state="readonly",
                           values=["ทั้งหมด", "IMPORT", "CHECK", "CRUD", "ANALYSIS", "INSIGHT", "SNAPSHOT", "EXPORT", "BACKUP", "ERROR", "SCHEMA"])
        box.pack(side="left", padx=6)
        box.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Button(top, text="Refresh", command=self.refresh).pack(side="left")
        self.counts = ttk.Label(top, text="")
        self.counts.pack(side="right")
        self.txt = tk.Text(self, wrap="word", font=(FONT, 9))
        self.txt.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.refresh()

    def refresh(self):
        cat = None if self.cat.get() == "ทั้งหมด" else self.cat.get()
        lines = self.ctl.read_log(category=cat)
        self.txt.config(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", "\n".join(lines) or "(ยังไม่มีบันทึก)")
        self.txt.see("end")
        self.txt.config(state="disabled")
        self.counts.config(text="  ".join(f"{k}={v}" for k, v in self.ctl.log_summary().items()))
