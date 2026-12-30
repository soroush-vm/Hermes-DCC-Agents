"""Writes Word content: simple Markdown and tables, right-to-left where the text is Persian."""

from __future__ import annotations

import io
import re

import docx
from docx.enum.table import WD_TABLE_DIRECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from docx.table import Table as WordTable
from docx.text.paragraph import Paragraph

from .config import get_settings
from .schemas import Table

RTL = re.compile(r"[\u0590-\u08FF\uFB1D-\uFEFC]")
XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
LETTER = re.compile(r"[^\W\d_]")
# Latin words and codes with everything between them: "Rev. B0", "AISPC-10-910"
LATIN_WORD = r"[!-~]*[A-Za-z][!-~]*"
LATIN = re.compile(rf"{LATIN_WORD}(?: +{LATIN_WORD})*")
PUNCTUATION = "!\"'()*,.:;<>?[]{}|"
BOLD = re.compile(r"\*\*(.+?)\*\*")
TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
TABLE_RULE = re.compile(r"^\s*\|[\s:|-]+\|\s*$")


def is_rtl(text: str) -> bool:
    letters = sum(ch.isalpha() for ch in text)
    return letters > 0 and len(RTL.findall(text)) * 2 > letters


def new_document():
    d = docx.Document()
    s = get_settings()
    fonts = [s.element.rPr.rFonts for s in d.styles if s.element.find(qn("w:rPr")) is not None
             and s.element.rPr.rFonts is not None]
    fonts += list(d.styles.element.iterfind(f"{qn('w:docDefaults')}//{qn('w:rFonts')}"))
    for f in fonts:
        for key in list(f.attrib):
            if key.endswith("Theme") or key.endswith("theme"):
                del f.attrib[key]
        for key, font in (("w:ascii", s.word_latin_font), ("w:hAnsi", s.word_latin_font), ("w:cs", s.word_font)):
            f.set(qn(key), font)
    # The template is made for 11 pt text; only the Persian size grows, B Nazanin looks smaller than Latin fonts
    for size in d.styles.element.iter(qn("w:szCs")):
        size.set(qn("w:val"), str(round(int(size.get(qn("w:val"))) * s.word_font_size / 11)))
    defaults = d.styles.element.find(qn("w:docDefaults"))
    _line_spacing(defaults.find(f".//{qn('w:spacing')}"), s.word_line_spacing)
    _line_spacing(d.styles["Table Grid"].element.find(f".//{qn('w:spacing')}"), s.word_table_line_spacing)
    return d


def _line_spacing(el, lines: float) -> None:
    el.set(qn("w:line"), str(round(lines * 240)))
    el.set(qn("w:lineRule"), "auto")


def _is_ours(p: Paragraph) -> bool:
    """True in a file that new_document() made. Other files keep their own fonts when they are edited."""
    fonts = p.part.document.styles.element.find(f"{qn('w:docDefaults')}//{qn('w:rFonts')}")
    return fonts is not None and fonts.get(qn("w:cs")) == get_settings().word_font


def dump(d) -> bytes:
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def _flag(parent, tag: str) -> None:
    if parent.find(qn(tag)) is None:
        parent.append(OxmlElement(tag))


def _latin_parts(text: str) -> list[tuple[str, bool]]:
    """Cuts text into (part, is it Latin). Punctuation around a Latin part belongs to the Persian sentence."""
    out, pos = [], 0
    for m in LATIN.finditer(text):
        a = m.start() + len(m[0]) - len(m[0].lstrip(PUNCTUATION))
        b = m.end() - len(m[0]) + len(m[0].rstrip(PUNCTUATION))
        out += [(text[pos:a], False), (text[a:b], True)]
        pos = b
    return [x for x in [*out, (text[pos:], False)] if x[0]]


def _number_font(run) -> None:
    """Numbers without a Persian letter next to them count as Latin text, so name the Persian font for them too."""
    s, fonts = get_settings(), run._r.get_or_add_rPr().get_or_add_rFonts()
    for key in ("w:ascii", "w:hAnsi", "w:cs"):
        fonts.set(qn(key), s.word_font)
    run.font.size = Pt(round(s.word_font_size * 2) / 2)


def align_cell(p: Paragraph) -> None:
    """In a right-to-left table, cells with only a number or a Latin code also start at the right."""
    ppr = p._p.pPr
    if not p.text.strip() or ppr is not None and (ppr.find(qn("w:bidi")) is not None or ppr.find(qn("w:jc")) is not None):
        return
    if RTL.search(p.text) and not re.search(r"[A-Za-z]", p.text) and p.text.strip()[0] not in "-+−":
        _bidi(p)  # "۱۰ - ۲۰" is read from the right
    else:  # "-5", "0042", "Rev. (A)" stay as they are, only at the right side
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT


def is_rtl_table(t) -> bool:
    el = t._tbl.tblPr.find(qn("w:bidiVisual"))
    return el is not None and el.get(qn("w:val")) not in ("0", "false", "off")


def _finish_table(t, text: str) -> None:
    if is_rtl(text):
        t.table_direction = WD_TABLE_DIRECTION.RTL  # first column on the right
        for el in t._tbl.iter(qn("w:p")):
            align_cell(Paragraph(el, t))


def set_direction(p: Paragraph) -> None:
    """Right-to-left paragraph and runs when most letters are Persian."""
    if not is_rtl(p.text):
        return
    _bidi(p)
    for r in p.runs:
        if RTL.search(r.text):
            r.font.rtl = True


def _bidi(p: Paragraph) -> None:
    ppr = p._p.get_or_add_pPr()
    if ppr.find(qn("w:bidi")) is None:
        ppr.insert_element_before(OxmlElement("w:bidi"), "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
                                  "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc",
                                  "w:textDirection", "w:textAlignment", "w:textboxTightWrap", "w:outlineLvl",
                                  "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange")


def fill(p: Paragraph, text: str, markdown: bool = False) -> None:
    """Adds text to a paragraph. With markdown, **bold** is bold."""
    text = XML_BAD.sub("", text)
    if markdown:
        text = re.sub(r"`([^`]+)`", r"\1", text)
    ours, rtl = _is_ours(p), is_rtl(text)
    for i, bold in enumerate(BOLD.split(text) if markdown else [text]):
        # In a right-to-left run Word takes the Persian font for every letter, so Latin words get their own run
        for part, latin in _latin_parts(bold) if rtl else [(bold, False)] if bold else []:
            run = p.add_run(part)
            if i % 2:
                run.bold = run.font.cs_bold = True
            if rtl and not latin:
                run.font.rtl = True  # also when it is only ")." after a Latin word
            if ours and not latin and not LETTER.search(part) and re.search(r"\d", part):
                _number_font(run)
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
    _finish_table(t, " ".join(x for row in rows for x in row))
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
    _finish_table(t, " ".join(c.text for row in table.rows for c in row.values()))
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
