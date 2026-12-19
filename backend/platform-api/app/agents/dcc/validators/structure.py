from dataclasses import dataclass, field

from openpyxl import Workbook as OpenpyxlWorkbook

from app.agents.dcc.validators.register import header_columns


@dataclass
class ValidationFinding:
    rule_id: str
    severity: str  # ERROR | WARNING
    code: str
    sheet: str | None = None
    cell: str | None = None
    message: str = ""


@dataclass
class ValidatorResult:
    validator_name: str
    findings: list[ValidationFinding] = field(default_factory=list)
    checks_executed: int = 0
    checks_passed: int = 0

    def check(self, ok: bool, finding: ValidationFinding) -> None:
        self.checks_executed += 1
        if ok:
            self.checks_passed += 1
        else:
            self.findings.append(finding)


def validate_structure(workbook: OpenpyxlWorkbook, rules: dict) -> ValidatorResult:
    result = ValidatorResult(validator_name="structure")
    wb_rules = rules.get("workbook", {})
    register = rules.get("register", {})

    for sheet_name in wb_rules.get("required_sheets", []):
        result.check(
            sheet_name in workbook.sheetnames,
            ValidationFinding(
                rule_id="SHEET_001",
                severity="ERROR",
                code="MISSING_REQUIRED_SHEET",
                sheet=sheet_name,
                message=f"Required worksheet '{sheet_name}' was not found.",
            ),
        )

    sheet_name = register.get("sheet")
    if sheet_name not in workbook.sheetnames:
        return result

    headers = header_columns(workbook[sheet_name], register["header_row"])
    for column in wb_rules.get("required_columns", []):
        result.check(
            column in headers,
            ValidationFinding(
                rule_id="COLUMN_001",
                severity="ERROR",
                code="MISSING_REQUIRED_COLUMN",
                sheet=sheet_name,
                message=f"Required column '{column}' was not found in the header row.",
            ),
        )

    return result
