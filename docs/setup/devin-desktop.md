# Devin Desktop (Windsurf)

Windsurf is now Devin Desktop, and its default agent is Devin Local ([Devin Desktop FAQ](https://docs.devin.ai/desktop/devin-desktop-faq), [Devin Local docs](https://docs.devin.ai/desktop/devin-local/overview)). After this page, Devin Local can call rekal's memory tools and recalls memory at the start of each task.

## Register the server

First [install rekal](../index.md#install). Devin Local shares its agent harness with Devin CLI, so it reads MCP servers from the Devin CLI config files ([Devin Local customizations](https://docs.devin.ai/desktop/devin-local/customizations)). The user file `~/.config/devin/mcp_config.json` applies to every project, and `.devin/mcp_config.json` in a repository applies to that project only ([MCP configuration](https://docs.devin.ai/cli/extensibility/mcp/configuration)).

Add rekal to `~/.config/devin/mcp_config.json` ([MCP configuration](https://docs.devin.ai/cli/extensibility/mcp/configuration)):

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

The `env` object sets environment variables for the server process. `REKAL_PROJECT` scopes memories to one project; leave it out for global memory. See [Environment variables](../reference.md#environment-variables) for the other settings.

## Recall at the start of a task

rekal's automatic hooks exist only for Claude Code, so Devin Local does not recall memory on its own. Devin Local reads `AGENTS.md` at the project root as an always-on rule, and `~/.config/devin/AGENTS.md` for every project ([Rules and AGENTS.md](https://docs.devin.ai/cli/extensibility/rules)). Add this line to one of them:

```markdown
Call memory_build_context with your current task before exploring the codebase.
```

Legacy Cascade had its own Memories feature, but Cascade no longer starts conversations ([Cascade (legacy)](https://docs.devin.ai/desktop/cascade)). Devin Local replaces memories with rules and skills, so there is no built-in memory to turn off ([Devin Desktop FAQ](https://docs.devin.ai/desktop/devin-desktop-faq)).

## Check that it works

Open the Customize page from the Agents window and click MCPs ([Devin Local customizations](https://docs.devin.ai/desktop/devin-local/customizations)). Set Install MCPs for to This computer. The list shows the servers your local agent loads, and `rekal` should be among them. Refresh the list if you edited the config while Devin Desktop was open.

Then start a task in a new conversation. Devin Local asks for approval before it calls an MCP tool by default, so approve the first `memory_build_context` call ([Devin Local customizations](https://docs.devin.ai/desktop/devin-local/customizations)).
