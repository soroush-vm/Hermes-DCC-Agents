import copy

from fastapi import FastAPI

from app.api.v1.router import api_router
from app.shared.logging import configure_logging

configure_logging()

app = FastAPI(
    title="Enterprise Agent Platform API",
    version="0.3.0",
)


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(api_router)


# Operations that Open WebUI may offer to the model as tools.
# Upload and download stay out: a model cannot send or receive Excel files.
TOOL_OPERATIONS = {
    "dcc_list_workbooks",
    "dcc_run_validation",
    "dcc_get_validation_report",
}


@app.get("/tools/openapi.json", include_in_schema=False)
def tools_openapi():
    """The normal OpenAPI document, reduced to the tool operations."""
    spec = copy.deepcopy(app.openapi())
    paths = {}
    for path, operations in spec["paths"].items():
        kept = {
            method: operation
            for method, operation in operations.items()
            if operation.get("operationId") in TOOL_OPERATIONS
        }
        if kept:
            paths[path] = kept
    spec["paths"] = paths
    spec["info"]["title"] = "DCC Tools"
    return spec
