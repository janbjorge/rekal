# Other agents

rekal ships hooks only for Claude Code, so with other agents nothing recalls memory automatically. Tell the agent to do it by adding this line to your project's `AGENTS.md`:

```markdown
Call memory_build_context with your current task before exploring the codebase.
```

Then register the server with your agent. The examples set `REKAL_PROJECT` to scope memories to one project; leave it out for global memory.

## Codex CLI

Add to `~/.codex/config.toml` ([Codex MCP docs](https://developers.openai.com/codex/mcp)):

```toml
[mcp_servers.rekal]
command = "rekal"
args = ["mcp"]

[mcp_servers.rekal.env]
REKAL_PROJECT = "my-project"
```

Codex memories are off by default ([Codex memories](https://developers.openai.com/codex/memories)). If you turned them on, turn them off so the two memory systems do not compete:

```toml
[features]
memories = false
```


## OpenCode

Add to `opencode.jsonc` in your project root ([OpenCode MCP docs](https://opencode.ai/docs/mcp-servers/)):

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "rekal": {
      "type": "local",
      "command": ["rekal", "mcp"],
      "enabled": true,
      "environment": {
        "REKAL_PROJECT": "my-project"
      }
    }
  }
}
```

OpenCode reads `AGENTS.md` from the project root without extra config ([OpenCode rules](https://opencode.ai/docs/rules/)), and it has no built-in memory to turn off.


## Cursor

Add to `~/.cursor/mcp.json` for all projects, or to `.cursor/mcp.json` for one project ([Cursor MCP docs](https://cursor.com/docs/mcp)). The Cursor CLI reads the same file, so this sets up both the editor and the CLI ([Cursor CLI MCP docs](https://cursor.com/docs/cli/mcp)).

```json
{
  "mcpServers": {
    "rekal": {
      "command": "rekal",
      "args": ["mcp"],
      "env": {
        "REKAL_PROJECT": "my-project"
      }
    }
  }
}
```

Enable the server in the CLI and check that it loaded:

```bash
agent mcp enable rekal
agent mcp list
```

Cursor has no competing memory to turn off.

