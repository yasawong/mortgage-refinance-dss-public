"""Shared Tkinter widgets: style constants, charts drawn on Canvas, scrollable frame, table helper."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from .chart_labels import wrap_text
from .validation import number_text

FONT = "Tahoma"
NAVY = "#173B65"
BG = "#F3F6FA"
PALETTE = ["#1F4E79", "#2E75B6", "#70AD47", "#ED7D31", "#A5A5A5", "#8064A2", "#5B9BD5", "#FFC000", "#C00000", "#264478"]
SCENARIO_COLORS = {"CURRENT": "#7F8C8D", "RETENTION": "#70AD47", "REFINANCE": "#2E75B6"}


def display(value) -> str:
    """Text for a table cell: NULL shows as blank, whole floats without .0."""
    if value is None:
        return ""
    if isinstance(value, float):   # thousands separators, never 2.5e+06 (DB10)
        return number_text(value)
    return str(value)


def fill_tree(tree: ttk.Treeview, columns, rows, widths=None, anchor="center"):
    tree.delete(*tree.get_children())
    tree["columns"] = list(columns)
    for c in columns:
        tree.heading(c, text=c)
        tree.column(c, width=(widths or {}).get(c, 120), anchor=anchor, stretch=True)
    for r in rows:
        tree.insert("", "end", values=[display(v) for v in r])


def scrolled_tree(parent, height=10):
    frame = ttk.Frame(parent)
    tree = ttk.Treeview(frame, show="headings", height=height)
    ys = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    xs = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
    tree.grid(row=0, column=0, sticky="nsew")
    ys.grid(row=0, column=1, sticky="ns")
    xs.grid(row=1, column=0, sticky="ew")
    frame.grid_rowconfigure(0, weight=1)
    frame.grid_columnconfigure(0, weight=1)
    return frame, tree


class ScrollableFrame(tk.Frame):
    """A frame with a vertical scrollbar; put widgets in .inner."""

    def __init__(self, parent, bg="white", **kw):
        super().__init__(parent, bg=bg, **kw)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.canvas.configure(yscrollcommand=bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.inner.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.inner.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    def _wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120) or (-1 if event.delta > 0 else 1), "units")


class _Chart(tk.Frame):
    """Canvas with a vertical scrollbar that appears only when the labels need more room than the
    window gives. The chart is drawn again when the window is resized."""

    MIN_PLOT = 150          # px kept for the bars / lines however long the labels are

    def __init__(self, parent, bg="white", height=None, **kw):
        kw.pop("highlightthickness", None)
        super().__init__(parent, bg=bg, **({"height": height} if height else {}), **kw)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, **({"height": height} if height else {}))
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self._args, self._pending, self._size = None, None, None
        self.canvas.bind("<Configure>", self._resized)
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))
        self.font = tkfont.Font(family=FONT, size=8)
        self.bold = tkfont.Font(family=FONT, size=8, weight="bold")

    def _wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120) or (-1 if event.delta > 0 else 1), "units")

    def _resized(self, event):
        size = (event.width, event.height)
        if self._args is None or size == self._size:
            return
        if self._pending:
            self.after_cancel(self._pending)
        self._pending = self.after(120, lambda: self.draw(*self._args[0], **self._args[1]))

    def _begin(self, args, kwargs):
        self._args = (args, kwargs)
        self._pending = None
        c = self.canvas
        c.delete("all")
        c.update_idletasks()
        self._size = (c.winfo_width(), c.winfo_height())
        return max(c.winfo_width(), 600), max(c.winfo_height(), 240)

    def _finish(self, needed_height, view_height):
        """Show the scrollbar only when the drawing is taller than the window."""
        self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), needed_height))
        if needed_height > view_height + 2:
            if not self.bar.winfo_ismapped():
                self.bar.pack(side="right", fill="y", before=self.canvas)
        else:
            self.bar.pack_forget()
            self.canvas.yview_moveto(0)

    def wrapped(self, text, width):
        return wrap_text(text, self.font.measure, width)


class BarChart(_Chart):
    """Vertical bar chart. x-axis labels are shown in full (wrapped, never cut), so options whose
    names start the same way still read differently; handles negative values."""

    def draw(self, labels, values, title="", unit="", colors=None):
        w, h = self._begin((labels, values), {"title": title, "unit": unit, "colors": colors})
        c = self.canvas
        pairs = [(lab, v, colors[i] if colors else PALETTE[1])
                 for i, (lab, v) in enumerate(zip(labels, values)) if v is not None]
        c.create_text(14, 14, text=title, anchor="w", font=(FONT, 11, "bold"), fill=NAVY)
        if not pairs:
            c.create_text(w / 2, h / 2, text="ไม่มีข้อมูลสำหรับสร้างกราฟ", font=(FONT, 12))
            self._finish(h, h)
            return
        left, right, top = 60, w - 20, 42
        slot = (right - left) / len(pairs)
        line_h = self.font.metrics("linespace")
        texts = [self.wrapped(lab, slot - 8) for lab, _, _ in pairs]
        label_h = max(len(t) for t in texts) * line_h + 12
        bottom = max(h - label_h - 8, top + self.MIN_PLOT)
        vmax, vmin = max(0, max(v for _, v, _ in pairs)), min(0, min(v for _, v, _ in pairs))
        span = (vmax - vmin) or 1
        zero = top + (vmax / span) * (bottom - top)
        c.create_line(left, top, left, bottom, fill="#667085")
        c.create_line(left, zero, right, zero, fill="#667085")
        bw = slot * 0.6
        for i, ((lab, v, color), lines) in enumerate(zip(pairs, texts)):
            x = left + (i + 0.5) * slot
            y = zero - (v / span) * (bottom - top)
            c.create_rectangle(x - bw / 2, min(y, zero), x + bw / 2, max(y, zero), fill=color, outline="")
            txt = f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.2f}"
            c.create_text(x, y - 9 if v >= 0 else y + 9, text=txt, font=self.bold)
            if i:   # thin separator so each name is read under its own bar
                c.create_line(left + i * slot, bottom + 4, left + i * slot, bottom + label_h, fill="#E5E7EB")
            c.create_text(x, bottom + 8, text="\n".join(lines), font=self.font, anchor="n", justify="center")
        if unit:
            c.create_text(16, (top + bottom) / 2, text=unit, angle=90, font=(FONT, 9, "bold"))
        self._finish(bottom + label_h + 8, h)


class LineChart(_Chart):
    """Multi-series line chart: series = [(label, [y1, y2, ...]), ...] with x = month 1..n.
    The legend shows each label in full (wrapped); dashes[i] = True draws series i dashed."""

    def draw(self, series, title="", unit="บาท", colors=None, dashes=None):
        w, h = self._begin((series,), {"title": title, "unit": unit, "colors": colors, "dashes": dashes})
        c = self.canvas
        c.create_text(14, 14, text=title, anchor="w", font=(FONT, 11, "bold"), fill=NAVY)
        keep = [i for i, (_, ys) in enumerate(series) if ys]
        if not keep:
            c.create_text(w / 2, h / 2, text="ไม่มีข้อมูลสำหรับสร้างกราฟ", font=(FONT, 12))
            self._finish(h, h)
            return
        legend_w = min(360, int(w * 0.34))
        left, right, top = 90, w - legend_w - 20, 40
        line_h = self.font.metrics("linespace")
        entries, ly = [], top + 4
        for i in keep:
            lines = self.wrapped(series[i][0], legend_w - 40)
            entries.append((i, lines, ly))
            ly += len(lines) * line_h + 8
        bottom = max(h - 40, top + self.MIN_PLOT, ly - 10)
        all_y = [y for i in keep for y in series[i][1]]
        ymin, ymax = min(all_y), max(all_y)
        if ymax == ymin:
            ymax += 1
        n = max(len(series[i][1]) for i in keep)
        c.create_line(left, top, left, bottom, fill="#667085")
        c.create_line(left, bottom, right, bottom, fill="#667085")
        for k in range(5):
            val = ymin + (ymax - ymin) * k / 4
            y = bottom - (val - ymin) / (ymax - ymin) * (bottom - top)
            c.create_line(left - 4, y, right, y, fill="#E5E7EB")
            c.create_text(left - 8, y, text=f"{val:,.0f}", anchor="e", font=self.font)
        for m in sorted({1, n // 4, n // 2, 3 * n // 4, n} - {0}):
            x = left + (m - 1) / max(n - 1, 1) * (right - left)
            c.create_text(x, bottom + 14, text=f"เดือน {m}", font=self.font)
        for i, lines, y0 in entries:
            color = colors[i] if colors else PALETTE[i % len(PALETTE)]
            dash = (6, 4) if dashes and dashes[i] else None
            pts = []
            for m, yv in enumerate(series[i][1]):
                pts += [left + m / max(n - 1, 1) * (right - left), bottom - (yv - ymin) / (ymax - ymin) * (bottom - top)]
            if len(pts) >= 4:
                c.create_line(*pts, fill=color, width=2, dash=dash)
            c.create_line(right + 14, y0 + line_h / 2, right + 34, y0 + line_h / 2, fill=color, width=3, dash=dash)
            c.create_text(right + 40, y0, text="\n".join(lines), anchor="nw", font=self.font)
        c.create_text(16, (top + bottom) / 2, text=unit, angle=90, font=(FONT, 9, "bold"))
        self._finish(bottom + 30, h)
