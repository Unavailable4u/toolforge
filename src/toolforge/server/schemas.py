"""What each tool of the MCP server answers, as one pydantic model per tool. The server advertises their JSON schemas as `outputSchema`.

The models describe the replies that `tools.ToolService` and `fences` already produce; they do not shape them. A handler in `app.py`
returns the same dict as before, and the SDK checks it against the model on its way out (`Annotated[CallToolResult, Model]`), so a
reply that drifts from its schema fails in a test instead of in a client.

Rules for this module:

* **Never stricter than the reply.** A field is required only when every reply carries it, and a field that can be null says so. Every
  model allows extra keys: a key a later patch adds is not a protocol error. A fixed vocabulary (statuses, error types) is a plain
  `str`, not an enumeration, because a client that rejects an unknown word breaks when ToolForge learns one.
* **Text from a tool author or a tool run stays a plain string.** Fencing is unchanged: a fenced `output` is a `str` whose markers are
  part of the text (`server/fences.py`). Nothing here parses, trims or re-types it.
* **Small on purpose.** The schemas travel in every `tools/list`, which has a size budget (`server/budget.py`). Titles and null
  defaults are left out, a deep structure that a model does not need to read field by field (a manifest, a Blast Radius) is an open object.
* **One source.** `OUTPUT_MODELS` holds one model for every tool in `tools.META_TOOLS`; `app.register_tools` refuses to start when the two
  differ, like it does for the handlers.

Proven by `tests/test_server_schemas.py` (every real reply, a failed call and a flagged output included, validates against its schema).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, TypeAdapter


def _compact(node: Any) -> None:
    """Make a JSON schema smaller without changing what it accepts, in place.

    Dropped: titles, null defaults and `additionalProperties: true` (the default for an object). A nullable simple type is written
    `{"type": [T, "null"]}` instead of `anyOf` with a null branch. The result is plain JSON Schema that any validator reads.
    """
    if isinstance(node, dict):
        if isinstance(node.get("title"), str):
            del node["title"]
        if "default" in node and node["default"] is None:
            del node["default"]
        if node.get("additionalProperties") is True:
            del node["additionalProperties"]
        branches = node.get("anyOf")
        if isinstance(branches, list) and len(branches) == 2 and {"type": "null"} in branches:
            other = branches[0] if branches[1] == {"type": "null"} else branches[1]
            if isinstance(other, dict) and set(other) == {"type"} and isinstance(other["type"], str):
                del node["anyOf"]
                node["type"] = [other["type"], "null"]
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                for prop in value.values():
                    _compact(prop)
            elif key in ("$defs", "definitions") and isinstance(value, dict):
                for definition in value.values():
                    _compact(definition)
            else:
                _compact(value)
    elif isinstance(node, list):
        for item in node:
            _compact(item)


class Reply(BaseModel):
    """The base of every reply model: extra keys allowed, schemas compact."""

    model_config = ConfigDict(extra="allow")

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema: Any, handler: Any) -> Any:
        schema = handler.resolve_ref_schema(handler(core_schema))
        _compact(schema)
        return schema


# --- Parts several replies share -------------------------------------------------------------------------------------------------


class Gate(Reply):
    """One verification gate as an agent sees it: a summary and hints, never raw detail."""

    id: str
    name: str
    status: str
    summary: str
    hints: list[str]


class Permissions(Reply):
    network: list[str]
    secrets: list[str]
    takes_files: bool
    browser: bool | None = None
    programs: list[str] | None = None


class CallError(Reply):
    """Why a call failed. `message` is fenced when a tool wrote it (`fences.TOOL_AUTHORED_ERRORS`), plain text when ToolForge did."""

    type: str
    message: str
    hint: str | None = None
    trace_tail: str | None = None


class Attempt(Reply):
    round: int
    version: str | None = None
    status: str
    failed_gate: str | None = None
    summary: str
    registered: bool | None = None


# --- One model per tool ------------------------------------------------------------------------------------------------------------


class FindHit(Reply):
    name: str
    version: str
    description: str
    confidence: str
    why: str
    uses: int
    success_rate: float | None
    permissions: Permissions


class FindOutput(Reply):
    results: list[FindHit]
    count: int
    confidence_basis: str
    flags: list[str]
    injection_scan: str
    hint: str | None = None


class DescribeOutput(Reply):
    name: str
    version: str
    status: str
    runnable: bool
    manifest: dict[str, Any]
    signature: dict[str, Any]
    lineage: dict[str, Any]
    gates: list[Gate]
    blast_radius: dict[str, Any]
    warnings: list[str]
    notice: str
    blast_radius_notice: str
    truncated: bool
    flags: list[str]
    injection_scan: str
    note: str | None = None
    budget_note: str | None = None


class RunOutput(Reply):
    ok: bool
    tool: str
    call_id: str | None = None
    duration_ms: int
    timed_out: bool
    notice: str
    session_id: str | None = None
    step: int | None = None
    session_expires_in_s: int | None = None
    output: str | None = None
    error: CallError | None = None
    stdout: str | None = None
    stderr: str | None = None
    truncated: bool
    flags: list[str]
    injection_scan: str


class SubmitOutput(Reply):
    status: str
    tool: str
    version: str
    registered: bool
    gates: list[Gate]
    warnings: list[str]
    next_action: str
    notice: str
    flags: list[str]
    injection_scan: str
    approval: dict[str, Any] | None = None
    similar_to: list[str] | None = None
    similar_hint: str | None = None
    operator_command: str | None = None


class StatusOutput(Reply):
    name: str
    version: str
    status: str
    next_step: str
    gates: list[Gate]
    approval: dict[str, Any]
    uses: int
    success_rate: float | None
    notice: str
    flags: list[str]
    injection_scan: str
    problem_reports: int
    needs_operator: list[str] | None = None
    note: str | None = None


class VersionRow(Reply):
    name: str
    version: str
    status: str
    description: str
    created_at: str | float | int


class ListOutput(Reply):
    versions: list[VersionRow]
    count: int
    total: int
    truncated: bool
    flags: list[str]
    injection_scan: str


class RecipeOutput(Reply):
    kind: str
    notice: str
    text: str
    truncated: bool


class RuntimeInfoOutput(Reply):
    runtime_image: str
    image_id: str | None = None
    python: str | None = None
    python_status: str
    libraries: list[Any] | None = None
    libraries_status: str
    server_python: str
    limits: dict[str, Any]


class BuildOutput(Reply):
    ok: bool
    reused: bool
    stop_reason: str | None = None
    build_id: int | str | None = None
    tool: str | None = None
    version: str | None = None
    status: str | None = None
    rounds: int
    max_rounds: int
    summary: str
    failure_summary: str | None = None
    next_action: str
    attempts: list[Attempt]
    usage: dict[str, Any]
    permissions: Any = None
    reuse: Any = None
    name_adjusted: dict[str, str] | None = None
    warnings: list[str]
    report: dict[str, Any] | None = None
    notice: str
    flags: list[str]
    injection_scan: str
    operator_command: str | None = None


class RepairOutput(Reply):
    ok: bool
    outcome: str | None = None
    stop_reason: str | None = None
    repair_id: int | str | None = None
    tool: str
    base_version: str
    version: str | None = None
    status: str | None = None
    source: str | None = None
    rounds: int
    max_rounds: int
    regression_cases: int
    summary: str
    next_action: str
    attempts: list[Attempt]
    usage: dict[str, Any] | None = None
    warnings: list[str]
    report: dict[str, Any] | None = None
    notice: str
    flags: list[str]
    injection_scan: str
    operator_command: str | None = None


class ReportProblemOutput(Reply):
    stored: bool
    report_id: int | str
    tool: str
    version: str
    status: str
    effect: str
    next_step: str


class SessionRow(Reply):
    session: str
    tool: str | None = None
    state: str
    steps: int
    rewinds: int | None = None
    age_s: int | None = None
    idle_s: int | None = None
    expires_in_s: int | None = None
    max_remaining_s: int | None = None
    held_here: bool | None = None
    steps_available: list[int] | None = None


class SessionCloseOutput(Reply):
    """A first close reports the audit and the Blast Radius verdict; a repeated close only says it was already done."""

    session: str
    closed: bool
    state: str | None = None
    reason: str | None = None
    steps: int | None = None
    already_closed: bool | None = None
    real_secret_audit: Any = None
    cleanup_ok: bool | None = None
    quarantined: bool | None = None
    blast_radius: dict[str, Any] | None = None


class SessionRewindOutput(Reply):
    session: str
    step: int
    from_step: int
    steps_available: list[int]
    expires_in_s: int


class SessionListOutput(Reply):
    """Without an id: `sessions` (public names). With your own id: `session`, in detail."""

    sessions: list[SessionRow] | None = None
    max_sessions: int | None = None
    note: str | None = None
    session: SessionRow | None = None


class ChainStep(Reply):
    id: str
    tool: str
    status: str
    run_id: str | int | None = None
    duration_ms: int | None = None
    output: str | None = None
    error: CallError | None = None
    stdout: str | None = None
    stderr: str | None = None
    timed_out: bool
    truncated: bool
    flags: list[str]


class ChainOutput(Reply):
    ok: bool
    chain_id: str
    stop_reason: str | None = None
    duration_ms: int
    notice: str
    steps: list[ChainStep]
    truncated: bool
    flags: list[str]
    injection_scan: str


# One model for every tool in `tools.META_TOOLS`, by tool name. `app.register_tools` checks that the two lists are the same.
OUTPUT_MODELS: dict[str, type[Reply]] = {
    "forge_find": FindOutput,
    "forge_describe": DescribeOutput,
    "forge_run": RunOutput,
    "forge_submit": SubmitOutput,
    "forge_status": StatusOutput,
    "forge_list": ListOutput,
    "forge_recipe": RecipeOutput,
    "forge_runtime_info": RuntimeInfoOutput,
    "forge_build": BuildOutput,
    "forge_repair": RepairOutput,
    "forge_report_problem": ReportProblemOutput,
    "forge_session_close": SessionCloseOutput,
    "forge_session_rewind": SessionRewindOutput,
    "forge_session_list": SessionListOutput,
    "forge_chain": ChainOutput,
}


def schema_for(tool: str) -> dict[str, Any]:
    """The JSON schema of one tool's reply, as the server advertises it (`outputSchema`)."""
    return TypeAdapter(OUTPUT_MODELS[tool]).json_schema()


__all__ = [
    "Attempt",
    "BuildOutput",
    "CallError",
    "ChainOutput",
    "ChainStep",
    "DescribeOutput",
    "FindHit",
    "FindOutput",
    "Gate",
    "ListOutput",
    "OUTPUT_MODELS",
    "Permissions",
    "RecipeOutput",
    "RepairOutput",
    "Reply",
    "ReportProblemOutput",
    "RunOutput",
    "RuntimeInfoOutput",
    "SessionCloseOutput",
    "SessionListOutput",
    "SessionRewindOutput",
    "SessionRow",
    "StatusOutput",
    "SubmitOutput",
    "VersionRow",
    "schema_for",
]
