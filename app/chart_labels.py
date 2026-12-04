"""Chart labels from the real package names (no Tkinter here, so --check can test it).

The x-axis of the bar charts and the legend of the line charts show the bank's own package name,
not the code. Package names are long and many start the same way
("SCB รีไฟแนนซ์ (กู้เพิ่มเกิน 3%) คงที่ 1 ปี แบบที่ 1 ..." / "... แบบที่ 2 ..."), so a label is never
cut short: it is wrapped onto as many lines as it needs, and two options never share one label.
"""
from __future__ import annotations

from collections import Counter
from typing import Callable

# Thai characters that cannot start a line (above/below vowels, tone marks, following vowels)
# and characters that cannot end one (leading vowels), used when a long word has to be split.
NO_LINE_START = set("ะัาำิีึืฺุู็่้๊๋์ํ๎ๅ")
NO_LINE_END = set("เแโใไ(")
NO_LINE_START |= set(").,*%")
OVERFLOW = 1.1   # a word up to 10% wider than the column is kept on one line (the column has spare margin)

SCENARIO_NAMES = {"CURRENT": "อยู่สัญญาปัจจุบัน", "RETENTION": "ข้อเสนอ Retention"}


def option_label(r) -> str:
    """Label of one analysis result: rank, then the real package name(s).
    A refinance option that also moves the multipurpose loan has two packages; each goes on its own line."""
    rank = f"#{r.rank} " if r.rank else ""
    if r.scenario == "REFINANCE":
        return rank + str(r.name).replace(" + ", "\n+ ")
    return f"{rank}{SCENARIO_NAMES.get(r.scenario, r.name)} ({r.bank})"


def distinct_labels(labels: list[str], keys: list[str]) -> list[str]:
    """Labels are shown as given when they differ. If two are the same text (two packages with the same
    name typed into the database), the key (package code) is added to those labels so the bars differ."""
    counts = Counter(labels)
    out = [f"{lab}\n({key})" if counts[lab] > 1 else lab for lab, key in zip(labels, keys)]
    repeated = Counter(out)
    if any(n > 1 for n in repeated.values()):   # same name and same key: number them
        seen: Counter = Counter()
        fixed = []
        for lab in out:
            if repeated[lab] > 1:
                seen[lab] += 1
                lab = f"{lab} [{seen[lab]}]"
            fixed.append(lab)
        out = fixed
    return out


def wrap_text(text: str, measure: Callable[[str], float], width: float) -> list[str]:
    """Wrap at spaces; a word wider than `width` is split between Thai characters at a point that
    does not separate a vowel or tone mark from its consonant. Nothing is dropped."""
    lines: list[str] = []
    for para in str(text).split("\n"):
        line = ""
        for word in para.split(" "):
            candidate = f"{line} {word}" if line else word
            if measure(candidate) <= width:
                line = candidate
                continue
            if line:
                lines.append(line)
                line = ""
            # a word only a little too wide stays whole, rather than leaving ")" or one syllable on a new line
            while len(word) > 1 and measure(word) > width * OVERFLOW:
                cut = _cut_point(word, measure, width)
                lines.append(word[:cut])
                word = word[cut:]
            line = word
        lines.append(line)
    return lines


TONE_MARKS = set("่้๊๋")
CONSONANTS = {chr(c) for c in range(0x0E01, 0x0E2F)}
UPPER_LOWER = set("ัิีึืุู็่้๊๋")


def _looks_final(word: str, i: int) -> bool:
    """word[i] is a consonant that most likely closes the syllable before it: it follows a vowel or tone
    mark (or a vowel written with อ/ว/ย) and is not itself followed by a vowel mark (วงเงิน|สิน, เงื่อน|ไข)."""
    if word[i] not in CONSONANTS:
        return False
    prev = word[i - 1]
    after_vowel = (prev in UPPER_LOWER
                   or (prev in "อวย" and i >= 2 and word[i - 2] in UPPER_LOWER)
                   or (prev == "อ" and i >= 2 and word[i - 2] in CONSONANTS))      # ครอง, ก่อน
    nxt = word[i + 1] if i + 1 < len(word) else ""
    return after_vowel and (nxt == "" or nxt in CONSONANTS or nxt in NO_LINE_END or nxt == "์")


def _bad_cut(word: str, cut: int) -> bool:
    """True if a line break before word[cut] would split a syllable: a vowel or tone mark from its
    consonant, a vowel written with อ/ว/ย (เงื่อน, ตัว, เสีย), a silent letter (ประสงค์) or a final consonant."""
    nxt = word[cut + 1] if cut + 1 < len(word) else ""
    return (word[cut] in NO_LINE_START or word[cut - 1] in NO_LINE_END
            or (word[cut] in "อวย" and word[cut - 1] in UPPER_LOWER)
            or nxt == "์" or _looks_final(word, cut)
            # ร ล ว after a consonant that starts a syllable form one cluster (ไม่|ครบ, not ไม่ค|รบ)
            or (word[cut] in "รลว" and word[cut - 1] in CONSONANTS
                and (cut < 2 or word[cut - 2] not in CONSONANTS)))


def _cut_point(word: str, measure, width) -> int:
    cut = 1
    for i in range(1, len(word)):
        if measure(word[:i]) > width:
            break
        cut = i
    best = cut
    # take the closing consonant onto this line when it still fits (คุ้ม|ครอง rather than คุ้|มครอง)
    for extra in (1, 2):
        if cut + extra < len(word) and measure(word[:cut + extra]) <= width * OVERFLOW \
                and _bad_cut(word, cut) and not _bad_cut(word, cut + extra):
            return cut + extra
    while cut > 1 and _bad_cut(word, cut):
        cut -= 1
    return cut if cut > 1 else best
