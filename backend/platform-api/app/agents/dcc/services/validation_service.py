import logging
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.agents.dcc.models import Workbook, ValidationExecution, ValidationIssue
from app.agents.dcc.rules.loader import load_ruleset
from app.agents.dcc.validators.structure import validate_structure
from app.agents.dcc.validators.title_block import validate_title_block
from app.agents.dcc.validators.revision import validate_revision
from app.agents.dcc.validators.data_integrity import validate_data_integrity
from app.agents.dcc.validators.report import build_report
from app.core.storage import storage

logger = logging.getLogger(__name__)

RULESET_PATH = Path(__file__).resolve().parents[1] / "rules" / "dcc_rules_v1.yaml"

VALIDATORS = (
    validate_structure,
    validate_title_block,
    validate_revision,
    validate_data_integrity,
)


async def run_validation(db: Session, workbook: Workbook) -> ValidationExecution:
    """Validate a stored workbook and save the result in one commit."""
    execution = ValidationExecution(
        workbook_id=workbook.id,
        ruleset_version="unknown",
        status="VALIDATING",
    )

    try:
        rules = load_ruleset(RULESET_PATH) or {}
        execution.ruleset_version = str(rules.get("ruleset_version", "unknown"))

        data = await storage.read(workbook.storage_reference)
        excel = load_workbook(BytesIO(data), data_only=True)
        try:
            results = [validate(excel, rules) for validate in VALIDATORS]
        finally:
            excel.close()

        report = build_report(results)

    except Exception as exc:
        logger.exception("validation failed for workbook %s", workbook.id)
        execution.status = "PROCESSING_FAILED"
        execution.execution_error = str(exc)[:2000]
        workbook.status = "PROCESSING_FAILED"
    else:
        execution.status = report.status
        execution.issues = [
            ValidationIssue(
                rule_id=f.rule_id,
                severity=f.severity,
                issue_code=f.code,
                worksheet_name=f.sheet,
                cell_reference=f.cell,
                message=f.message,
            )
            for f in report.findings
        ]
        workbook.status = "VALIDATION_COMPLETED"

    execution.completed_at = datetime.now(timezone.utc)
    db.add(execution)
    db.commit()
    db.refresh(execution)
    return execution
