# GitHub Copilot

This page connects rekal to GitHub Copilot in VS Code agent mode and in the Copilot CLI. At the end, Copilot can recall and store memories through rekal's three tools.

## Register the server

First [install rekal](../index.md#install). VS Code and the Copilot CLI read the same user-level file, `~/.copilot/mcp-config.json` (or `$COPILOT_HOME/mcp-config.json` when `COPILOT_HOME` is set). One entry there serves both ([VS Code MCP configuration reference](https://code.visualstudio.com/docs/agents/reference/mcp-configuration), [Copilot CLI configuration directory](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-config-dir-reference)).

### Copilot CLI

Register the server from your terminal. The `--env` flag sets an environment variable for the server, and the command after `--` starts it as a local stdio server ([Copilot CLI MCP docs](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers)):

```bash
copilot mcp add rekal --env REKAL_PROJECT=my-project -- rekal mcp
```

### VS Code

Run MCP: Add Server from the Command Palette and choose Copilot Global, or edit the file directly. Add to `~/.copilot/mcp-config.json` ([VS Code MCP configuration reference](https://code.visualstudio.com/docs/agents/reference/mcp-configuration)):

```json
{
  "mcpServers": {
    "rekal": {
      "type": "stdio",
      "command": "rekal",
      "args": ["mcp"],
      "env": {
        "REKAL_PROJECT": "my-project"
      },
      "tools": ["*"]
    }
  }
}
```

`REKAL_PROJECT` scopes memories to one project. Leave it out for global memory. See [Environment variables](../reference.md#environment-variables) for the other options.

## Recall at the start of a task

rekal's automatic hooks exist only for Claude Code, so Copilot does not recall memory on its own. In VS Code, the Copilot harness reads `.github/copilot-instructions.md` or `AGENTS.md` at the repository root ([VS Code custom instructions](https://code.visualstudio.com/docs/agent-customization/custom-instructions)). The Copilot CLI reads the same two files, plus `~/.copilot/copilot-instructions.md` for all repositories ([Copilot CLI custom instructions](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-custom-instructions)). Add this line to one of them:

```markdown
Call memory_build_context with your current task before exploring the codebase.
```

## Turn off built-in memory

Copilot Memory stores facts and preferences of its own and competes with rekal. In VS Code, turn off the `chat.copilot.memory.enabled` setting ([VS Code memory docs](https://code.visualstudio.com/docs/agents/run/memory)). In an interactive Copilot CLI session, run `/memory off`. To turn it off everywhere, choose Don't use memories in your personal Copilot settings on GitHub ([About Copilot Memory](https://docs.github.com/en/copilot/concepts/prompting-and-context/copilot-memory)).

## Check that it works

In the Copilot CLI, `copilot mcp get rekal` shows the server's configuration and whether it is enabled. Inside a session, `/mcp get rekal` shows its status and the tools it provides ([Copilot CLI MCP docs](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers)). Expect `memory_build_context`, `memory_store` and `memory_delete`. In VS Code, run MCP: List Servers, select `rekal` and choose Show Output to see its log ([VS Code manage MCP servers](https://code.visualstudio.com/docs/agents/run/manage-mcp-servers)). Then ask the agent to call `memory_build_context` and check that the tool output comes back.
