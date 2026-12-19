"""
Workbook lifecycle:

UPLOADED
   |
   v
PENDING_VALIDATION
   |
   v
VALIDATING
   |----------------------|
   v                      v
VALIDATION_COMPLETED   PROCESSING_FAILED

A completed or failed workbook can be submitted
for another validation execution.
"""

WORKBOOK_STATUSES = {
    "UPLOADED",
    "PENDING_VALIDATION",
    "VALIDATING",
    "VALIDATION_COMPLETED",
    "PROCESSING_FAILED",
}

ALLOWED_TRANSITIONS = {
    "UPLOADED": {"PENDING_VALIDATION"},
    "PENDING_VALIDATION": {
        "VALIDATING",
        "PROCESSING_FAILED",
    },
    "VALIDATING": {
        "VALIDATION_COMPLETED",
        "PROCESSING_FAILED",
    },
    "VALIDATION_COMPLETED": {"PENDING_VALIDATION"},
    "PROCESSING_FAILED": {"PENDING_VALIDATION"},
}


def can_transition(current: str, target: str) -> bool:
    return target in ALLOWED_TRANSITIONS.get(current, set())
