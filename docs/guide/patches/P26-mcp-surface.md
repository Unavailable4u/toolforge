# P26: MCP surface: annotations, output schemas, resources, prompts

Depends on: P07, P12. If S02 was built, `forge_chain` is included.

## Goal

Let an MCP client understand ToolForge without guessing: which tools only read, which can reach out, what a reply looks like, and where
the manifest of an active tool can be read as a resource. The server returns `structured_content` today (`server/app.py`) but declares no
tool annotations and no output schemas, and offers no resources or prompts.

## Scope

`src/toolforge/server/tools.py` (`MetaTool` gains fields), `src/toolforge/server/app.py`, `src/toolforge/server/schemas.py` (new),
`src/toolforge/server/resources.py` (new), `src/toolforge/config.py`, `docs/clients.md` (generated table), `.env.example`, tests.

## Work items

1. **Read the SDK first.** The server is built on `mcp==2.3.0`. Open the installed package and read the real types for tool annotations,
   output schemas, resources, resource templates and prompts before writing anything; record any difference from this page in
   `DEVIATIONS.md`.
2. **Annotations from one source.** `MetaTool` gets `read_only`, `idempotent` and `open_world` with no defaults, so a new tool cannot be
   added without deciding. Nothing in ToolForge deletes anything, so `destructive` is false everywhere. Read-only: `forge_find`,
   `forge_describe`, `forge_status`, `forge_list`, `forge_recipe`, `forge_runtime_info`, `forge_session_list`. `open_world` is true for
   the tools that can make a sandbox reach a host an operator approved. `docs/clients.md` gets a generated annotations table between
   markers, drift-tested like the tool table.
3. **Output schemas.** One schema per meta tool in `server/schemas.py`, derived from one pydantic model each. The server advertises them.
   Every real response, error responses included, must validate; a field that holds tool text stays a plain string (fencing is unchanged).
4. **Resources (off by default).** `TOOLFORGE_EXPOSE_RESOURCES=true` adds `toolforge://tools/{name}` (the sanitised manifest and call
   signature of the **active** version, the same content as `forge_describe`) and `toolforge://recipes/{kind}`. A version that is not
   active is not readable, and an unknown name gives the same error `forge_describe` gives. Resource text is author text: cleaned and
   fenced exactly as `forge_describe` does.
5. **Prompts (off with resources).** `forge_workflow` (the loop: find, describe, run; otherwise build or submit; promotion is a person's
   decision) and `forge_tool_help` (one argument, a tool name). The text is built from `META_TOOLS`, never a hand-copied list.
6. **Operator-only stays out.** The existing guard that the server package never imports operator functions still passes and now also
   covers `resources.py`.

## Tests

Annotations for every tool match the table; a new `MetaTool` without the fields fails import; each tool's real response validates (use the
in-memory client the existing server tests use, including a failed call and a flagged output); resources and prompts absent when the
setting is off and present when on; a hostile description does not appear outside its fence; a non-active version, a bad name and a name
with path characters are refused; the guard test.

## Acceptance

```
pytest tests/test_server_tools.py tests/test_server_resources.py tests/test_server_schemas.py
pytest -m "not docker and not llm and not attacks"
python3 scripts/check_guide.py
```

Manual (not run by an agent): connect an MCP inspector to `toolforge serve` and see the annotations, the schemas and, with the setting on,
the resource list.

## Pitfalls

An output schema that is stricter than the real reply breaks clients; test against real replies, not hand-written ones. A resource is not a
new way to run code: it must never import anything from `OPERATOR_ONLY`.
