from typing import Any

from app.core.tools.registry import tool_registry


async def execute_tool(name: str, args: dict[str, Any], ctx) -> Any:
    tool = tool_registry.get(name)
    if tool is None:
        raise KeyError(f"unknown tool: {name}")
    return await tool.handler(args, ctx=ctx)
