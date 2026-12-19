from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class WorkbookResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    original_filename: str
    checksum: str
    file_size: int
    status: str
    created_at: datetime
