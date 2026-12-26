"""Writes Word content: simple Markdown and tables, right-to-left where the text is Persian."""

from __future__ import annotations

import io
import re

import docx
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.table import Table as WordTable
from docx.text.paragraph import Paragraph

from .config import get_settings
from .schemas import Table

RTL = re.compile(r"[\u0590-\u08FF\uFB1D-\uFEFC]")
XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
BOLD = re.compile(r"\*\*(.+?)\*\*")
TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
TABLE_RULE = re.compile(r"^\s*\|[\s:|-]+\|\s*$")


def is_rtl(text: str) -> bool:
    letters = sum(ch.isalpha() for ch in text)
    return letters > 0 and len(RTL.findall(text)) * 2 > letters


def new_document():
    d = docx.Document()
    font = get_settings().word_font
    fonts = [s.element.rPr.rFonts for s in d.styles if s.element.find(qn("w:rPr")) is not None
             and s.element.rPr.rFonts is not None]
    fonts += list(d.styles.element.iterfind(f"{qn('w:docDefaults')}//{qn('w:rFonts')}"))
    for f in fonts:
        for key in list(f.attrib):
            if key.endswith("Theme") or key.endswith("theme"):
                del f.attrib[key]
        for key in ("w:ascii", "w:hAnsi", "w:cs"):
            f.set(qn(key), font)
    return d


def dump(d) -> bytes:
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def _flag(parent, tag: str) -> None:
    if parent.find(qn(tag)) is None:
        parent.append(OxmlElement(tag))


def set_direction(p: Paragraph) -> None:
    """Right-to-left paragraph and runs when most letters are Persian."""
    if not is_rtl(p.text):
        return
    ppr = p._p.get_or_add_pPr()
    if ppr.find(qn("w:bidi")) is None:
        ppr.insert_element_before(OxmlElement("w:bidi"), "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
                                  "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc",
                                  "w:textDirection", "w:textAlignment", "w:textboxTightWrap", "w:outlineLvl",
                                  "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange")
    for r in p.runs:
        if RTL.search(r.text):
            r.font.rtl = True


def fill(p: Paragraph, text: str, markdown: bool = False) -> None:
    """Adds text to a paragraph. With markdown, **bold** is bold."""
    text = XML_BAD.sub("", text)
    if markdown:
        text = re.sub(r"`([^`]+)`", r"\1", text)
    for i, part in enumerate(BOLD.split(text) if markdown else [text]):
        if part:
            run = p.add_run(part)
            if i % 2:
                run.bold = run.font.cs_bold = True
    set_direction(p)


def _grid(d, rows: int, cols: int):
    return d.add_table(rows, cols, style="Table Grid" if _has(d, "Table Grid") else None)


def add_table(d, rows: list[list[str]]):
    cols = max(len(r) for r in rows)
    t = _grid(d, len(rows), cols)
    grid = t._cells
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            fill(grid[r * cols + c].paragraphs[0], f"**{text}**" if r == 0 and text and "**" not in text else text, markdown=True)
    if is_rtl(" ".join(x for row in rows for x in row)):
        t.table_direction = 1  # first column on the right
    return t


def add_parsed_table(d, table: Table):
    """A table from the parser, with its merged cells."""
    cols = max((i + c.colspan for row in table.rows for i, c in row.items()), default=0)
    if not cols:
        return None
    t = _grid(d, len(table.rows), cols)
    grid = t._cells  # read once; t.cell() builds this list again on every call, which takes minutes on a big sheet
    for r, row in enumerate(table.rows):
        for i, cell in row.items():
            target = grid[r * cols + i]
            if cell.rowspan > 1 or cell.colspan > 1:
                target = target.merge(grid[(min(r + cell.rowspan, len(table.rows)) - 1) * cols + i + cell.colspan - 1])
            for n, line in enumerate(cell.text.split("\n")):
                fill(target.paragraphs[0] if n == 0 else target.add_paragraph(), line)
    if is_rtl(" ".join(c.text for row in table.rows for c in row.values())):
        t.table_direction = 1
    return t


def add_markdown(d, text: str) -> list:
    """Appends simple Markdown (#, -, 1., tables, **bold**) and returns the new XML elements."""
    new, lines, i = [], text.replace("\r\n", "\n").split("\n"), 0
    while i < len(lines):
        line = lines[i]
        if TABLE_LINE.match(line):
            rows = []
            while i < len(lines) and TABLE_LINE.match(lines[i]):
                if not TABLE_RULE.match(lines[i]):
                    rows.append([c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", lines[i].strip()[1:-1])])
                i += 1
            if rows:
                new.append(add_table(d, rows)._tbl)
            continue
        i += 1
        if not line.strip():
            continue
        if m := re.match(r"^(#{1,6})\s+(.*)", line):
            p = d.add_paragraph(style=f"Heading {len(m[1])}" if _has(d, f"Heading {len(m[1])}") else None)
        elif m := re.match(r"^(\s*)[-*•]\s+(.*)", line):
            p = d.add_paragraph(style="List Bullet" if _has(d, "List Bullet") else None)
        elif m := re.match(r"^(\s*)\d+[.)]\s+(.*)", line):
            # The number is kept as text, so each list starts from the number that was written
            p, m = d.add_paragraph(), None
        else:
            p, m = d.add_paragraph(), None
        fill(p, m[2] if m else line.strip(), markdown=True)
        new.append(p._p)
    return new


def _has(d, style: str) -> bool:
    return any(s.name == style for s in d.styles)


def word_table(d, tbl) -> WordTable:
    return WordTable(tbl, d)
