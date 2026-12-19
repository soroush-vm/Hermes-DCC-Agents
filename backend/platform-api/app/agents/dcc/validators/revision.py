import re

from openpyxl import Workbook as OpenpyxlWorkbook
from openpyxl.utils import get_column_letter

from app.agents.dcc.validators.register import (
    header_columns,
    normalize,
    register_rows,
)
from app.agents.dcc.validators.structure import ValidationFinding, ValidatorResult


def validate_revision(workbook: OpenpyxlWorkbook, rules: dict) -> ValidatorResult:
    result = ValidatorResult(validator_name="revision")
    rev = rules.get("revision", {})
    register = rules.get("register", {})

    sheet_name = register.get("sheet")
    if not rev or sheet_name not in workbook.sheetnames:
        return result

    ws = workbook[sheet_name]
    headers = header_columns(ws, register["header_row"])
    rev_cols = headers.get(rev.get("revision_column"), [])[:1]
    status_cols = headers.get(rev.get("status_column"), [])
    pattern = re.compile(rev.get("revision_pattern", ".*"))
    allowed = set(rev.get("allowed_status", []))

    for row in register_rows(workbook, rules):
        for col in rev_cols:
            value = normalize(ws.cell(row, col).value)
            if value:
                ref = f"{get_column_letter(col)}{row}"
                result.check(
                    bool(pattern.match(value)),
                    ValidationFinding(
                        rule_id="REV_001",
                        severity="WARNING",
                        code="INVALID_REVISION_FORMAT",
                        sheet=sheet_name,
                        cell=ref,
                        message=f"Revision '{value}' does not match the expected format.",
                    ),
                )
        for col in status_cols:
            value = normalize(ws.cell(row, col).value).upper()
            if value:
                ref = f"{get_column_letter(col)}{row}"
                result.check(
                    value in allowed,
                    ValidationFinding(
                        rule_id="REV_002",
                        severity="WARNING",
                        code="INVALID_REVIEW_STATUS",
                        sheet=sheet_name,
                        cell=ref,
                        message=f"Review status '{value}' is not an allowed code.",
                    ),
                )

    return result
