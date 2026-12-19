import subprocess
from pathlib import Path

source = Path("/app/generated/test_letter.docx")
output_dir = Path("/app/generated")

subprocess.run(
    [
        "libreoffice",
        "--headless",
        "-env:UserInstallation=file:///tmp/lo-profile",
        "--convert-to", "pdf",
        "--outdir", str(output_dir),
        str(source),
    ],
    check=True,
)

pdf_file = output_dir / "test_letter.pdf"

if pdf_file.exists():
    print(f"PDF generated successfully: {pdf_file}")
else:
    raise FileNotFoundError("PDF output was not created")
