from pathlib import Path
from docxtpl import DocxTemplate, Listing

TEMPLATE = Path("/app/templates/poli1.docx")
OUTPUT = Path("/app/generated/test_letter.docx")

OUTPUT.parent.mkdir(parents=True, exist_ok=True)

doc = DocxTemplate(str(TEMPLATE))

context = {
    "recipient_company": "شرکت پترو پایدار ایرانیان",
    "recipient_position": "مدیر محترم عامل",
    "recipient_name": "آقای محمد رضایی",
    "subject": "دعوت به جلسه بررسی پروژه",
    "body": Listing(
        "با سلام و احترام\n"
        "بدین‌وسیله از جنابعالی دعوت می‌شود در جلسه بررسی وضعیت پروژه حضور به هم رسانید.\n"
        "هدف از این جلسه بررسی پیشرفت فعالیت‌ها و هماهنگی اقدامات بعدی است.\n"
        "پیشاپیش از همکاری شما سپاسگزاریم."
    ),
}

doc.render(context)
doc.save(str(OUTPUT))

print(f"Document generated: {OUTPUT}")
