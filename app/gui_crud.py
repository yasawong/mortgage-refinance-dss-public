"""CRUD window: one tab per table with Create / Read (search) / Update / Delete / Disable.

Form fields follow the database schema:
- labels and column headings are Thai (labels.py), the column name stays in the status line for the team (DB11);
- foreign keys and CHECK ... IN (...) columns are drop-down lists of allowed values (DB8);
- AUTO_INCREMENT keys and created_at / analysis_date are filled by MySQL and shown read-only (DB9);
- numbers show with thousands separators, but the edit boxes keep full precision so Update never rounds data (DB10);
- every message box belongs to this window (DB12)."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from .database import ALL_TABLES, PRIMARY_KEYS, DbError
from .gui_widgets import FONT, number_text, scrolled_tree
from .labels import column_label, table_label

READ_ONLY = {"analysis_runs", "analysis_results"}  # written by the engine; delete only
AUTO_KEYS = {"borrower_id", "loan_id", "retention_id", "analysis_id", "result_id"}   # AUTO_INCREMENT
AUTO_TIMES = {"created_at", "analysis_date"}                                         # DEFAULT CURRENT_TIMESTAMP
TAB_NAMES = {  # short Thai tab names, so all 13 tabs fit the window (the header shows the full name)
    "borrowers": "ผู้กู้", "existing_loans": "สินเชื่อเดิม", "retention_offers": "Retention", "banks": "ธนาคาร",
    "reference_rates": "อัตราอ้างอิง", "package_groups": "กลุ่มแพ็กเกจ", "refinance_packages": "แพ็กเกจ",
    "package_interest_tiers": "ดอกเบี้ยรายช่วง", "package_promotions": "โปรโมชั่น",
    "package_eligibility_rules": "เงื่อนไขผู้กู้", "historical_package_rates": "ประวัติอัตรา",
    "analysis_runs": "รอบวิเคราะห์", "analysis_results": "ผลวิเคราะห์",
}


class CrudTab(ttk.Frame):
    def __init__(self, parent, controller, table, status_var):
        super().__init__(parent, padding=10)
        self.ctl, self.table, self.status = controller, table, status_var
        self.pk = PRIMARY_KEYS[table]
        self.meta = {c["name"]: c for c in controller.db.columns(table)}
        self.cols = list(self.meta)
        self.key_cols = {self.pk} | {fk["from"] for fk in controller.db.foreign_keys(table)}
        self.auto_cols = {c for c in self.cols if (c == self.pk and c in AUTO_KEYS) or c in AUTO_TIMES}
        self.has_active = "active_status" in self.cols
        self.vars: dict[str, tk.StringVar] = {}
        self.boxes: dict[str, ttk.Combobox] = {}
        self.buttons: dict[str, ttk.Button] = {}
        self.selected = None
        self._build()
        self.refresh()

    # -- layout --------------------------------------------------------------
    def _required(self, col: str) -> bool:
        m = self.meta[col]
        return bool(m["notnull"]) and m["dflt_value"] is None and col not in self.auto_cols

    def _build(self):
        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text=f"ตาราง{table_label(self.table)} ({self.table})",
                  font=(FONT, 12, "bold")).pack(side="left")
        self.search = tk.StringVar()
        ent = ttk.Entry(top, textvariable=self.search, width=28)
        ent.pack(side="right")
        ent.bind("<Return>", lambda e: self.refresh())
        ttk.Button(top, text="ค้นหา", command=self.refresh).pack(side="right", padx=4)

        form = ttk.LabelFrame(self, text="ข้อมูล  (* = ต้องกรอก, ช่องพื้นเทา = ระบบใส่ให้ แก้ไม่ได้, ช่องว่าง = ไม่มีข้อมูล)",
                              padding=8)
        form.pack(fill="x", pady=8)
        choices = self.ctl.db.column_choices(self.table)
        for i, c in enumerate(self.cols):
            text = column_label(self.table, c) + (" *" if self._required(c) else "")
            lab = ttk.Label(form, text=text)
            lab.grid(row=(i // 4) * 2, column=i % 4, sticky="w", padx=3)
            var = tk.StringVar()
            self.vars[c] = var
            if c in self.auto_cols:
                w = ttk.Entry(form, textvariable=var, width=26, state="readonly", style="Auto.TEntry")
            elif c in choices:
                options = list(choices[c])
                if not self.meta[c]["notnull"] or self.meta[c]["dflt_value"] is not None:
                    options = [""] + options          # blank = NULL or "use the default"
                w = ttk.Combobox(form, textvariable=var, values=options, width=24, state="readonly", height=15)
                self.boxes[c] = w
            else:
                w = ttk.Entry(form, textvariable=var, width=26)
            w.grid(row=(i // 4) * 2 + 1, column=i % 4, sticky="ew", padx=3, pady=(0, 5))
            for widget in (lab, w):   # column name and type in the status bar, for the team
                widget.bind("<Enter>", lambda e, c=c: self.status.set(
                    f"{self.table}.{c}  [{self.meta[c]['type']}]" + ("  PK" if c == self.pk else "")))
        for i in range(4):
            form.columnconfigure(i, weight=1)

        bar = ttk.Frame(self)
        bar.pack(fill="x")
        buttons = [("create", "เพิ่ม (Create)", self.on_create), ("update", "แก้ไข (Update)", self.on_update),
                   ("delete", "ลบ (Delete)", self.on_delete)]
        if self.has_active:
            buttons += [("disable", "ปิดใช้งาน (Disable)", lambda: self.set_active(0)),
                        ("enable", "เปิดใช้งาน (Enable)", lambda: self.set_active(1))]
        buttons += [("clear", "ล้างฟอร์ม", self.clear), ("refresh", "โหลดใหม่", self.refresh)]
        for key, text, cmd in buttons:
            b = ttk.Button(bar, text=text, command=cmd)
            if self.table in READ_ONLY and key in ("create", "update", "disable", "enable"):
                b.state(["disabled"])
            b.pack(side="left", padx=3)
            self.buttons[key] = b
        if self.table in READ_ONLY:
            ttk.Label(bar, text="ตารางนี้ระบบบันทึกจากการวิเคราะห์ ลบได้อย่างเดียว",
                      foreground="#666").pack(side="left", padx=8)
        self.count_label = ttk.Label(bar, text="")
        self.count_label.pack(side="right")

        box, self.tree = scrolled_tree(self, height=14)
        box.pack(fill="both", expand=True, pady=8)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

    # -- read ----------------------------------------------------------------
    def cell_text(self, col: str, value, exact: bool = False) -> str:
        """Keys stay as typed (no 1,234); other numbers get separators; NULL is blank."""
        if value is None:
            return ""
        if col in self.key_cols or isinstance(value, str):
            return str(value)
        return number_text(value, exact)

    def refresh(self):
        cols, rows, total = self.ctl.db.list_rows(self.table, self.search.get().strip())
        self.tree.delete(*self.tree.get_children())
        self.tree["columns"] = cols
        for c in cols:
            self.tree.heading(c, text=column_label(self.table, c))
            numeric = self.meta[c]["type"] in ("INT", "DOUBLE", "TINYINT") and c not in self.key_cols
            self.tree.column(c, width=130, anchor="e" if numeric else "w")
        self._rows = {}
        for r in rows:
            iid = self.tree.insert("", "end", values=[self.cell_text(c, r[c]) for c in cols])
            self._rows[iid] = r                   # the real values, for the edit form and the key
        self.count_label.config(text=f"แสดง {len(rows)} จาก {total} แถว")
        self.status.set(f"{table_label(self.table)} ({self.table}): {total} แถว")
        self.refresh_choices()

    def refresh_choices(self):
        """Parent keys change when rows are added elsewhere, so reload the drop-down lists."""
        choices = self.ctl.db.column_choices(self.table)
        for c, box in self.boxes.items():
            options = list(choices.get(c, []))
            if not self.meta[c]["notnull"] or self.meta[c]["dflt_value"] is not None:
                options = [""] + options
            box["values"] = options

    def values(self) -> dict:
        return {c: v.get() for c, v in self.vars.items()}

    def on_select(self, _=None):
        sel = self.tree.selection()
        if not sel:
            return
        row = self._rows.get(sel[0])
        self.selected = row[self.pk]
        for c in self.cols:
            self.vars[c].set(self.cell_text(c, row[c], exact=True))

    def clear(self):
        self.selected = None
        for v in self.vars.values():
            v.set("")

    # -- write ---------------------------------------------------------------
    def _run(self, title, fn):
        try:
            fn()
        except (DbError, ValueError) as exc:
            messagebox.showerror(title, self.ctl.db.explain_error(exc, self.table), parent=self)
            return False
        self.refresh()
        return True

    def on_create(self):
        values = {c: v for c, v in self.values().items() if c not in self.auto_cols}
        if self._run("เพิ่มข้อมูลไม่สำเร็จ", lambda: self.ctl.db.insert_row(self.table, values)):
            self.status.set(f"เพิ่มข้อมูลในตาราง{table_label(self.table)}แล้ว")

    def on_update(self):
        if self.selected is None:
            messagebox.showinfo("แก้ไขข้อมูล", "เลือกแถวที่ต้องการแก้ไขก่อน", parent=self)
            return
        values = {c: v for c, v in self.values().items() if c not in AUTO_TIMES}
        if self._run("แก้ไขข้อมูลไม่สำเร็จ", lambda: self.ctl.db.update_row(self.table, self.selected, values)):
            self.status.set(f"แก้ไข {self.pk} = {self.selected} แล้ว")

    def on_delete(self):
        if self.selected is None:
            messagebox.showinfo("ลบข้อมูล", "เลือกแถวที่ต้องการลบก่อน", parent=self)
            return
        children = self.ctl.cascade_children(self.table)
        note = (f"\nข้อมูลในตาราง {', '.join(table_label(t) for t in children)} ที่อ้างอิงแถวนี้จะถูกลบด้วย"
                if children else "")
        if not messagebox.askyesno("ยืนยันการลบ",
                                   f"ลบแถว {column_label(self.table, self.pk)} = {self.selected} "
                                   f"จากตาราง{table_label(self.table)}?{note}", parent=self):
            return
        removed = {}

        def go():
            removed.update(self.ctl.db.delete_row(self.table, self.selected))
        if self._run("ลบข้อมูลไม่สำเร็จ", go):
            self.clear()
            if removed:
                messagebox.showinfo("ลบแล้ว", "\n".join(f"{table_label(t)}: {n} แถว" for t, n in removed.items()),
                                    parent=self)

    def set_active(self, active):
        if self.selected is None:
            messagebox.showinfo("เปิดหรือปิดใช้งาน", "เลือกแถวก่อน", parent=self)
            return
        self._run("แก้ไขข้อมูลไม่สำเร็จ", lambda: self.ctl.db.set_active(self.table, self.selected, active))


class CrudWindow(tk.Toplevel):
    def __init__(self, master, controller, status_var, first_table=None):
        super().__init__(master)
        self.title("จัดการฐานข้อมูล (CRUD)")
        self.geometry("1320x780")
        style = ttk.Style(self)
        style.configure("Auto.TEntry", fieldbackground="#e4e7eb", foreground="#555555")
        style.map("Auto.TEntry", fieldbackground=[("readonly", "#e4e7eb")])
        style.map("TCombobox", fieldbackground=[("readonly", "white")], selectbackground=[("readonly", "white")],
                  selectforeground=[("readonly", "black")])
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True)
        order = ("borrowers", "existing_loans", "retention_offers") + tuple(
            t for t in ALL_TABLES if t not in ("borrowers", "existing_loans", "retention_offers"))
        for t in order:
            tab = CrudTab(nb, controller, t, status_var)
            nb.add(tab, text=TAB_NAMES.get(t, table_label(t)))
            if t == first_table:
                nb.select(tab)
