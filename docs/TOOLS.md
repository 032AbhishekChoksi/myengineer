# How to Add a New Tool

Tools live in `backend/app/tools/` and are exposed to the LLM via `ToolRegistry`.

## Step-by-Step Guide

1. **Define a Pydantic `args_model`** in `backend/app/tools/builtin.py` (or a new module under `app/tools/`):
   - Add clear `Field(description=...)` strings — these become the JSON Schema sent to the LLM.
2. **Subclass `Tool`** (`app/tools/base.py`):
   - Set `name`, `description` (precise and example-driven), `args_model`, and `risk` (`"safe" | "write" | "dangerous"`).
   - Tools marked `"dangerous"` automatically trigger the user approval gate before `run()` is called.
3. **Implement `async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult`**:
   - Use `ctx.sandbox` for command execution or file I/O, and `resolve_workspace_path(ctx.workspace_root, ...)` for path validation.
   - Never access DB sessions, secrets, or `LLMGateway` inside a tool.
   - Return `ToolResult(content=..., is_error=...)` with clear, actionable error messages.
4. **Register the tool** in `create_default_registry()` (`backend/app/tools/registry.py`).
5. **Add unit tests** in `backend/tests/unit/test_tools.py`.

## Worked Example

```python
from typing import cast
from pydantic import BaseModel, Field
from app.tools.base import Tool, ToolContext, ToolResult, ToolRisk

class CountLinesArgs(BaseModel):
    path: str = Field(description="Workspace-relative file path")

class CountLinesTool(Tool):
    name = "count_lines"
    description = 'Count lines in a workspace file. Example: {"path": "main.py"}.'
    args_model = CountLinesArgs
    risk: ToolRisk = "safe"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        a = cast(CountLinesArgs, args)
        try:
            raw = await ctx.sandbox.read_file(a.path)
        except FileNotFoundError:
            return ToolResult(content=f"File not found: {a.path}", is_error=True)
        count = len(raw.splitlines())
        return ToolResult(content=f"{a.path}: {count} lines")
```
