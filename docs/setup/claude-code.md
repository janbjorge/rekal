# Claude Code

Claude Code is the one agent rekal ships a plugin for. Once the plugin is installed, its hooks tell the agent how to use the `rekal` CLI, recall memories into each prompt, and save new ones when a session compacts or ends, so you never ask the agent to remember.

## Install the plugin

```bash
claude plugin marketplace add janbjorge/rekal    # add the plugin marketplace
claude plugin install rekal-skills@rekal         # install the plugin's hooks and skills
```

`claude plugin install` installs at user scope unless you pass `--scope` ([install plugins](https://code.claude.com/docs/en/plugins/install)).

The plugin's hooks run rekal through `uvx`, so `uv` must be on your `PATH`. You do not need to install rekal yourself: at session start the plugin puts the rekal its hooks use on the `PATH` of the agent's shell commands, so the agent's `rekal store` and the hooks run the same version. Install rekal anyway if you want the CLI in your own terminal.

If you used rekal 3, remove its MCP server: `claude mcp remove rekal`.

## Allow the rekal commands

The agent recalls and stores by running `rekal` in the shell, so Claude Code asks for permission each time unless you allow it. Add these rules to `permissions.allow` in `~/.claude/settings.json` ([permissions](https://code.claude.com/docs/en/settings#permission-settings)):

```json
{
  "permissions": {
    "allow": ["Bash(rekal recall:*)", "Bash(rekal store:*)"]
  }
}
```

Leave `rekal delete` out so that deleting a memory still asks you first.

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
| `SessionStart` | Tells the agent that memory lives only in rekal, which commands to run, and what a good memory looks like. Puts the plugin's rekal on the `PATH` of the session's shell commands. Injects no memories yet, because there is no prompt to match. |
| `UserPromptSubmit` | Recalls memories that match your prompt and injects the best hits under `## rekal memory`, plus a one-line title for each match that did not fit. |
| `PreCompact` | Before an automatic compaction, runs an agent hook that saves durable facts from the conversation. |
| `SessionEnd` | Starts a detached, headless `claude -p` that saves durable facts from the transcript. It runs with `--restricted` (no web tools, file access limited to the project and the transcript folder, and the shell limited to `rekal recall` and `rekal store`), stops after 25 turns, and counts toward your Claude usage. |
| `PreToolUse` | Denies reads and writes of `MEMORY.md`, `MEMORIES.md`, and their `.txt` variants, and points the agent to rekal instead. |

The hooks run the released rekal from PyPI with `uvx --from rekal==<version>`, pinned to the version the plugin was released with. uvx caches that environment after the first fetch ([uv tools](https://docs.astral.sh/uv/concepts/tools/)), so later runs need no network. A failed fetch, for example when you are offline on first use, never blocks the session; the hook tries again on the next event. If the database is missing or no memory clears the relevance floor, the hook injects only the directive.

The hooks run as separate processes from the agent's shell commands, so set `REKAL_PROJECT` and `REKAL_DB_PATH` where both can read them. Leave `REKAL_PROJECT` unset for global memory. [Environment variables](../reference.md#environment-variables) explains where to set them.

## Skills

| Skill | What it does |
|-------|--------------|
| `/rekal-init` | Scans the codebase and seeds rekal with project knowledge. |
| `/rekal-save` | Stores durable knowledge from the conversation, updating existing memories instead of adding duplicates. The `PreCompact` and `SessionEnd` hooks run the same procedure. |
| `/rekal-usage` | Explains when and how to run each rekal command. |
| `/rekal-hygiene` | Finds conflicting, duplicate, and stale memories and proposes fixes. |

Claude Code lists plugin skills under the plugin's name, for example `/rekal-skills:rekal-init` ([install plugins](https://code.claude.com/docs/en/plugins/install)).

## Check that it works

Run `claude plugin list` and confirm that `rekal-skills@rekal` is listed with its version, scope, and status ([plugin CLI reference](https://code.claude.com/docs/en/plugins/cli-reference)). Then send a prompt in a project that has memories: the context should contain a `## rekal memory` block. Ask the agent to run `rekal health` to confirm its shell finds rekal.
