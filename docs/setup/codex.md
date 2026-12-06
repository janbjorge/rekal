# Codex CLI

After this page, Codex CLI starts rekal as an MCP server and checks your memories before it starts work on a task.

## Register the server

Add to `~/.codex/config.toml` ([Codex MCP docs](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)):

```toml
[mcp_servers.rekal]
command = "rekal"
args = ["mcp"]

[mcp_servers.rekal.env]
REKAL_PROJECT = "my-project"
```

Leave out the `[mcp_servers.rekal.env]` table for global memory. The [Environment variables](../reference.md#environment-variables) reference lists the other settings. If you have not installed it yet, [install rekal](../index.md#install) first.

You can also register the server from the command line ([Codex MCP docs](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)):

```bash
codex mcp add rekal --env REKAL_PROJECT=my-project -- rekal mcp
```

To register the server for one repository only, put the same table in `.codex/config.toml` in that repository. Codex loads project config only when you trust the project ([Codex configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)).

## Recall at the start of a task

rekal hooks run only in Claude Code, so Codex does not recall memory without an instruction. Codex reads `~/.codex/AGENTS.md` for global guidance and `AGENTS.md` files from the project root down to the working directory ([Codex AGENTS.md docs](https://learn.chatgpt.com/docs/agent-configuration/agents-md)). Add this line to one of them:

```markdown
Call memory_build_context with your current task before exploring the codebase.
```

## Turn off built-in memory

Codex has its own memories feature. It is off by default, and `features.memories` is its switch ([Codex memories](https://learn.chatgpt.com/docs/customization/memories?surface=cli), [Codex configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)). If you turned it on, turn it off in `~/.codex/config.toml` so the two memory systems do not compete:

```toml
[features]
memories = false
```

## Check that it works

Run `codex mcp list` and confirm that `rekal` appears among the configured servers. In the `codex` TUI, run `/mcp` to see the active servers ([Codex MCP docs](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)). The rekal server lists three tools: `memory_build_context`, `memory_store`, and `memory_delete`.
