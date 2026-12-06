# Grok Build (Cursor)

Cursor is now called Grok Build ([cursor.com](https://cursor.com/)). This page sets up rekal in both of its surfaces, the Agents Window editor and the `grok` Terminal UI, so the agent recalls memory at the start of each task. First [install rekal](../index.md#install).

## Register the server

Add rekal to `~/.cursor/mcp.json` for every project, or to `.cursor/mcp.json` in one project ([Grok Build MCP docs](https://docs.grok.com/build/agents-window/mcp)):

```json
{
  "mcpServers": {
    "rekal": {
      "type": "stdio",
      "command": "rekal",
      "args": ["mcp"],
      "env": {
        "REKAL_PROJECT": "my-project"
      }
    }
  }
}
```

Leave out `REKAL_PROJECT` for global memory. The Terminal UI reads the same Cursor MCP config by default, so one file sets up both surfaces ([Terminal UI MCP docs](https://docs.grok.com/build/features/mcp-servers), [Settings reference](https://docs.grok.com/build/settings/reference)).

## Recall at the start of a task

rekal hooks run only in Claude Code, so tell the agent to recall. Add this line to `AGENTS.md` in the project root, which both surfaces read ([Rules docs](https://docs.grok.com/build/agents-window/rules)):

```markdown
Call memory_build_context with your current task before exploring the codebase.
```

To apply it to every project in the editor, add the same line under Customize, then Rules, as a User Rule instead.

## Turn off built-in memory

The Terminal UI keeps its own cross-session memory, and it is on by default. Turn it off in `~/.grok/config.toml` ([Settings reference](https://docs.grok.com/build/settings/reference)):

```toml
[memory]
enabled = false
```

## Check that it works

In the editor, open Customize and confirm that the `rekal` server is toggled on. Then open the Output panel (`Cmd+Shift+U` or `Ctrl+Shift+U`), select MCP Logs, and look for errors ([Grok Build MCP docs](https://docs.grok.com/build/agents-window/mcp)).

In the terminal, list every loaded server with its origin, and diagnose rekal if it is missing ([Terminal UI MCP docs](https://docs.grok.com/build/features/mcp-servers)):

```bash
grok inspect
grok mcp doctor rekal
```
