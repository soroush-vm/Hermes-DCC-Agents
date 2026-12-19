from uuid import UUID

from fastapi import APIRouter, Depends, UploadFile, File, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.database.session import get_db
from app.core.security.authentication import get_current_context
from app.core.security.context import ExecutionContext
from app.core.storage import storage
from app.agents.dcc.services.workbook_service import (
    upload_workbook,
    XLSX_CONTENT_TYPE,
)
from app.agents.dcc.services.validation_service import run_validation
from app.agents.dcc.models.workbook import Workbook
from app.agents.dcc.models.validation import ValidationExecution
from app.agents.dcc.schemas.workbook import WorkbookResponse
from app.agents.dcc.schemas.validation import (
    ValidationExecutionResponse,
    ValidationReportResponse,
)

router = APIRouter(prefix="/api/v1/dcc", tags=["dcc"])


def get_owned_workbook(
    workbook_id: UUID,
    db: Session,
    ctx: ExecutionContext,
) -> Workbook:
    workbook = (
        db.query(Workbook)
        .filter(
            Workbook.id == workbook_id,
            Workbook.uploaded_by == ctx.user_id,
        )
        .first()
    )
    if workbook is None:
        raise HTTPException(status_code=404, detail="workbook not found")
    return workbook


@router.post("/workbooks", response_model=WorkbookResponse)
async def create_workbook(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    ctx: ExecutionContext = Depends(get_current_context),
):
    return await upload_workbook(file, db, ctx)


@router.get(
    "/workbooks",
    response_model=list[WorkbookResponse],
    operation_id="dcc_list_workbooks",
    summary="List my DCC workbooks",
)
def list_workbooks(
    db: Session = Depends(get_db),
    ctx: ExecutionContext = Depends(get_current_context),
):
    """List the Excel workbooks (VPIS registers) the current user has
    uploaded, newest first. Use the returned `id` as `workbook_id`."""
    return (
        db.query(Workbook)
        .filter(Workbook.uploaded_by == ctx.user_id)
        .order_by(Workbook.created_at.desc())
        .all()
    )


@router.get("/workbooks/{workbook_id}", response_model=WorkbookResponse)
def get_workbook(
    workbook_id: UUID,
    db: Session = Depends(get_db),
    ctx: ExecutionContext = Depends(get_current_context),
):
    return get_owned_workbook(workbook_id, db, ctx)


@router.get("/workbooks/{workbook_id}/download")
def download_workbook(
    workbook_id: UUID,
    db: Session = Depends(get_db),
    ctx: ExecutionContext = Depends(get_current_context),
):
    workbook = get_owned_workbook(workbook_id, db, ctx)
    path = storage.local_path(workbook.storage_reference)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="file not found in storage")
    return FileResponse(
        path=path,
        filename=workbook.original_filename,
        media_type=XLSX_CONTENT_TYPE,
    )


# ---------------------------------------------------------------------------
# Validation endpoints
# ---------------------------------------------------------------------------

def to_report(execution: ValidationExecution) -> ValidationReportResponse:
    """One report shape for both 'run' and 'get'. Errors are listed first."""
    issues = sorted(execution.issues, key=lambda i: i.severity != "ERROR")
    return ValidationReportResponse(
        validation_id=execution.id,
        workbook_id=execution.workbook_id,
        status=execution.status,
        ruleset_version=execution.ruleset_version,
        started_at=execution.started_at,
        completed_at=execution.completed_at,
        execution_error=execution.execution_error,
        errors=sum(1 for i in issues if i.severity == "ERROR"),
        warnings=sum(1 for i in issues if i.severity == "WARNING"),
        issues=issues,
    )


@router.post(
    "/workbooks/{workbook_id}/validations",
    response_model=ValidationReportResponse,
    operation_id="dcc_run_validation",
    summary="Validate a DCC workbook",
)
async def start_validation(
    workbook_id: UUID,
    db: Session = Depends(get_db),
    ctx: ExecutionContext = Depends(get_current_context),
):
    """Run the deterministic DCC rules on one workbook and return the full
    report: status (PASSED, PASSED_WITH_WARNINGS, FAILED, MANUAL_REVIEW or
    PROCESSING_FAILED), error and warning counts, and every issue with its
    sheet and cell. Explain the report to the user; never change its result."""
    workbook = get_owned_workbook(workbook_id, db, ctx)
    execution = await run_validation(db, workbook)
    return to_report(execution)


@router.get(
    "/workbooks/{workbook_id}/validations",
    response_model=list[ValidationExecutionResponse],
)
def list_validations(
    workbook_id: UUID,
    db: Session = Depends(get_db),
    ctx: ExecutionContext = Depends(get_current_context),
):
    get_owned_workbook(workbook_id, db, ctx)
    return (
        db.query(ValidationExecution)
        .filter(ValidationExecution.workbook_id == workbook_id)
        .order_by(ValidationExecution.started_at.desc())
        .all()
    )


@router.get(
    "/validations/{validation_id}",
    response_model=ValidationReportResponse,
    operation_id="dcc_get_validation_report",
    summary="Get a past DCC validation report",
)
def get_validation_report(
    validation_id: UUID,
    db: Session = Depends(get_db),
    ctx: ExecutionContext = Depends(get_current_context),
):
    """Return the stored report of an earlier validation run by its
    `validation_id`."""
    execution = (
        db.query(ValidationExecution)
        .join(Workbook, Workbook.id == ValidationExecution.workbook_id)
        .filter(
            ValidationExecution.id == validation_id,
            Workbook.uploaded_by == ctx.user_id,
        )
        .first()
    )
    if execution is None:
        raise HTTPException(status_code=404, detail="validation not found")
    return to_report(execution)
