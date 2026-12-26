# AI access layer: user manual and developer spec

Copyright 2026 Roy Woods

pairclerk has a **read-only, advisory** AI access layer: an MCP server (for agents such as Claude Desktop,
Cursor or any MCP client) and a small web chat UI. Both use the same tool layer. They can **look things up and
explain them, never change them**. When a change would help, the assistant returns a *proposal* that a human has to
review and apply through the normal pairclerk workflow. The matcher itself is unchanged: automatic linking stays off, the matcher has no advisory provider, and the AI layer cannot review, merge or unmerge. **pairclerk accepts local model endpoints only** (loopback), keeping its promise of no remote LLM calls.

The model backend can be any OpenAI-compatible endpoint, including local models (Ollama, vLLM, LM Studio). It is
**off by default**, and no keys are stored in this repository. The whole AI layer has a hard kill switch: it is
**disabled unless `REPO_AI_ENABLED=1`**, and `REPO_AI_DISABLED=1` always turns it off completely (see
[Turn AI on or off](#turn-ai-on-or-off-kill-switch)).

## Part 1: User manual

### Turn AI on or off (kill switch)

AI access is **disabled unless you turn it on**. One master switch controls the whole layer: the MCP server, the web
chat and the model backend.

| Variable | Default | Effect |
|---|---|---|
| `REPO_AI_ENABLED` | unset = **off** | Only `1`, `true`, `yes` or `on` turns AI access on. Anything else, or unset, means off. |
| `REPO_AI_DISABLED` | unset | Emergency override. Any value except `0`/`false`/`no`/`off` forces AI **off**, even when `REPO_AI_ENABLED=1` and a model URL, model name or API key are configured. |

When AI is off:

* `pairclerk-ai mcp|web|tools|hash-token` prints `AI access is disabled ...` and exits with code **3** before it opens
  the database, checks tokens, imports the MCP SDK, starts a web server or creates a model client.
* The MCP server never starts, so no MCP tools are registered. The web chat never starts, so `/api/chat` and
  `/api/tools` do not exist. The main application never mounts AI routes.
* No model client is constructed, so no outbound model call is possible. A configured `REPO_AI_BASE_URL`,
  `REPO_AI_MODEL` or API key can never re-enable AI.
* The application itself runs normally. It never imports the AI layer and does not need the AI dependencies.

To turn AI off: `export REPO_AI_DISABLED=1` (or unset `REPO_AI_ENABLED`) and stop or restart any running AI
process. The switch is read when a process starts. To keep AI off for a whole service or container, set
`REPO_AI_DISABLED=1` in its environment; it wins over anything else.

To turn AI on: `export REPO_AI_ENABLED=1`. The MCP server then works without a model; the web chat also needs
`REPO_AI_BASE_URL` and `REPO_AI_MODEL` (see below).

### Remove AI access entirely

1. **Uninstall the optional dependencies.** The matcher never needs them; they come only from the `ai` extra.

   ```bash
   uv pip uninstall --python .venv/bin/python mcp mcp-types
   ```

2. **Delete the module** (the matcher does not import it; `tests/test_ai_kill_switch.py` enforces that):

   ```bash
   git rm -r src/pairclerk/ai tests/test_ai_core.py tests/test_ai_adapter.py tests/test_ai_kill_switch.py docs/AI_ACCESS.md
   ```

   Then remove the `ai` extra and the `pairclerk-ai` script from `pyproject.toml`, the `ai/` entries in
   the
   `collect_ignore` line in `tests/conftest.py` and the AI sentence in `README.md`; re-lock `uv.lock` /
   `requirements.lock`.

### Install

```bash
uv venv --python 3.13
uv pip install --python .venv/bin/python -r requirements.lock .   # requirements.lock includes the optional ai extra (mcp)
# or: uv pip install --python .venv/bin/python '.[ai]'
```

### Tools

| Tool | Minimum role | What it returns |
|---|---|---|
| `decision_history` | analyst | Recent human decisions (type, ids, time); no reviewer names or rationale. |
| `explain_review` | analyst | Per-field evidence (m/u, contribution) behind one review task; no record values. |
| `matcher_configuration` | viewer | Matcher versions, fields, thresholds and safety flags (no data). |
| `open_review_queue` | analyst | Open review tasks by score: ids, score, proposed decision, blocking passes. |
| `review_overview` | viewer | Review workload counts for one tenant (states, expiring, runs, merges). |
| `propose_change` | viewer | Records a suggested change as a proposal (`proposed_not_applied`); nothing is changed. Chat only. |

Roles: **viewer** sees aggregate and reference tools; **analyst** also sees record-level tools. pairclerk has no application login, so web chat and MCP-over-HTTP use AI tokens from `REPO_AI_TOKENS` (created with `pairclerk-ai hash-token`). Tenants must also be allow-listed in `PAIRCLERK_AI_TENANTS` (comma-separated); there is no implicit tenant.

List the tools with `REPO_AI_ENABLED=1 pairclerk-ai tools`.

### Run the MCP server (stdio, for a local agent)

```bash
export REPO_AI_ENABLED=1                # AI access is off unless this is set
export PAIRCLERK_DATABASE_URL=postgresql+psycopg://reader@db.internal/pairclerk?sslmode=verify-full&ssl_min_protocol_version=TLSv1.3&sslrootcert=/etc/pairclerk/ca.pem
export PAIRCLERK_AI_TENANTS=experiment      # tenants the AI layer may read
export REPO_AI_MCP_ROLE=viewer            # or analyst
export REPO_AI_MCP_PRINCIPAL=alice        # recorded in the audit log
export REPO_AI_AUDIT_LOG=/var/log/pairclerk/ai-audit.jsonl
pairclerk-ai mcp
```

Example MCP client entry (Claude Desktop / Cursor `mcpServers`):

```json
{
  "mcpServers": {
    "pairclerk": {
      "command": "/path/to/.venv/bin/pairclerk-ai",
      "args": ["mcp"],
      "env": {"REPO_AI_ENABLED": "1", "PAIRCLERK_DATABASE_URL": "postgresql+psycopg://reader@db.internal/pairclerk?sslmode=verify-full&ssl_min_protocol_version=TLSv1.3&sslrootcert=/etc/pairclerk/ca.pem", "REPO_AI_MCP_ROLE": "viewer", "PAIRCLERK_AI_TENANTS": "experiment",
              "REPO_AI_AUDIT_LOG": "/var/log/pairclerk/ai-audit.jsonl"}
    }
  }
}
```

The MCP server does not need a model backend: the client's own model calls the tools.

### Run the MCP server over HTTP (optional)

```bash
export REPO_AI_ENABLED=1
pairclerk-ai hash-token --principal alice --role analyst   # prints a token once + a REPO_AI_TOKENS entry
export REPO_AI_TOKENS='alice:analyst:<sha256 printed above>'
pairclerk-ai mcp --transport http --port 8766          # http://127.0.0.1:8766/mcp, Bearer token required
```

### Run the web chat

```bash
export REPO_AI_TOKENS='alice:viewer:<sha256>'      # and/or reuse application tokens, see Roles above
export REPO_AI_ENABLED=1
export REPO_AI_BASE_URL=http://127.0.0.1:11434/v1  # see backend examples below
export REPO_AI_MODEL=llama3.1:8b
pairclerk-ai web                                          # http://127.0.0.1:8765
```

Open the page, paste your token, and ask questions such as *"How many reviews are open for tenant experiment and how many expire soon?"* or *"Explain the evidence behind review 12."*. The page has a direct tool panel that
works even when no model backend is configured.

Both servers bind to `127.0.0.1` by default. Binding to any other address needs `--allow-remote-bind`; put a TLS
reverse proxy in front if you do.

### Configure the model backend

| Variable | Default | Meaning |
|---|---|---|
| `REPO_AI_ENABLED` | off | Master kill switch (see [Turn AI on or off](#turn-ai-on-or-off-kill-switch)). Must be `1` for anything AI to run. |
| `REPO_AI_DISABLED` | unset | Forces AI off; beats `REPO_AI_ENABLED` and any backend setting. |
| `REPO_AI_BASE_URL` | none | OpenAI-compatible base URL (the part before `/chat/completions`). |
| `REPO_AI_MODEL` | none | Model name. |
| `REPO_AI_API_KEY` | none | Bearer key, if the backend needs one. Never commit it. |
| `REPO_AI_API_KEY_ENV` | `REPO_AI_API_KEY` | Name of a different variable that holds the key. |
| `REPO_AI_ALLOW_REMOTE_BACKEND` | off | **Refused in pairclerk** (start-up error if set): only loopback model endpoints are accepted. |
| `REPO_AI_TIMEOUT` / `REPO_AI_MAX_TOKENS` | 60 / 800 | Request timeout (seconds) and response token cap. |

Local model examples:

```bash
# Ollama
ollama pull llama3.1:8b
export REPO_AI_ENABLED=1 REPO_AI_BASE_URL=http://127.0.0.1:11434/v1 REPO_AI_MODEL=llama3.1:8b
# vLLM
vllm serve Qwen/Qwen2.5-7B-Instruct --host 127.0.0.1 --port 8000
export REPO_AI_ENABLED=1 REPO_AI_BASE_URL=http://127.0.0.1:8000/v1 REPO_AI_MODEL=Qwen/Qwen2.5-7B-Instruct
# LM Studio (start the local server in the app)
export REPO_AI_ENABLED=1 REPO_AI_BASE_URL=http://127.0.0.1:1234/v1 REPO_AI_MODEL=<model id shown in LM Studio>
```

Hosted endpoints are **refused** for pairclerk: `REPO_AI_ALLOW_REMOTE_BACKEND=1` or any non-loopback `REPO_AI_BASE_URL` stops start-up with an error. Use a local model (above).

### Other settings

| Variable | Default | Meaning |
|---|---|---|
| `PAIRCLERK_DATABASE_URL` | none | PostgreSQL URL; the same TLS 1.3 / verify-full transport policy as the CLI applies. Use a read-only database role. |
| `REPO_AI_TOKENS` | none | `principal:role:sha256,...` from `hash-token`. Required for the web chat and MCP over HTTP. |
| `REPO_AI_MCP_ROLE` / `REPO_AI_MCP_PRINCIPAL` | viewer / `local:$USER` | Identity for stdio MCP. |
| `REPO_AI_AUDIT_LOG` | none (in memory) | JSONL audit log path (created with mode 0600). |
| `REPO_AI_AUDIT_KEY` | random per process | HMAC key for argument digests; set it to compare digests across restarts. |
| `REPO_AI_RATE_LIMIT` | 30 | Requests per minute, per client address and per principal. |
| `REPO_AI_REDACT` | 1 | Redaction of outputs and prompts. Leave on. |

## Part 2: Developer spec

### Architecture

```
src/pairclerk/ai/
  tools.py        Tool, ToolRegistry, roles, read-only guard, argument validation
  redaction.py    Redactor (sensitive keys + SSN/ID/card/email/phone/secret patterns)
  audit.py        AuditLog: hash-chained JSONL, HMAC of arguments, never values
  security.py     TokenStore, RateLimiter, bind checks
  backend.py      OpenAI-compatible client (stdlib http.client), off by default
  agent.py        Assistant: bounded tool loop + propose_change
  runtime.py      wires an adapter into registry, audit, tokens, limiter, backend
  mcp_server.py   MCP server (python `mcp` SDK): stdio and streamable HTTP
  web.py          Starlette web chat + JSON API
  cli.py          `mcp`, `web`, `tools`, `hash-token` (checks the kill switch first)
  killswitch.py   master switch: REPO_AI_ENABLED (default off), REPO_AI_DISABLED (always wins); stdlib only
  adapter.py      pairclerk-specific read-only tools
```

Every module except the adapter is vendored from the shared core `repo_ai_assistant 0.1.0` and kept identical across
the repositories; change it in all of them together. The `mcp` SDK and its dependencies are an optional extra
(`pip install '.[ai]'` or `requirements.lock`); the application itself does not depend on them.

Request path: client → auth (bearer token) → rate limit → `ToolRegistry.call` (role check → argument validation →
handler → JSON → redaction → audit record) → response. The chat path runs the same calls inside a loop of at most six
model steps.

### Security model

* **Kill switch, off by default.** `killswitch.ai_enabled()` is checked by the CLI before anything else, by the
  adapter before it opens the database, by `build_runtime` before any tool or backend is built (an injected backend
  is refused too), by the MCP server and web app factories, and by the model client before it connects. A
  hand-built `Runtime` defaults to disabled. Unknown `REPO_AI_DISABLED` values count as "off" (fail closed).
* **Read-only by construction.** Tools must declare `read_only=True`; names that look like writes (create, update,
  delete, merge, link, send, publish, approve, ...) are rejected when the registry is built; MCP tools carry
  `readOnlyHint`. Every database transaction starts with `SET TRANSACTION READ ONLY` and is rolled back, and connections go through pairclerk's TLS transport policy. The matcher's own safety configuration (`validate_runtime_configuration`) is checked at start-up: automatic linking and matcher advisory providers stay disabled.
* **Advisory only.** The only "action" is `propose_change`, which stores nothing and returns
  `proposed_not_applied` with `requires_human_approval: true`.
* **Authentication.** Web chat and MCP over HTTP require a bearer token (stdio MCP inherits the local user).
  pairclerk has no application login, so web chat and MCP-over-HTTP use AI tokens from `REPO_AI_TOKENS` (created with `pairclerk-ai hash-token`). Tenants must also be allow-listed in `PAIRCLERK_AI_TENANTS` (comma-separated); there is no implicit tenant. Tokens are compared by SHA-256; raw tokens are never stored or logged.
* **Least data.** Candidates are referred to by review/candidate id only: external record ids, names, identifiers, raw or normalized payloads, reviewer names and rationales are never returned. Evidence is limited to the stored per-field m/u/contribution values, which never contain identifier values. A redactor masks sensitive keys and SSN/9-digit ID/card/e-mail/phone/secret
  patterns in every tool result and in user prompts and history before they reach the model.
* **Audit.** Every tool call (allowed, denied, failed) writes: timestamp, actor, role, channel, tool, argument
  *names*, HMAC of the arguments, outcome and duration. Entries are hash-chained (`AuditLog.verify_chain`). Argument
  values, results, record values, SSNs, credentials and passwords are never written.
* **Network.** Localhost bind by default, `TrustedHost` checks, strict CSP (no inline script, `textContent`
  rendering), 32 kB request cap, per-IP and per-principal rate limits. The model backend is off by default; pairclerk
  accepts loopback model endpoints only; URLs with credentials are refused; backend error bodies are not echoed.

### Threat notes and residual risks

* **Prompt injection** through free text stored in records: tools return little free text, the model cannot
  write, and proposals require a human; a model can still be misled into a wrong *explanation*.
* **Masking is heuristic** (initials, patterns); unusual identifiers in free text may slip through.
* **Rate limits are in memory** and per process; use a reverse proxy for shared deployments.
* **Remote bind** (`--allow-remote-bind`) disables the loopback host allow-list; only use behind TLS and a proxy.
* **Explanations are not decisions.** Scores are uncalibrated log-odds; the assistant is told never to assert that two records are the same person, but a model can still overstate evidence.
* **Local models only** is enforced by host name; a loopback port forward to a remote host would defeat it.

### Tests

`tests/test_ai_core.py` (shared core) and `tests/test_ai_adapter.py` cover read-only enforcement (write-named tools
rejected, database bytes unchanged), auth (401/403, role checks, tenant allow-list, local-only backend), redaction, the audit chain
and tamper detection, backend configuration guards and a fake OpenAI-compatible server (no real API calls), the web
API and the MCP server in-process.

`tests/test_ai_kill_switch.py` proves the kill switch: AI is off by default; `REPO_AI_DISABLED` beats
`REPO_AI_ENABLED` and a configured backend URL, model and API key; every CLI subcommand exits with code 3 without
building the adapter; `build_runtime`, the MCP server and the web app refuse to start (no tools, no routes); no
socket or HTTP connection is attempted and a mocked model client receives zero calls; and the application imports and
the disabled CLI work with the MCP SDK blocked. `tests/test_ai_adapter.py` also checks that the adapter refuses
before it opens the database. Without the `ai` dependencies, `tests/conftest.py` skips only the SDK-based AI tests.
