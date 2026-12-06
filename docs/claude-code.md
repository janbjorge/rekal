# Claude Code plugin

The [setup commands](index.md#set-up-claude-code) register the MCP server and install the plugin. From then on the plugin's hooks recall memories into each prompt and save new ones when a session compacts or ends, so you never ask the agent to remember.

## Why auto memory has to be off

Claude Code's built-in auto memory ([settings](https://code.claude.com/docs/en/settings)) loads its own notes into the context ([context window](https://code.claude.com/docs/en/context-window)), and the agent tends to favor them over rekal. Those notes are a flat file that cannot be searched, deduplicated, or ranked. The plugin cannot turn this setting off for you, because a plugin's settings can only set `agent` and `subagentStatusLine` ([plugins](https://code.claude.com/docs/en/plugins)). If you leave it on, the plugin's `PreToolUse` hooks still steer the agent back to rekal, but every redirect costs a turn.

## Hooks

| Hook | What it does |
|------|--------------|
| `SessionStart` | Tells the agent that memory lives only in rekal. Injects no memories yet, because there is no prompt to match. |
| `UserPromptSubmit` | Recalls memories that match your prompt and injects the best hits under `## rekal memory`, plus a one-line title for each match that did not fit. |
| `PreCompact` | Before an automatic compaction, runs an agent hook that saves durable facts from the conversation. |
| `SessionEnd` | Starts a detached, headless `claude -p` that saves durable facts from the transcript. It runs with `--restricted` (no shell or web tools, file access limited to the project and the transcript folder, only `memory_build_context` and `memory_store` pre-approved), stops after 25 turns, and counts toward your Claude usage. |
| `PreToolUse` | Denies reads and writes of `MEMORY.md`, `MEMORIES.md`, and their `.txt` variants, and points the agent to rekal instead. |

The hooks run the released rekal from PyPI with `uvx --from rekal==<version>`, pinned to the version the plugin was released with. uvx caches that environment after the first fetch ([uv tools](https://docs.astral.sh/uv/concepts/tools/)), so later runs need no network. A failed fetch, for example when you are offline on first use, never blocks the session; the hook tries again on the next event. If the database is missing or no memory clears the relevance floor, the hook injects only the directive.

The hooks run as separate processes from the MCP server, so set `REKAL_PROJECT` and `REKAL_DB_PATH` where both can read them. [Environment variables](reference.md#environment-variables) explains where.

## Skills

| Skill | What it does |
|-------|--------------|
| `/rekal-init` | Scans the codebase and seeds rekal with project knowledge. |
| `/rekal-save` | Stores durable knowledge from the conversation, updating existing memories instead of adding duplicates. The `PreCompact` and `SessionEnd` hooks run the same procedure. |
| `/rekal-usage` | Explains when and how to call each rekal tool. |
| `/rekal-hygiene` | Finds conflicting, duplicate, and stale memories and proposes fixes. |
