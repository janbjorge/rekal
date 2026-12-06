# Codex CLI

Codex CLI runs rekal as a shell command.

## Install

Install rekal so that `rekal` is on your `PATH` ([Install rekal](../index.md#install)). To scope memory to one project, set `REKAL_PROJECT` in the shell environment that Codex inherits. Leave it unset for global memory. See [Environment variables](../reference.md#environment-variables) for the other settings.

## Tell the agent about rekal

rekal hooks run only in Claude Code, so Codex does not recall memory without an instruction. Codex reads `~/.codex/AGENTS.md` for global guidance and `AGENTS.md` files from the project root down to the working directory ([Codex AGENTS.md docs](https://learn.chatgpt.com/docs/agent-configuration/agents-md)). Add the [instructions block](index.md#instructions-block) to one of them.

## Turn off built-in memory

Codex has its own memories feature. It is off by default, and `features.memories` is its switch ([Codex memories](https://learn.chatgpt.com/docs/customization/memories?surface=cli), [Codex configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)). If you turned it on, turn it off in `~/.codex/config.toml` so the two memory systems do not compete:

```toml
[features]
memories = false
```

## Check that it works

Run `rekal health` in a terminal to confirm the install and the database. Then start a task and check that Codex runs `rekal recall` before it reads any files.
