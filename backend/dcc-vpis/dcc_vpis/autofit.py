"""Makes the columns of one sheet wide enough for their text, so nothing wraps to a second line.

Like xlsx_patch, this changes the XML of the file directly and nothing is saved with openpyxl.

- columns only get wider, never narrower;
- a merged cell (DOCUMENT NO. is B:D, DOCUMENT TITLE is E:K in the client's form) gets its
  extra width shared between its columns, in proportion to their present widths;
- pictures over a widened column (the logos of the form) keep their size;
- the print scale goes down by the same ratio, so the printed table is as wide as before.
"""

from __future__ import annotations

import copy
import io
import posixpath
import re
import zipfile

from lxml import etree

from .xlsx_patch import NS_PKG, Q, col_index, sheet_part, split_ref

XDR = "{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"

MAX_WIDTH = 255.0  # Excel's own limit for one column
MARGIN = 1.08

# Character widths of Arial in 1/1000 of the font size. Times New Roman is about the same and
# Calibri is narrower, so the result is a little generous, never too small.
_WIDTHS = {278: " !,./:;I[\\]ft", 222: "ijl", 191: "'", 355: '"', 333: "()-`r", 389: "*", 584: "+<=>~",
           889: "%", 667: "&ABEKPSVXY", 1015: "@", 722: "CDHNRUw", 611: "FTZ", 778: "GOQ",
           833: "Mm", 944: "W", 500: "Jckvsxyz", 556: "#$?_0123456789Labdeghnopqu"}
_CHAR = {ch: w for w, chars in _WIDTHS.items() for ch in chars}


def text_width(text: str, size: float = 11, bold: bool = False, font: str = "") -> float:
    """Width in Excel column units (one unit = one digit of the default font, 7 pixels)."""
    lines = str(text).splitlines() or [""]
    em = max(sum(_CHAR.get(ch, 600) for ch in line) for line in lines) / 1000
    pixels = em * size * 96 / 72 * MARGIN * (1.07 if bold else 1) * (0.9 if font.startswith("Calibri") else 1)
    return (pixels + 9) / 7  # cell padding and grid line


class _Columns:
    """The <cols> part of a sheet, one entry per run of equal columns."""

    def __init__(self, root):
        self.root = root
        fmt = root.find(f"{Q}sheetFormatPr")
        self.default = float((fmt.get("defaultColWidth") if fmt is not None else None) or 9.140625)
        self.el = root.find(f"{Q}cols")

    def _find(self, col: int):
        for c in self.el if self.el is not None else ():
            if int(c.get("min")) <= col <= int(c.get("max")):
                return c
        return None

    def width(self, col: int) -> float:
        c = self._find(col)
        return float(c.get("width") or self.default) if c is not None else self.default

    def hidden(self, col: int) -> bool:
        c = self._find(col)
        return c is not None and c.get("hidden") in ("1", "true")

    def own(self, col: int):
        """The entry of this column alone; a run that holds it is split."""
        if self.el is None:
            self.el = etree.Element(f"{Q}cols")
            self.root.find(f"{Q}sheetData").addprevious(self.el)
        c = self._find(col)
        if c is None:
            c = etree.Element(f"{Q}col", min=str(col), max=str(col), width=str(self.default))
            after = next((x for x in self.el if int(x.get("min")) > col), None)
            if after is None:
                self.el.append(c)
            else:
                after.addprevious(c)
            return c
        lo, hi = int(c.get("min")), int(c.get("max"))
        if lo < col:
            left = copy.deepcopy(c)
            left.set("max", str(col - 1))
            c.addprevious(left)
        if hi > col:
            right = copy.deepcopy(c)
            right.set("min", str(col + 1))
            c.addnext(right)
        c.set("min", str(col))
        c.set("max", str(col))
        return c


def _fonts(z: zipfile.ZipFile) -> list[tuple[float, bool, str]]:
    """(size, bold, name) for every cell style number."""
    root = etree.fromstring(z.read("xl/styles.xml"))
    fonts = []
    for f in root.find(f"{Q}fonts"):
        sz, b, name = f.find(f"{Q}sz"), f.find(f"{Q}b"), f.find(f"{Q}name")
        fonts.append((float(sz.get("val")) if sz is not None else 11.0,
                      b is not None and b.get("val") not in ("0", "false"),
                      name.get("val", "") if name is not None else ""))
    return [fonts[int(xf.get("fontId") or 0)] for xf in root.find(f"{Q}cellXfs")]


def _print_columns(z: zipfile.ZipFile, sheet_name: str) -> tuple[int, int] | None:
    wb = etree.fromstring(z.read("xl/workbook.xml"))
    names = [s.get("name") for s in wb.iter(f"{Q}sheet")]
    for d in wb.iter(f"{Q}definedName"):
        if d.get("name") == "_xlnm.Print_Area" and d.get("localSheetId") == str(names.index(sheet_name)):
            m = re.search(r"!\$([A-Z]+)\$\d+:\$([A-Z]+)\$\d+$", d.text or "")
            if m:
                return col_index(m.group(1)), col_index(m.group(2))
    return None


def _clear_above(root, col: int) -> None:
    """Borders that were out of sight above the first value of a hidden column."""
    for c in root.iter(f"{Q}c"):
        if split_ref(c.get("r"))[1] == col:
            if len(c):
                return
            c.attrib.pop("s", None)


def _keep_pictures(z: zipfile.ZipFile, part: str, root, widened: set[int]) -> dict[str, bytes]:
    """A picture tied to a start and an end cell is stretched with its columns. Those over a
    widened column are tied to the start cell only, with the size they have now."""
    drawing = root.find(f"{Q}drawing")
    if drawing is None:
        return {}
    folder, name = posixpath.split(part)
    rels = etree.fromstring(z.read(f"{folder}/_rels/{name}.rels"))
    rid = drawing.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
    target = next(r.get("Target") for r in rels.iter(f"{{{NS_PKG}}}Relationship") if r.get("Id") == rid)
    path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
    d = etree.fromstring(z.read(path))
    changed = False
    for a in d.findall(f"{XDR}twoCellAnchor"):
        first = int(a.find(f"{XDR}from/{XDR}col").text) + 1
        last = int(a.find(f"{XDR}to/{XDR}col").text) + 1
        size = a.find(f"{XDR}pic/{XDR}spPr/{A}xfrm/{A}ext")
        if size is None or not widened & set(range(first, last + 1)):
            continue
        a.tag = f"{XDR}oneCellAnchor"
        a.attrib.pop("editAs", None)
        to = a.find(f"{XDR}to")
        to.addprevious(etree.Element(f"{XDR}ext", cx=size.get("cx"), cy=size.get("cy")))
        a.remove(to)
        changed = True
    if not changed:
        return {}
    return {path: etree.tostring(d, xml_declaration=True, encoding="UTF-8", standalone=True)}


def fit(xlsx: bytes, sheet_name: str, cells: dict[tuple[int, int], object],
        show: set[int] | frozenset[int] = frozenset()) -> bytes:
    """cells: {(row, col): value} that must be readable on one line. show: columns to unhide.
    Returns the same bytes if every column is already wide enough."""
    z = zipfile.ZipFile(io.BytesIO(xlsx))
    part = sheet_part(z, sheet_name)
    root = etree.fromstring(z.read(part))
    cols = _Columns(root)
    fonts = _fonts(z)

    styles = {}
    for c in root.iter(f"{Q}c"):
        styles[split_ref(c.get("r"))] = int(c.get("s") or 0)
    merged = {}
    for m in root.iter(f"{Q}mergeCell"):
        a, _, b = m.get("ref").partition(":")
        merged[split_ref(a)] = split_ref(b or a)[1]

    # widest text for each group of columns (one column, or the columns of a merged cell)
    need: dict[tuple[int, int], float] = {}
    for (row, col), value in cells.items():
        if value is None or str(value).strip() == "":
            continue
        span = (col, merged.get((row, col), col))
        need[span] = max(need.get(span, 0), text_width(str(value), *fonts[styles.get((row, col), 0)]))

    area = _print_columns(z, sheet_name)
    widths = lambda: sum(cols.width(c) for c in range(area[0], area[1] + 1) if not cols.hidden(c))
    before = widths() if area else 0

    changed = False
    for col in sorted(show):
        if cols.hidden(col):
            del cols.own(col).attrib["hidden"]
            _clear_above(root, col)
            changed = True
    widened: set[int] = set()
    for (first, last), wanted in sorted(need.items(), key=lambda x: x[0][1] - x[0][0]):
        span = [c for c in range(first, last + 1) if not cols.hidden(c)]
        have = sum(cols.width(c) for c in span)
        if not span or have <= 0 or have >= wanted:
            continue
        for c in span:
            el = cols.own(c)
            el.set("width", f"{min(cols.width(c) * wanted / have, MAX_WIDTH):.4f}")
            el.set("customWidth", "1")
            widened.add(c)
        changed = True
    if not changed:
        return xlsx

    page = root.find(f"{Q}pageSetup")
    after = widths() if area else 0
    if page is not None and after > before > 0:
        page.set("scale", str(max(10, int(int(page.get("scale") or 100) * before / after))))

    new = _keep_pictures(z, part, root, widened)
    new[part] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zout:
        for info in z.infolist():
            zout.writestr(info, new.get(info.filename) or z.read(info.filename), compress_type=info.compress_type)
    return out.getvalue()
