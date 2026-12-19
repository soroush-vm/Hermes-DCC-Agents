from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ValidationExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workbook_id: UUID
    ruleset_version: str
    status: str
    started_at: datetime
    completed_at: datetime | None = None
    execution_error: str | None = None


class ValidationIssueResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    rule_id: str
    severity: str
    issue_code: str
    worksheet_name: str | None = None
    cell_reference: str | None = None
    message: str


class ValidationReportResponse(BaseModel):
    validation_id: UUID
    workbook_id: UUID
    status: str
    ruleset_version: str
    started_at: datetime
    completed_at: datetime | None = None
    execution_error: str | None = None
    errors: int
    warnings: int
    issues: list[ValidationIssueResponse]
