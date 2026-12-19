import hashlib
import logging
import uuid
from io import BytesIO
from pathlib import Path

from fastapi import HTTPException, UploadFile
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.agents.dcc.models.workbook import Workbook
from app.core.audit.logger import record_event
from app.core.security.context import ExecutionContext
from app.core.storage import storage

logger = logging.getLogger(__name__)

MAX_FILE_SIZE_MB = 10
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024
XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)


async def upload_workbook(
    file: UploadFile,
    db: Session,
    ctx: ExecutionContext,
) -> Workbook:
    # 1. Extension check (only the base name is kept)
    filename = Path((file.filename or "").replace("\\", "/")).name
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(
            status_code=400,
            detail="only .xlsx files are accepted",
        )

    # 2. Read the file
    try:
        data = await file.read()
    finally:
        await file.close()

    if not data:
        raise HTTPException(status_code=400, detail="empty file")

    if len(data) > MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"file too large (max {MAX_FILE_SIZE_MB} MB)",
        )

    # 3. Make sure it really opens as an Excel workbook
    try:
        load_workbook(BytesIO(data), read_only=True).close()
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="file is not a valid Excel workbook",
        )

    # 4. ID, checksum and storage key
    workbook_id = uuid.uuid4()
    checksum = hashlib.sha256(data).hexdigest()
    storage_key = f"dcc/workbooks/{workbook_id}/original.xlsx"

    # 5. Save the file, then the metadata
    await storage.save(storage_key, data)

    workbook = Workbook(
        id=workbook_id,
        original_filename=filename[:255],
        storage_reference=storage_key,
        checksum=checksum,
        file_size=len(data),
        content_type=XLSX_CONTENT_TYPE,
        uploaded_by=ctx.user_id,
        status="UPLOADED",
    )

    try:
        db.add(workbook)
        db.commit()
    except Exception:
        db.rollback()
        await storage.delete(storage_key)
        logger.exception("failed to save workbook metadata")
        raise HTTPException(
            status_code=500,
            detail="workbook upload failed",
        )

    db.refresh(workbook)

    # 6. Audit log
    await record_event(
        "dcc.workbook.uploaded",
        ctx,
        workbook_id=str(workbook_id),
        filename=filename,
        size=len(data),
    )

    return workbook
