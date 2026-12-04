"""Insight window: runs the SQL in analytics.py and shows table, statistics, chart and action plan."""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .gui_widgets import FONT, NAVY, BarChart, fill_tree, scrolled_tree

PLAN_KEY = "__plan__"


class InsightWindow(tk.Toplevel):
    def __init__(self, master, controller):
        super().__init__(master)
        self.ctl = controller
        self.title("Data Analytics: Insight และ Action Plan (SQL)")
        self.geometry("1380x840")
        self.insights = []
        self._build()
        self.run()

    def _build(self):
        side = tk.Frame(self, bg="white", padx=10, pady=10)
        side.pack(side="left", fill="y")
        tk.Label(side, text="Insight", bg="white", fg=NAVY, font=(FONT, 13, "bold")).pack(anchor="w")
        self.as_of_lbl = tk.Label(side, text="", bg="white", font=(FONT, 9), anchor="w")   # Issue #19
        self.as_of_lbl.pack(anchor="w")
        self.listbox = tk.Listbox(side, width=40, height=12, font=(FONT, 10), activestyle="none",
                                  selectbackground="#D9EAF7", selectforeground="black")
        self.listbox.pack(fill="y", expand=True, pady=6)
        self.listbox.bind("<<ListboxSelect>>", lambda e: self.show())
        ttk.Button(side, text="รัน SQL ใหม่ทั้งหมด", command=self.run).pack(fill="x", pady=3)
        ttk.Button(side, text="บันทึกรายงาน Insight (.txt)", command=self.export_txt).pack(fill="x", pady=3)
        ttk.Button(side, text="บันทึก snapshot อัตราวันนี้", command=self.snapshot).pack(fill="x", pady=3)

        main = ttk.Frame(self, padding=10)
        main.pack(side="left", fill="both", expand=True)
        self.title_lbl = tk.Label(main, text="", fg=NAVY, font=(FONT, 14, "bold"), anchor="w", justify="left")
        self.title_lbl.pack(fill="x")
        self.q_lbl = tk.Label(main, text="", font=(FONT, 10), anchor="w", justify="left", wraplength=900)
        self.q_lbl.pack(fill="x", pady=(0, 6))
        self.tabs = ttk.Notebook(main)
        self.tabs.pack(fill="both", expand=True)

        res = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(res, text="ผลลัพธ์จาก SQL")
        self.stats_lbl = tk.Label(res, text="", font=(FONT, 10), anchor="w", justify="left", bg="#E8F1FB", padx=8, pady=6, wraplength=1100)
        self.stats_lbl.pack(fill="x")
        box, self.tree = scrolled_tree(res, height=8)
        box.pack(fill="both", expand=True, pady=6)
        self.chart = BarChart(res, bg="white", height=280, highlightthickness=0)
        self.chart.pack(fill="both", expand=True)

        plan = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(plan, text="Finding และ Action Plan")
        self.plan_txt = tk.Text(plan, wrap="word", font=(FONT, 11), padx=10, pady=10)
        self.plan_txt.pack(fill="both", expand=True)

        sqlf = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(sqlf, text="SQL ที่ใช้")
        self.sql_txt = tk.Text(sqlf, wrap="none", font=("Courier New", 10), padx=10, pady=10)
        self.sql_txt.pack(fill="both", expand=True)

    def run(self):
        try:
            self.insights = self.ctl.run_insights()
            self.as_of_lbl.config(text=f"ข้อมูลแพ็กเกจเก็บระหว่าง {self.ctl.data_collected_text()}")
        except Exception as exc:  # show SQL errors to the user instead of crashing the window
            messagebox.showerror("Insight error", str(exc), parent=self)
            return
        self.listbox.delete(0, "end")
        for i, ins in enumerate(self.insights, 1):
            self.listbox.insert("end", f"{i}. {ins.title}")
        self.listbox.insert("end", "★ แผนปฏิบัติการรวม (เรียงตามผลกระทบ)")
        self.listbox.insert("end", "◆ รายงาน: การเปลี่ยนแปลงอัตรา (snapshot)")
        self.listbox.selection_set(0)
        self.show()

    def show(self):
        sel = self.listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        if idx == len(self.insights):
            return self.show_plan()
        if idx > len(self.insights):
            try:
                ins = self.ctl.rate_history()
            except Exception as exc:  # database problem: tell the user instead of failing silently
                return self._error("เปิดรายงาน snapshot", exc)
        else:
            ins = self.insights[idx]
        self.title_lbl.config(text=ins.title)
        self.q_lbl.config(text=f"คำถาม: {ins.question}")
        self.stats_lbl.config(text="   |   ".join(f"{k}: {v}" for k, v in ins.stats))
        fill_tree(self.tree, ins.columns, ins.rows, anchor="center")
        self.chart.after(50, lambda: self.chart.draw(ins.chart_labels, ins.chart_values, ins.chart_title))
        self._set_text(self.plan_txt, self.ctl.format_insight(ins))
        self._set_text(self.sql_txt, ins.sql.strip())
        self.tabs.tab(2, state="normal")

    def show_plan(self):
        actions = self.ctl.prioritized_actions(self.insights)
        self.title_lbl.config(text="แผนปฏิบัติการรวม เรียงตามผลกระทบโดยประมาณ")
        self.q_lbl.config(text="ผลกระทบ = บาทต่อปีต่อวงเงิน 1 ล้านบาท ประเมินจากผลของแต่ละ Insight; รายการที่ประเมินเป็นเงินไม่ได้อยู่ท้ายตาราง")
        self.stats_lbl.config(text=f"จำนวน action ทั้งหมด: {len(actions)}")
        rows = [(i, f"{a['impact_baht']:,.0f}" if a["impact_baht"] is not None else "-", a["insight"], a["action"])
                for i, a in enumerate(actions, 1)]
        fill_tree(self.tree, ["ลำดับ", "ผลกระทบ (บาท/ปี/1 ล้าน)", "Insight", "Action"], rows, anchor="w",
                  widths={"ลำดับ": 60, "ผลกระทบ (บาท/ปี/1 ล้าน)": 170, "Insight": 280, "Action": 640})
        valued = [a for a in actions if a["impact_baht"] is not None]
        self.chart.after(50, lambda: self.chart.draw([f"#{i}" for i in range(1, len(valued) + 1)],
                                                     [a["impact_baht"] for a in valued],
                                                     "ผลกระทบโดยประมาณของแต่ละ action (บาท/ปี ต่อวงเงิน 1 ล้านบาท)"))
        self._set_text(self.plan_txt, self.ctl.format_plan(actions))
        self._set_text(self.sql_txt, "")

    def _error(self, what, exc):
        messagebox.showerror("Insight error", f"{what} ไม่สำเร็จ: {exc}", parent=self)

    @staticmethod
    def _set_text(widget, text):
        widget.config(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.config(state="disabled")

    def snapshot(self):
        if not messagebox.askyesno("บันทึก snapshot", "บันทึกค่าเฉลี่ยอัตราปีที่ 1-3 และ EIR ของทุกแพ็กเกจที่ใช้งาน "
                                   "ลงตาราง historical_package_rates ด้วยวันที่วันนี้หรือไม่?", parent=self):
            return
        try:
            added = self.ctl.take_snapshot()
        except Exception as exc:
            return self._error("บันทึก snapshot", exc)
        messagebox.showinfo("บันทึกแล้ว", f"เพิ่ม {added} แถว (แพ็กเกจที่บันทึกวันนี้ไปแล้วจะไม่ซ้ำ)", parent=self)
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(len(self.insights) + 1)
        self.show()

    def export_txt(self):
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".txt", initialfile="insight_report.txt",
                                            filetypes=[("Text", "*.txt")])
        if path:
            try:
                self.ctl.export_insight_report(self.insights, path)
            except Exception as exc:  # e.g. a folder without write permission, or a database error
                return self._error("บันทึกรายงาน", exc)
            messagebox.showinfo("บันทึกแล้ว", path, parent=self)
