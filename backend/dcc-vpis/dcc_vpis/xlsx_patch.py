"""Writes cell values into one sheet of an .xlsx without touching anything else.

openpyxl drops pictures (the logos on the Cover sheet) and other parts it does not
understand when it saves. So the master Excel is never saved with openpyxl: only the XML of
the VPIS sheet is changed, cell by cell, and every other part of the file is copied as it is.

- a cell that exists keeps its style; only its value changes;
- a new cell takes the style of the cell above it (same column);
- text is written as an inline string, numbers as numbers, None clears the cell.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile

from lxml import etree

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
Q = f"{{{NS}}}"


def col_letter(idx: int) -> str:
    s = ""
    while idx:
        idx, r = divmod(idx - 1, 26)
        s = chr(65 + r) + s
    return s


def col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def split_ref(ref: str) -> tuple[int, int]:
    m = re.fullmatch(r"([A-Z]+)(\d+)", ref)
    if not m:
        raise ValueError(ref)
    return int(m.group(2)), col_index(m.group(1))


def sheet_part(z: zipfile.ZipFile, sheet_name: str) -> str:
    wb = etree.fromstring(z.read("xl/workbook.xml"))
    rid = None
    for sh in wb.iter(f"{Q}sheet"):
        if sh.get("name") == sheet_name:
            rid = sh.get(f"{{{NS_R}}}id")
    if rid is None:
        raise KeyError(f"sheet not found: {sheet_name}")
    rels = etree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    for rel in rels.iter(f"{{{NS_PKG}}}Relationship"):
        if rel.get("Id") == rid:
            target = rel.get("Target")
            if target.startswith("/"):
                return target.lstrip("/")
            return posixpath.normpath(posixpath.join("xl", target))
    raise KeyError(f"sheet part not found: {sheet_name}")


def _set_value(c, value) -> None:
    for child in list(c):
        if child.tag in (f"{Q}v", f"{Q}f", f"{Q}is"):
            c.remove(child)
    if "t" in c.attrib:
        del c.attrib["t"]
    if value is None or value == "":
        return
    if isinstance(value, bool):
        value = str(value)
    if isinstance(value, (int, float)):
        v = etree.SubElement(c, f"{Q}v")
        v.text = repr(value) if isinstance(value, float) else str(value)
        return
    c.set("t", "inlineStr")
    is_ = etree.SubElement(c, f"{Q}is")
    t = etree.SubElement(is_, f"{Q}t")
    t.text = str(value)
    if t.text != t.text.strip():
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def patch(xlsx: bytes, sheet_name: str, changes: dict[tuple[int, int], object],
          header_row: int | None = None, extend_cols: list[int] | None = None) -> bytes:
    """changes: {(row, col): value}, row and col counted from 1.

    A new (or unstyled) cell takes the style of the cell above it in the same column,
    without looking above header_row for data rows; if there is none, the style of the
    nearest styled cell to its left in the same row (used for added columns).
    extend_cols: columns added to the table; every table row (a row with a styled cell just
    left of them) gets empty cells there with the style of its last styled cell, so the
    grid lines go on to the new columns."""
    zin = zipfile.ZipFile(io.BytesIO(xlsx))
    part = sheet_part(zin, sheet_name)
    root = etree.fromstring(zin.read(part))
    sheet_data = root.find(f"{Q}sheetData")

    rows: dict[int, etree._Element] = {int(r.get("r")): r for r in sheet_data.findall(f"{Q}row")}

    def style_above(row_no: int, col: int) -> str | None:
        stop = header_row if header_row and row_no > header_row else 0
        for r in range(row_no - 1, max(row_no - 20, stop), -1):
            row = rows.get(r)
            if row is None:
                continue
            for c in row.findall(f"{Q}c"):
                if split_ref(c.get("r"))[1] == col and c.get("s") not in (None, "0"):
                    return c.get("s")
        return None

    def style_left(row_no: int, col: int) -> str | None:
        row = rows.get(row_no)
        if row is None:
            return None
        best = None
        for c in row.findall(f"{Q}c"):
            ccol = split_ref(c.get("r"))[1]
            if ccol < col and c.get("s") not in (None, "0"):
                best = c.get("s")
        return best

    def inherited(row_no: int, col: int) -> str | None:
        if header_row and row_no == header_row:
            return style_left(row_no, col) or style_above(row_no, col)
        return style_above(row_no, col) or style_left(row_no, col)

    if extend_cols and header_row:
        ref_col = min(extend_cols) - 1
        for r in sorted(rows):
            if r < header_row:
                continue
            row = rows[r]
            cells = {split_ref(c.get("r"))[1]: c for c in row.findall(f"{Q}c")}
            ref = cells.get(ref_col)
            if ref is None or ref.get("s") in (None, "0"):
                continue
            for col in extend_cols:
                if col in cells and cells[col].get("s") not in (None, "0"):
                    continue
                if col not in cells:
                    cells[col] = etree.Element(f"{Q}c", r=f"{col_letter(col)}{r}")
                    after = [c for k, c in cells.items() if k > col and c.getparent() is row]
                    if after:
                        min(after, key=lambda c: split_ref(c.get("r"))[1]).addprevious(cells[col])
                    else:
                        row.append(cells[col])
                cells[col].set("s", ref.get("s"))
            if row.get("spans"):
                del row.attrib["spans"]

    def get_row(row_no: int):
        row = rows.get(row_no)
        if row is not None:
            return row
        row = etree.Element(f"{Q}row", r=str(row_no))
        above = max((r for r in rows if r < row_no), default=None)
        if above is not None:
            for attr in ("ht", "customHeight"):
                if rows[above].get(attr):
                    row.set(attr, rows[above].get(attr))
        after = min((r for r in rows if r > row_no), default=None)
        if after is None:
            sheet_data.append(row)
        else:
            rows[after].addprevious(row)
        rows[row_no] = row
        return row

    for (row_no, col), value in sorted(changes.items()):
        row = get_row(row_no)
        ref = f"{col_letter(col)}{row_no}"
        cell = None
        insert_before = None
        for c in row.findall(f"{Q}c"):
            ccol = split_ref(c.get("r"))[1]
            if ccol == col:
                cell = c
                break
            if ccol > col:
                insert_before = c
                break
        if cell is None:
            if value is None or value == "":
                continue
            cell = etree.Element(f"{Q}c", r=ref)
            if insert_before is not None:
                insert_before.addprevious(cell)
            else:
                row.append(cell)
            if row.get("spans"):
                del row.attrib["spans"]  # optional hint; Excel rebuilds it
        if cell.get("s") in (None, "0") and value not in (None, ""):
            st = inherited(row_no, col)
            if st:
                cell.set("s", st)
        _set_value(cell, value)

    # keep <dimension> covering the used range
    dim = root.find(f"{Q}dimension")
    if dim is not None and rows:
        ref = dim.get("ref", "A1")
        if ":" in ref:
            first, last = ref.split(":")
            last_row, last_col = split_ref(last)
            max_row = max(last_row, max(rows))
            max_col = max([last_col] + [c for (_, c) in changes])
            dim.set("ref", f"{first}:{col_letter(max_col)}{max_row}")

    new_sheet = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zout:
        for info in zin.infolist():
            data = new_sheet if info.filename == part else zin.read(info.filename)
            zout.writestr(info, data, compress_type=info.compress_type)
    return out.getvalue()
