# Gemini CLI

This page connects rekal to Gemini CLI as an MCP server and tells the agent to recall memory at the start of each task. You need to [install rekal](../index.md#install) first.

## Register the server

Gemini CLI reads MCP servers from the `mcpServers` object in `settings.json`. The user file is `~/.gemini/settings.json` and applies to every project. The project file is `.gemini/settings.json` in the project root ([Gemini CLI MCP docs](https://geminicli.com/docs/tools/mcp-server/)). Add this to the user file:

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

Leave out the `env` block for global memory. The other options are listed under [Environment variables](../reference.md#environment-variables).

You can also add the server from the shell. The `-s` flag picks the scope and defaults to `project`, and `-e` sets an environment variable ([Gemini CLI MCP docs](https://geminicli.com/docs/tools/mcp-server/)):

```bash
gemini mcp add -s user -e REKAL_PROJECT=my-project rekal rekal mcp
```

## Recall at the start of a task

rekal ships automatic hooks only for Claude Code, so in Gemini CLI nothing recalls memory on its own. Gemini CLI loads `GEMINI.md` files into every session, from `~/.gemini/GEMINI.md` for all projects and from `GEMINI.md` in the project and its parent directories ([Gemini CLI context docs](https://geminicli.com/docs/cli/gemini-md/)). Add this line to one of them:

```markdown
Call memory_build_context with your current task before exploring the codebase.
```

## Built-in memory

Gemini CLI saves facts when you ask it to remember something, by editing its `GEMINI.md` memory files ([Gemini CLI memory guide](https://geminicli.com/docs/cli/tutorials/memory-management/)). Ask rekal to store them instead, so facts live in one place. The background extraction setting `experimental.autoMemory` is off by default; leave it off ([Gemini CLI configuration](https://geminicli.com/docs/reference/configuration/)).

## Check that it works

Run `gemini mcp list` in your shell, or `/mcp` inside a session, and look for `rekal` with the status `Connected` ([Gemini CLI MCP docs](https://geminicli.com/docs/tools/mcp-server/)). Stdio servers show as `Disconnected` in an untrusted folder; run `gemini trust` to trust it. Then start a task and confirm that the agent calls `memory_build_context`.
