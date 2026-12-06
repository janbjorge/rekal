# Claude Code

Claude Code is the one agent rekal ships a plugin for. Once the server is registered and the plugin is installed, the plugin's hooks recall memories into each prompt and save new ones when a session compacts or ends, so you never ask the agent to remember.

## Register the server and install the plugin

[Install rekal](../index.md#install) first, then run:

```bash
claude mcp add --scope user rekal -- rekal mcp   # register the MCP server for all projects
claude plugin marketplace add janbjorge/rekal    # add the plugin marketplace
claude plugin install rekal-skills@rekal         # install the plugin's hooks and skills
```

Without `--scope user`, Claude Code registers the server in local scope, which loads it only in the project where you ran the command ([MCP scopes](https://code.claude.com/docs/en/mcp#mcp-installation-scopes)). `claude plugin install` installs at user scope unless you pass `--scope` ([install plugins](https://code.claude.com/docs/en/plugins/install)).

The plugin's hooks run rekal through `uvx`, so `uv` must be on your `PATH` even if you installed rekal with pip.

## Turn off auto memory

Claude Code's built-in auto memory is on by default and loads its own notes into every session ([memory](https://code.claude.com/docs/en/memory#enable-or-disable-auto-memory), [context window](https://code.claude.com/docs/en/context-window)). The agent tends to favor those notes over rekal, and they are a flat file that cannot be searched, deduplicated, or ranked. Add this to `~/.claude/settings.json` and restart Claude Code:

```json
{
  "autoMemoryEnabled": false
}
```

The auto memory toggle in `/memory` writes the same key. If you leave auto memory on, the plugin's `PreToolUse` hooks still steer the agent back to rekal, but every redirect costs a turn.

## What the hooks do

| Hook | What it does |
|------|--------------|
| `SessionStart` | Tells the agent that memory lives only in rekal. Injects no memories yet, because there is no prompt to match. |
| `UserPromptSubmit` | Recalls memories that match your prompt and injects the best hits under `## rekal memory`, plus a one-line title for each match that did not fit. |
| `PreCompact` | Before an automatic compaction, runs an agent hook that saves durable facts from the conversation. |
| `SessionEnd` | Starts a detached, headless `claude -p` that saves durable facts from the transcript. It runs with `--restricted` (no shell or web tools, file access limited to the project and the transcript folder, only `memory_build_context` and `memory_store` pre-approved), stops after 25 turns, and counts toward your Claude usage. |
| `PreToolUse` | Denies reads and writes of `MEMORY.md`, `MEMORIES.md`, and their `.txt` variants, and points the agent to rekal instead. |

The hooks run the released rekal from PyPI with `uvx --from rekal==<version>`, pinned to the version the plugin was released with. uvx caches that environment after the first fetch ([uv tools](https://docs.astral.sh/uv/concepts/tools/)), so later runs need no network. A failed fetch, for example when you are offline on first use, never blocks the session; the hook tries again on the next event. If the database is missing or no memory clears the relevance floor, the hook injects only the directive.

The hooks run as separate processes from the MCP server, so set `REKAL_PROJECT` and `REKAL_DB_PATH` where both can read them. Leave `REKAL_PROJECT` unset for global memory. [Environment variables](../reference.md#environment-variables) explains where to set them.

## Skills

| Skill | What it does |
|-------|--------------|
| `/rekal-init` | Scans the codebase and seeds rekal with project knowledge. |
| `/rekal-save` | Stores durable knowledge from the conversation, updating existing memories instead of adding duplicates. The `PreCompact` and `SessionEnd` hooks run the same procedure. |
| `/rekal-usage` | Explains when and how to call each rekal tool. |
| `/rekal-hygiene` | Finds conflicting, duplicate, and stale memories and proposes fixes. |

Claude Code lists plugin skills under the plugin's name, for example `/rekal-skills:rekal-init` ([install plugins](https://code.claude.com/docs/en/plugins/install)).

## Check that it works

Run `claude mcp list` and check that `rekal` shows as connected, or run `/mcp` inside a session ([MCP docs](https://code.claude.com/docs/en/mcp)). Run `claude plugin list` and confirm that `rekal-skills@rekal` is listed with its version, scope, and status ([plugin CLI reference](https://code.claude.com/docs/en/plugins/cli-reference)). Then send a prompt in a project that has memories: the context should contain a `## rekal memory` block.
