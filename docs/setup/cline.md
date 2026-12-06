# Cline

After this page, Cline starts rekal as an MCP server and recalls relevant memories at the start of each task.

## Register the server

In the Cline VS Code extension, click the MCP Servers icon, open the Configure tab, and click Configure MCP Servers. The Cline CLI reads the same format from `~/.cline/data/settings/cline_mcp_settings.json` ([Cline MCP docs](https://docs.cline.bot/mcp/mcp-overview)). Add rekal under `mcpServers`, with environment variables in `env` ([Cline MCP docs](https://docs.cline.bot/mcp/mcp-overview)):

```json
{
  "mcpServers": {
    "rekal": {
      "command": "rekal",
      "args": ["mcp"],
      "env": {
        "REKAL_PROJECT": "my-project"
      },
      "disabled": false,
      "autoApprove": []
    }
  }
}
```

`REKAL_PROJECT` scopes memories to one project. Leave it out for global memory. See [Environment variables](../reference.md#environment-variables) for the other settings. If the `rekal` command is not found, [install rekal](../index.md#install) first.

From a terminal, the Cline CLI can add the same server without editing the file ([Cline CLI reference](https://docs.cline.bot/cli/cli-reference)):

```bash
cline mcp add rekal --yes -- rekal mcp
```

This command has no documented flag for environment variables. To set `REKAL_PROJECT`, add the `env` block to the settings file afterwards.

## Recall at the start of a task

rekal ships automatic recall hooks only for Claude Code, so Cline does not recall memory on its own. Cline reads `AGENTS.md` at the project root, and `~/.agents/AGENTS.md` for every project. It also reads workspace rules from `.clinerules/` or `.cline/rules/` ([Cline rules docs](https://docs.cline.bot/customization/cline-rules)). Add this line to one of those files:

```markdown
Call memory_build_context with your current task before exploring the codebase.
```

Cline has no built-in memory switch to turn off. Its Memory Bank is a set of rules and markdown files that you add yourself ([Cline Memory Bank docs](https://docs.cline.bot/best-practices/memory-bank)). If you use rekal, do not set up Memory Bank as well.

## Check that it works

Run `cline config mcp` to list the configured servers, and confirm that `rekal` is there ([Cline MCP docs](https://docs.cline.bot/mcp/mcp-overview)). In the extension, open the MCP Servers panel and confirm that rekal shows the tools `memory_build_context`, `memory_store`, and `memory_delete`. Then start a task and check that Cline calls `memory_build_context` first.
