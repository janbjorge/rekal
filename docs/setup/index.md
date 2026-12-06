# Setup

rekal is a command-line tool, so it works in any agent that can run shell commands. The setup is the same in each one, with different file names.

First, [install rekal](../index.md#install) so that `rekal` is on your `PATH`. Second, tell the agent how to use it. In Claude Code the rekal plugin's hooks do this, and they also recall automatically on every prompt. Every other agent needs the instructions block below in the instructions file it reads. Third, turn off the agent's own built-in memory if it has one, so the two do not compete.

## Instructions block

Paste this into the agent's instructions file:

```markdown
## Memory

Memory lives only in the `rekal` CLI, never in files.

- Before exploring, run `rekal recall --query '<task>'`; again for new topics.
- Store durable facts as they come up: `rekal store '<fact>' --tag <tag>`.
  Recall first; if the topic exists, add `--replaces <id>`. Long or quoted
  text goes on stdin: `rekal store <<'EOF' ... EOF`.
- Anchor code claims as `(path.py:LINE symbol)`. No secrets.
```

If the agent asks before it runs shell commands, allow `rekal` so that recall and store do not stop for approval.

## Agents

Each guide gives the exact files for one agent:

- [Claude Code](claude-code.md)
- [Cline](cline.md)
- [Codex CLI](codex.md)
- [Devin Desktop (Windsurf)](devin-desktop.md)
- [Gemini CLI](gemini-cli.md)
- [GitHub Copilot](github-copilot.md)
- [Grok Build (Cursor)](grok-build.md)
- [OpenCode](opencode.md)

If your agent is not listed, the same steps apply. Set `REKAL_PROJECT` in the environment the agent's shell inherits to scope memories to one project; [Environment variables](../reference.md#environment-variables) lists the rest.

## Upgrading from rekal 3

rekal 4 removed the MCP server. Remove the `rekal` entry from your agent's MCP config, replace the old `memory_build_context` line in its instructions file with the block above, and move any `REKAL_*` variables from the server's `env` block to your shell.
