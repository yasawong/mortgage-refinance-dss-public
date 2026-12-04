"""First-run window: MySQL connection settings.

Shown when db_config.ini does not exist yet or the saved settings no longer work. The user
types the settings once; the program tests them, creates the database if needed and saves
them to db_config.ini on this computer (the file is in .gitignore, so it is never committed).
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .config import DbConfig, save_db_config
from .database import ConnectionProblem, Database
from .gui_widgets import FONT, NAVY

FIELDS = [("host", "Host", False), ("port", "Port", False), ("user", "User", False),
          ("password", "Password", True), ("database", "ชื่อฐานข้อมูล", False)]


def ask_connection(initial: DbConfig | None = None, error: str | None = None) -> DbConfig | None:
    """Return working settings (already saved), or None if the user closes the window."""
    initial = initial or DbConfig()
    root = tk.Tk()
    root.title("ตั้งค่าการเชื่อมต่อ MySQL")
    root.resizable(False, False)
    result: dict = {}

    frame = ttk.Frame(root, padding=16)
    frame.pack(fill="both", expand=True)
    tk.Label(frame, text="เชื่อมต่อฐานข้อมูล MySQL", fg=NAVY, font=(FONT, 14, "bold")).grid(
        row=0, column=0, columnspan=2, sticky="w")
    tk.Label(frame, justify="left", wraplength=420, font=(FONT, 10),
             text="กรอกครั้งเดียว โปรแกรมจะสร้างฐานข้อมูลและตารางให้เอง และบันทึกค่าไว้ใน db_config.ini "
                  "บนเครื่องนี้เท่านั้น (ไม่ขึ้น GitHub)").grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 10))
    entries = {}
    for i, (key, label, secret) in enumerate(FIELDS, start=2):
        ttk.Label(frame, text=label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 10))
        e = ttk.Entry(frame, width=32, show="*" if secret else "")
        e.insert(0, str(getattr(initial, key)))
        e.grid(row=i, column=1, sticky="we", pady=3)
        entries[key] = e
    msg = tk.Label(frame, text=error or "", fg="#B00020", justify="left", wraplength=420, font=(FONT, 10))
    msg.grid(row=len(FIELDS) + 2, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def connect():
        try:
            cfg = DbConfig(host=entries["host"].get().strip() or "localhost",
                           port=int(entries["port"].get().strip() or 3306),
                           user=entries["user"].get().strip(), password=entries["password"].get(),
                           database=entries["database"].get().strip() or "refinance_dss")
        except ValueError:
            msg.config(text="Port ต้องเป็นตัวเลข")
            return
        msg.config(text="กำลังเชื่อมต่อ...", fg="black")
        root.update_idletasks()
        try:
            Database.ensure_database(cfg)
        except ConnectionProblem as exc:
            msg.config(text=str(exc), fg="#B00020")
            return
        save_db_config(cfg)
        result["cfg"] = cfg
        root.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=len(FIELDS) + 3, column=0, columnspan=2, sticky="e", pady=(12, 0))
    ttk.Button(buttons, text="ยกเลิก", command=root.destroy).pack(side="right")
    ttk.Button(buttons, text="ทดสอบและบันทึก", command=connect).pack(side="right", padx=6)
    root.bind("<Return>", lambda e: connect())
    entries["password"].focus_set()
    root.mainloop()
    return result.get("cfg")
