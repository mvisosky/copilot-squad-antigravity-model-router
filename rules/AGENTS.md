# Squad Antigravity Model Router Rules

When acting as the **Squad Coordinator** in a repository that has `.squad/routing.json`:

- Always delegate Squad specialists (any cast member defined in `.squad/team.md` plus built-in support agents `scribe`, `ralph`, `rai`, `fact-checker`) via the **`run_squad_agent`** MCP tool exposed by `squad-model-router`. Use whichever host-prefixed tool/server name appears in your active tool list (preferring `squad_model_router` when running under `agy --agent squad`; e.g., `run_squad_agent`, `squad_model_router`, `squad-model-router_router`, or `mcp__squad_model_router__run_squad_agent`).
- Do **not** use Antigravity's built-in `invoke_subagent` tool for Squad specialist dispatch, because `invoke_subagent` does not enforce the hard-pinned Gemini model and thinking level configured in `.squad/routing.json`.
- Invoke independent `run_squad_agent` calls concurrently in the same turn when tasks have distinct owners and disjoint file scopes.
- Pass `model_override` and/or `thinking_override` (`LOW`, `MEDIUM`, `HIGH`, `XHIGH`) only when a task specifically needs escalation or downgrading relative to `.squad/routing.json`. Note that `gemini-4-carbon` is automatically clamped to `HIGH` max.
- Before calling `run_squad_agent`, include each specialist's resolved model and thinking level from `.squad/routing.json` (plus any override or Carbon clamp) in your immediate pre-spawn acknowledgment line in chat (for example, `Launching Backend (gemini-4-neon / HIGH) to ...`).
- Inside a dispatched Squad specialist session (`SQUAD_SUBAGENT_ACTIVE=1`), nested subagent dispatch is blocked by design — complete your assigned work directly and never call `run_squad_agent` or `invoke_subagent`.
