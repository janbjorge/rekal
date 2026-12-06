# Setup

rekal works in any agent that speaks MCP. The setup is the same three steps in each one, with different file names and commands.

First, [install rekal](../index.md#install) and register `rekal mcp` as a local stdio server in your agent's MCP config. Second, make the agent recall at the start of a task. In Claude Code the rekal plugin's hooks do this. Every other agent needs one line in the instructions file it reads:

```markdown
Call memory_build_context with your current task before exploring the codebase.
```

Third, turn off the agent's own built-in memory if it has one, so the two do not compete.

Each guide gives the exact files and commands for one agent:

- [Claude Code](claude-code.md)
- [Cline](cline.md)
- [Codex CLI](codex.md)
- [Devin Desktop (Windsurf)](devin-desktop.md)
- [Gemini CLI](gemini-cli.md)
- [GitHub Copilot](github-copilot.md)
- [Grok Build (Cursor)](grok-build.md)
- [OpenCode](opencode.md)

If your agent is not listed, the same steps apply. The server command is `rekal` with the argument `mcp`, and [Environment variables](../reference.md#environment-variables) lists what it reads.
