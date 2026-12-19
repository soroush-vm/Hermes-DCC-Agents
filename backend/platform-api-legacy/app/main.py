
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.document_service import generate_document


app = FastAPI(
    title="Enterprise Agent Platform API",
    version="0.2.0",
)


class DocumentRequest(BaseModel):
    recipient_company: str = Field(min_length=1, max_length=200)
    recipient_position: str = Field(min_length=1, max_length=200)
    recipient_name: str = Field(min_length=1, max_length=200)
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=15000)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/v1/documents/health")
def document_health():
    return {
        "module": "document-generation",
        "status": "ok",
    }


@app.post("/api/v1/documents/generate")
def create_document(request: DocumentRequest):
    try:
        result = generate_document(request.model_dump())

        return {
            "status": "success",
            "document_id": result["document_id"],
            "files": {
                "docx": f"/api/v1/documents/{result['document_id']}/download/docx",
                "pdf": f"/api/v1/documents/{result['document_id']}/download/pdf",
            },
        }

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Document generation failed: {str(exc)}",
        )


@app.get("/api/v1/documents/{document_id}/download/{file_type}")
def download_document(document_id: UUID, file_type: str):
    if file_type not in ("docx", "pdf"):
        raise HTTPException(status_code=400, detail="Invalid file type")

    filename = f"{document_id}.{file_type}"
    file_path = Path("/app/generated") / filename

    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Document not found")

    return FileResponse(
        path=file_path,
        filename=filename,
        media_type=(
            "application/pdf"
            if file_type == "pdf"
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
    )
