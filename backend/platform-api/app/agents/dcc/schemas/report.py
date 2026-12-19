from pydantic import BaseModel


class ValidationIssue(BaseModel):
    rule_id: str
    severity: str
    code: str
    sheet: str | None = None
    cell: str | None = None
    message: str


class ValidationReport(BaseModel):
    workbook_id: str
    validation_id: str
    status: str
    summary: dict
    issues: list[ValidationIssue] = []
