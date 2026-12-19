from openpyxl import Workbook as OpenpyxlWorkbook

from app.agents.dcc.validators.register import (
    header_columns,
    normalize,
    register_rows,
)
from app.agents.dcc.validators.structure import ValidationFinding, ValidatorResult


def validate_title_block(workbook: OpenpyxlWorkbook, rules: dict) -> ValidatorResult:
    result = ValidatorResult(validator_name="title_block")
    tb = rules.get("title_block", {})
    register = rules.get("register", {})

    sheet_name = tb.get("sheet")
    if sheet_name not in workbook.sheetnames:
        return result
    cover = workbook[sheet_name]

    # 1. Every part of the document number on the cover is filled in
    parts = []
    for ref in tb.get("document_number_cells", []):
        value = normalize(cover[ref].value)
        parts.append(value)
        result.check(
            bool(value),
            ValidationFinding(
                rule_id="TB_001",
                severity="ERROR",
                code="EMPTY_TITLE_BLOCK_FIELD",
                sheet=sheet_name,
                cell=ref,
                message=f"Title block cell {ref} is empty.",
            ),
        )
    if not all(parts) or register.get("sheet") not in workbook.sheetnames:
        return result

    # 2. The cover document is listed in the register with the same revision
    cover_doc_no = "-".join(parts)
    cover_rev = normalize(cover[tb["revision_cell"]].value)

    ws = workbook[register["sheet"]]
    headers = header_columns(ws, register["header_row"])
    doc_col = headers[register["document_number_column"]][0]
    rev_col = headers.get(rules.get("revision", {}).get("revision_column"), [None])[0]

    match = next(
        (r for r in register_rows(workbook, rules)
         if normalize(ws.cell(r, doc_col).value) == cover_doc_no),
        None,
    )
    result.check(
        match is not None,
        ValidationFinding(
            rule_id="TB_002",
            severity="WARNING",
            code="COVER_DOCUMENT_NOT_IN_REGISTER",
            sheet=sheet_name,
            message=f"Cover document {cover_doc_no} is not listed in {register['sheet']}.",
        ),
    )
    if match is not None and rev_col is not None:
        register_rev = normalize(ws.cell(match, rev_col).value)
        result.check(
            register_rev == cover_rev,
            ValidationFinding(
                rule_id="TB_003",
                severity="WARNING",
                code="COVER_REVISION_MISMATCH",
                sheet=sheet_name,
                cell=tb["revision_cell"],
                message=(
                    f"Cover revision is {cover_rev} but the register "
                    f"lists {register_rev} (row {match})."
                ),
            ),
        )

    return result
