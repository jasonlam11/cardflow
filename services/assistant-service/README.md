# assistant-service

Answers cardholder questions about **card benefits** (RAG over `docs/benefits/`) and **their own spending** (read-only ledger tools), with citations and guardrails. Python 3.14, FastAPI, pgvector, local embeddings, Claude via the official Anthropic SDK.

## API
| Method | Path | Description |
|---|---|---|
| POST | `/chat` | `{cardId, message}` → `{answer, citations, toolsUsed, refused, guardrail, model, demoMode, usage, latencyMs}` |
| GET | `/info` | Provider, model, demo mode, documents indexed |
| GET | `/health` | Liveness + DB |

## Model
`ASSISTANT_PROVIDER=auto` (default) uses Claude when `ANTHROPIC_API_KEY` is set, otherwise the free rule-based **demo model** (clearly labelled). `ASSISTANT_MODEL` defaults to `claude-haiku-4-5`.

## Guardrails
Read-only tools bound to the session's card · personal data redacted before the LLM · answers must cite sources given in the request · every dollar amount must appear in those sources · at most 5 model rounds. See ADR 0012.

## MCP server
The same four read-only account tools (`get_balance`, `spending_by_category`, `largest_transactions`, `recent_transactions`) are also served over the [Model Context Protocol](https://modelcontextprotocol.io) by [`assistant/mcp_server.py`](assistant/mcp_server.py), built on the official Python MCP SDK. Any MCP client (Claude Desktop, Claude Code, an agent framework) can then pull the cardholder's spending into its own context.

The guardrails carry over:
- **Read-only:** every tool is marked `readOnlyHint`, and the ledger interface it runs on has no write methods.
- **One card:** the card is fixed when the server starts (`--card-id` or `CARDFLOW_CARD_ID`). No tool has a card parameter, so the client can't ask for another cardholder.
- **Redacted:** every result goes through `guardrails.redact()` before it leaves the server, so card numbers, SSNs, emails and phone numbers in ledger data never reach the client's model.
- **Validated:** dates, ranges (max 366 days) and limits are checked; a bad call comes back as an MCP tool error, not a crash.

Run it:
```bash
cd services/assistant-service
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m assistant.mcp_server --demo                  # built-in demo cardholder, no stack needed
.venv/bin/python -m assistant.mcp_server --card-id <card-uuid>   # a real card, via ledger-service at LEDGER_URL
```
Stdio is the default transport. Add `--transport streamable-http` to serve `http://127.0.0.1:8085/mcp` instead.

**Connect Claude Desktop:** Settings → Developer → Edit Config, add the server to `claude_desktop_config.json`, then restart Claude Desktop. Use absolute paths:
```json
{
  "mcpServers": {
    "cardflow": {
      "command": "/ABSOLUTE/PATH/cardflow/services/assistant-service/.venv/bin/python",
      "args": ["-m", "assistant.mcp_server", "--demo"],
      "env": { "PYTHONPATH": "/ABSOLUTE/PATH/cardflow/services/assistant-service" }
    }
  }
}
```
Then ask "How much did I spend on electronics in March 2026?" and Claude calls `spending_by_category`. To read a real card from the running stack, replace `--demo` with `--card-id <uuid>` and add `"LEDGER_URL": "http://localhost:8081"` to `env`.

**Claude Code:**
```bash
claude mcp add cardflow --env PYTHONPATH="$PWD" -- "$PWD/.venv/bin/python" -m assistant.mcp_server --demo
```

## Eval
```bash
make eval                                   # free (demo model): pipeline + retrieval recall gate
make eval-claude                            # prints the cost estimate
make eval-claude ARGS=--confirm-cost        # runs against Claude (costs money)
```
Results: [docs/eval-results.md](../../docs/eval-results.md).

## Test
```bash
make test-assistant
```
