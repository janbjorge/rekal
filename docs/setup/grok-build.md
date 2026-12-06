# Grok Build (Cursor)

Cursor is now called Grok Build ([cursor.com](https://cursor.com/)). It has two surfaces, the Agents Window editor and the `grok` Terminal UI, and both run rekal as a shell command.

## Install

Install rekal so that `rekal` is on your `PATH` ([Install rekal](../index.md#install)). To scope memory to one project, set `REKAL_PROJECT` in the shell environment that Grok Build inherits. Leave it unset for global memory. See [Environment variables](../reference.md#environment-variables) for the other settings.

## Tell the agent about rekal

rekal hooks run only in Claude Code, so tell the agent to recall. Both surfaces read `AGENTS.md` in the project root ([Rules docs](https://docs.grok.com/build/agents-window/rules)). Add the [instructions block](index.md#instructions-block) to it.

To apply it to every project in the editor, add the same block under Customize, then Rules, as a User Rule instead.

## Turn off built-in memory

The Terminal UI keeps its own cross-session memory, and it is on by default. Turn it off in `~/.grok/config.toml` ([Settings reference](https://docs.grok.com/build/settings/reference)):

```toml
[memory]
enabled = false
```

## Check that it works

Run `rekal health` in a terminal to confirm the install and the database. Then start a task and check that the agent runs `rekal recall` before it reads any files.
