from dataclasses import dataclass


@dataclass(frozen=True)
class ExecutionContext:
    user_id: str
    role: str
    permissions: frozenset[str] = frozenset()
