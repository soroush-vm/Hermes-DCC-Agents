import subprocess
import tempfile
import uuid

from pathlib import Path
from docxtpl import DocxTemplate, Listing


BASE_DIR = Path("/app")
TEMPLATE_PATH = BASE_DIR / "templates" / "poli1.docx"
OUTPUT_DIR = BASE_DIR / "generated"


def generate_document(data: dict) -> dict:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    document_id = str(uuid.uuid4())

    docx_path = OUTPUT_DIR / f"{document_id}.docx"
    pdf_path = OUTPUT_DIR / f"{document_id}.pdf"

    template = DocxTemplate(str(TEMPLATE_PATH))

    context = {
        "recipient_company": data["recipient_company"],
        "recipient_position": data["recipient_position"],
        "recipient_name": data["recipient_name"],
        "subject": data["subject"],
        "body": Listing(data["body"]),
    }

    template.render(context)
    template.save(str(docx_path))

    with tempfile.TemporaryDirectory() as profile_dir:
        subprocess.run(
            [
                "libreoffice",
                "--headless",
                f"-env:UserInstallation=file://{profile_dir}",
                "--convert-to",
                "pdf",
                "--outdir",
                str(OUTPUT_DIR),
                str(docx_path),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )

    if not pdf_path.exists():
        raise RuntimeError("PDF generation failed")

    return {
        "document_id": document_id,
        "docx_path": docx_path,
        "pdf_path": pdf_path,
    }
