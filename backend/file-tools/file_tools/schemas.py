"""What the parsers return and what the Excel is built from."""

from pydantic import BaseModel, Field


class Cell(BaseModel):
    text: str = ""
    rowspan: int = 1
    colspan: int = 1


class Table(BaseModel):
    place: str = ""                      # e.g. "body", "header", "page 3", a sheet name
    # Each row is a map of column index -> cell. Positions covered by a merge are absent.
    rows: list[dict[int, Cell]] = Field(default_factory=list)


class TextLine(BaseModel):
    place: str = "body"
    style: str = ""
    text: str


class KeyValue(BaseModel):
    place: str = ""
    label: str
    value: str


class Document(BaseModel):
    filename: str
    lines: list[TextLine] = Field(default_factory=list)
    tables: list[Table] = Field(default_factory=list)
    fields: list[KeyValue] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
