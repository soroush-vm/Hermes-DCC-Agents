from docx import Document
from docx.shared import Cm, Pt
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from pathlib import Path


OUTPUT = Path("/app/templates/poli1.docx")
OUTPUT.parent.mkdir(parents=True, exist_ok=True)

doc = Document()
section = doc.sections[0]

section.page_width = Cm(21)
section.page_height = Cm(29.7)
section.top_margin = Cm(2.5)
section.bottom_margin = Cm(2.5)
section.right_margin = Cm(2.5)
section.left_margin = Cm(2.5)


def set_rtl(paragraph):
    pPr = paragraph._p.get_or_add_pPr()
    bidi = OxmlElement("w:bidi")
    pPr.append(bidi)
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT


def add_text(text, size=12, bold=False, alignment=WD_ALIGN_PARAGRAPH.RIGHT):
    p = doc.add_paragraph()
    p.alignment = alignment
    set_rtl(p)

    run = p.add_run(text)
    run.bold = bold
    run.font.name = "Noto Naskh Arabic"
    run.font.size = Pt(size)

    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.rFonts
    if rFonts is not None:
        rFonts.set(qn("w:ascii"), "Noto Naskh Arabic")
        rFonts.set(qn("w:hAnsi"), "Noto Naskh Arabic")
        rFonts.set(qn("w:cs"), "Noto Naskh Arabic")

    return p


add_text("{{ recipient_company }}", 14, True)
doc.add_paragraph()
add_text("{{ recipient_position }}", 12, True)
add_text("{{ recipient_name }}", 12, True)

doc.add_paragraph()
p = add_text("موضوع: {{ subject }}", 12, True)
for run in p.runs:
    run.underline = True

doc.add_paragraph()

doc.add_paragraph()
add_text("{{ body }}", 12)

doc.add_paragraph()
doc.add_paragraph()
add_text("با تشکر", 12, True, WD_ALIGN_PARAGRAPH.LEFT)
add_text("مدیرعامل", 12, True, WD_ALIGN_PARAGRAPH.LEFT)

doc.save(OUTPUT)
print(f"Template created: {OUTPUT}")
