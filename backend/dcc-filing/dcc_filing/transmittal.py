"""Fills the transmittal Word file from the raw template in 00-BASICS.

The template is any transmittal of ours (e.g. an old TR-xxxx.docx) or a blank copy:
- in the page header, the cell after "Transmittal No.:" and the cell after
  "Transmittal Date:" are overwritten;
- in the body, the table whose first row has "Document No." gets one row per document,
  columns matched by their header text (Item, Document No., Document Title, Rev., *POI, Size, Sheet);
- ${sender_log} / ${project_logo} become pictures if sender_logo.png / project_logo.png
  are in 00-BASICS; otherwise they are left as they are in the template.
"""

from __future__ import annotations

import copy
import io

import docx

COLUMNS = {
    "item": "item",
    "documentno.": "doc_no",
    "documentno": "doc_no",
    "documenttitle": "title",
    "rev.": "rev",
    "rev": "rev",
    "*poi": "poi",
    "poi": "poi",
    "size": "size",
    "sheet": "sheets",
    "sheets": "sheets",
}


def _key(text: str) -> str:
    return "".join(text.split()).lower()


def _set_cell(cell, value: str) -> None:
    """Replace the text of a cell and keep the formatting of its first run."""
    value = "" if value is None else str(value)
    paras = cell.paragraphs
    first = paras[0]
    runs = first.runs
    if runs:
        runs[0].text = value
        for r in runs[1:]:
            r._r.getparent().remove(r._r)
    else:
        first.add_run(value)
    for p in paras[1:]:
        p._p.getparent().remove(p._p)
    _clear_highlight(cell)


def _clear_highlight(cell) -> None:
    """The template marks the fields to fill in yellow; the finished file should not."""
    from docx.oxml.ns import qn
    for el in cell._tc.iter():
        if el.tag in (qn("w:highlight"),):
            el.getparent().remove(el)
        elif el.tag == qn("w:shd") and el.getparent().tag == qn("w:rPr"):
            el.getparent().remove(el)


def _header_parts(document):
    seen = set()
    for s in document.sections:
        for h in (s.header, s.first_page_header, s.even_page_header):
            if h.is_linked_to_previous:
                continue
            if id(h._element) in seen:
                continue
            seen.add(id(h._element))
            yield h


def _fill_label(container, label: str, value: str) -> bool:
    done = False
    for table in container.tables:
        for row in table.rows:
            cells = list(row.cells)
            for i, cell in enumerate(cells):
                if _key(cell.text).startswith(_key(label)):
                    nxt = next((c for c in cells[i + 1:] if c._tc is not cell._tc), None)
                    if nxt is not None:
                        _set_cell(nxt, value)
                        done = True
    return done


def _replace_placeholder_with_image(container, placeholder: str, image: bytes | None, width_cm: float = 2.5) -> None:
    if not image:
        return
    from docx.shared import Cm
    for table in container.tables:
        for row in table.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    for run in p.runs:
                        if placeholder in run.text:
                            run.text = run.text.replace(placeholder, "")
                            run.add_picture(io.BytesIO(image), width=Cm(width_cm))
                            return


def build(template: bytes, tr_no: str, tr_date: str, rows: list[dict],
          sender_logo: bytes | None = None, project_logo: bytes | None = None) -> bytes:
    """rows: dicts with doc_no, title, rev, poi, size, sheets. tr_no uses '/' like DTA/PSM."""
    d = docx.Document(io.BytesIO(template))

    found_no = found_date = False
    for h in _header_parts(d):
        found_no |= _fill_label(h, "Transmittal No.", tr_no)
        found_date |= _fill_label(h, "Transmittal Date", tr_date)
        _replace_placeholder_with_image(h, "${sender_log}", sender_logo)
        _replace_placeholder_with_image(h, "${project_logo}", project_logo)
    found_no |= _fill_label(d, "Transmittal No.", tr_no)
    found_date |= _fill_label(d, "Transmittal Date", tr_date)
    if not (found_no and found_date):
        raise ValueError("در قالب، خانه‌های Transmittal No. و Transmittal Date پیدا نشد.")

    table = next((t for t in d.tables if any(_key(c.text) == "documentno." for c in t.rows[0].cells)), None)
    if table is None:
        raise ValueError("در قالب، جدول Document No. پیدا نشد.")
    header = [COLUMNS.get(_key(c.text), "") for c in table.rows[0].cells]

    # Keep one data row as the pattern, drop the others
    if len(table.rows) < 2:
        raise ValueError("جدول قالب باید حداقل یک ردیف زیر سرستون داشته باشد.")
    pattern = copy.deepcopy(table.rows[1]._tr)
    for r in list(table.rows)[1:]:
        r._tr.getparent().remove(r._tr)

    for n, data in enumerate(rows, start=1):
        tr = copy.deepcopy(pattern)
        table._tbl.append(tr)
        row = table.rows[-1]
        values = dict(data, item=n)
        done = set()
        for cell, field in zip(row.cells, header):
            if cell._tc in done:
                continue
            done.add(cell._tc)
            _set_cell(cell, "" if not field else values.get(field, ""))

    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def read_back(data: bytes) -> dict:
    """For tests and checks: the header values and the table rows."""
    d = docx.Document(io.BytesIO(data))
    head = {}
    for h in _header_parts(d):
        for t in h.tables:
            for r in t.rows:
                cells = list(dict.fromkeys(c._tc for c in r.cells))
                texts = [c.text.strip() for c in r.cells]
                texts = list(dict.fromkeys(texts))
                for i, x in enumerate(texts[:-1]):
                    if x.startswith("Transmittal No"):
                        head["no"] = texts[i + 1]
                    if x.startswith("Transmittal Date"):
                        head["date"] = texts[i + 1]
    table = next(t for t in d.tables if any(_key(c.text) == "documentno." for c in t.rows[0].cells))
    rows = [[c.text for c in dict((c._tc, c) for c in r.cells).values()] for r in table.rows]
    return {"header": head, "rows": rows}
