# OpenCode

This page connects rekal to OpenCode as a local MCP server and makes the agent recall memory at the start of each task. First [install rekal](../index.md#install).

## Register the server

Add to `opencode.jsonc` in your project root, or to `~/.config/opencode/opencode.jsonc` to use rekal in every project ([OpenCode config docs](https://opencode.ai/docs/config/)). Current OpenCode configs place servers under `mcp.servers`, and `environment` sets variables for the server process ([OpenCode MCP docs](https://opencode.ai/docs/mcp-servers/)):

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "rekal": {
        "type": "local",
        "command": ["rekal", "mcp"],
        "environment": {
          "REKAL_PROJECT": "my-project"
        }
      }
    }
  }
}
```

Leave out `REKAL_PROJECT` to keep one global memory across projects. The other options are in [Environment variables](../reference.md#environment-variables).

You can also add the server from the command line. The command writes to the project config, and `--global` writes to the user config instead ([OpenCode MCP docs](https://opencode.ai/docs/mcp-servers/)):

```bash
opencode mcp add rekal --env REKAL_PROJECT=my-project -- rekal mcp
```

## Recall at the start of a task

rekal ships automatic recall hooks only for Claude Code, so OpenCode does not recall memory on its own. OpenCode reads `AGENTS.md` from the project root, and `~/.config/opencode/AGENTS.md` for every project ([OpenCode rules docs](https://opencode.ai/docs/instructions/)). Add this line to one of them:

```markdown
Call memory_build_context with your current task before exploring the codebase.
```

OpenCode documents no built-in cross-session memory, so there is nothing to turn off.

## Check that it works

List the configured servers and their connection state ([OpenCode MCP docs](https://opencode.ai/docs/mcp-servers/)):

```bash
opencode mcp list
```

The `rekal` entry should show as connected. Inside OpenCode, `/mcps` shows the same list. Start a task and confirm the agent calls `memory_build_context` before it reads any files.
