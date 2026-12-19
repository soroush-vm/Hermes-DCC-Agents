from dataclasses import dataclass

from app.agents.dcc.validators.structure import ValidationFinding, ValidatorResult


@dataclass
class Report:
    status: str
    findings: list[ValidationFinding]
    total_checks: int
    passed: int
    errors: int
    warnings: int


def build_report(results: list[ValidatorResult]) -> Report:
    findings = [f for r in results for f in r.findings]
    total_checks = sum(r.checks_executed for r in results)
    errors = sum(1 for f in findings if f.severity == "ERROR")
    warnings = sum(1 for f in findings if f.severity == "WARNING")

    if errors:
        status = "FAILED"
    elif warnings:
        status = "PASSED_WITH_WARNINGS"
    elif total_checks:
        status = "PASSED"
    else:
        status = "MANUAL_REVIEW"  # no rule was executed

    return Report(
        status=status,
        findings=findings,
        total_checks=total_checks,
        passed=sum(r.checks_passed for r in results),
        errors=errors,
        warnings=warnings,
    )
