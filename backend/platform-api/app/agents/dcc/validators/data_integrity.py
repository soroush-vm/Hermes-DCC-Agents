import re
from datetime import datetime

from openpyxl import Workbook as OpenpyxlWorkbook
from openpyxl.utils import get_column_letter

from app.agents.dcc.validators.register import (
    header_columns,
    normalize,
    register_rows,
)
from app.agents.dcc.validators.structure import ValidationFinding, ValidatorResult


def is_valid_shamsi(value) -> bool:
    """Accept integers like 14041018 (YYYYMMDD in the Shamsi calendar)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    year, month, day = value // 10000, value // 100 % 100, value % 100
    if not (1300 <= year <= 1500 and 1 <= month <= 12):
        return False
    max_day = 31 if month <= 6 else 30
    return 1 <= day <= max_day


def validate_data_integrity(workbook: OpenpyxlWorkbook, rules: dict) -> ValidatorResult:
    result = ValidatorResult(validator_name="data_integrity")
    di = rules.get("data_integrity", {})
    register = rules.get("register", {})

    sheet_name = register.get("sheet")
    if not di or sheet_name not in workbook.sheetnames:
        return result

    ws = workbook[sheet_name]
    headers = header_columns(ws, register["header_row"])

    def first(name):
        cols = headers.get(name)
        return cols[0] if cols else None

    def finding(rule_id, severity, code, col, row, message):
        return ValidationFinding(
            rule_id=rule_id,
            severity=severity,
            code=code,
            sheet=sheet_name,
            cell=f"{get_column_letter(col)}{row}" if col else None,
            message=message,
        )

    doc_col = first(register["document_number_column"])
    disc_col = first(di.get("discipline_column"))
    no_col = first(di.get("row_number_column"))
    weight_col = first(di.get("weight_column"))
    date_cols = headers.get(di.get("shamsi_date_column"), [])
    planned_cols = [c for c in map(first, di.get("planned_date_columns", [])) if c]
    allowed = {
        first(name): {str(v) for v in values}
        for name, values in di.get("allowed_values", {}).items()
        if first(name)
    }
    doc_pattern = re.compile(di.get("document_number_pattern", ".*"))
    segment = di.get("discipline_segment")

    seen: dict[str, int] = {}
    weight_total = 0.0

    for row in register_rows(workbook, rules):
        doc_no = normalize(ws.cell(row, doc_col).value)

        # Document number: format (ERROR) and uniqueness (ERROR)
        result.check(
            bool(doc_pattern.match(doc_no)),
            finding("DI_001", "ERROR", "INVALID_DOCUMENT_NUMBER", doc_col, row,
                    f"Document number '{doc_no}' does not match the expected format."),
        )
        result.check(
            doc_no not in seen,
            finding("DI_002", "ERROR", "DUPLICATE_DOCUMENT_NUMBER", doc_col, row,
                    f"Document number '{doc_no}' is already listed in row {seen.get(doc_no)}."),
        )
        seen.setdefault(doc_no, row)

        # Discipline matches the document number (WARNING)
        if disc_col and segment is not None:
            parts = doc_no.split("-")
            discipline = normalize(ws.cell(row, disc_col).value)
            expected = parts[segment] if len(parts) > segment else ""
            result.check(
                discipline == expected,
                finding("DI_003", "WARNING", "DISCIPLINE_MISMATCH", disc_col, row,
                        f"Discipline '{discipline}' does not match '{expected}' in the document number."),
            )

        # Row number present (WARNING)
        if no_col:
            result.check(
                ws.cell(row, no_col).value is not None,
                finding("DI_004", "WARNING", "MISSING_ROW_NUMBER", no_col, row,
                        "Row number (No.) is empty."),
            )

        # Shamsi dates in every review cycle (ERROR)
        for col in date_cols:
            value = ws.cell(row, col).value
            if value is None or normalize(value) == "-":
                continue
            result.check(
                is_valid_shamsi(value),
                finding("DI_005", "ERROR", "INVALID_DATE", col, row,
                        f"Date '{value}' is not a valid date like 14041018."),
            )

        # Planned dates stored as real dates (WARNING)
        for col in planned_cols:
            value = ws.cell(row, col).value
            if value is None:
                continue
            result.check(
                isinstance(value, datetime),
                finding("DI_006", "WARNING", "PLANNED_DATE_NOT_A_DATE", col, row,
                        f"Planned date '{value}' is not stored as a date."),
            )

        # Allowed values (WARNING)
        for col, values in allowed.items():
            value = normalize(ws.cell(row, col).value)
            if value:
                result.check(
                    value in values,
                    finding("DI_007", "WARNING", "VALUE_NOT_ALLOWED", col, row,
                            f"Value '{value}' is not one of {sorted(values)}."),
                )

        if weight_col:
            weight = ws.cell(row, weight_col).value
            if isinstance(weight, (int, float)):
                weight_total += weight

    # Weight factors add up to the expected total (WARNING)
    if weight_col and "weight_total" in di:
        expected = float(di["weight_total"])
        result.check(
            abs(weight_total - expected) < 0.001,
            ValidationFinding(
                rule_id="DI_008",
                severity="WARNING",
                code="WEIGHT_TOTAL_MISMATCH",
                sheet=sheet_name,
                message=f"Weight factors add up to {weight_total:.4f}, expected {expected}.",
            ),
        )

    return result
