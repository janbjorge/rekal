# GitHub Copilot

GitHub Copilot runs rekal as a shell command in VS Code agent mode and in the Copilot CLI.

## Install

Install rekal so that `rekal` is on your `PATH` ([Install rekal](../index.md#install)). To scope memory to one project, set `REKAL_PROJECT` in the shell environment that Copilot inherits. Leave it unset for global memory. See [Environment variables](../reference.md#environment-variables) for the other settings.

## Tell the agent about rekal

rekal's automatic hooks exist only for Claude Code, so Copilot does not recall memory on its own. In VS Code, the Copilot harness reads `.github/copilot-instructions.md` or `AGENTS.md` at the repository root ([VS Code custom instructions](https://code.visualstudio.com/docs/agent-customization/custom-instructions)). The Copilot CLI reads the same two files, plus `~/.copilot/copilot-instructions.md` for all repositories ([Copilot CLI custom instructions](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-custom-instructions)). Add the [instructions block](index.md#instructions-block) to one of them.

## Turn off built-in memory

Copilot Memory stores facts and preferences of its own and competes with rekal. In VS Code, turn off the `chat.copilot.memory.enabled` setting ([VS Code memory docs](https://code.visualstudio.com/docs/agents/run/memory)). In an interactive Copilot CLI session, run `/memory off`. To turn it off everywhere, choose Don't use memories in your personal Copilot settings on GitHub ([About Copilot Memory](https://docs.github.com/en/copilot/concepts/prompting-and-context/copilot-memory)).

## Check that it works

Run `rekal health` in a terminal to confirm the install and the database. Then start a task and check that the agent runs `rekal recall` before it reads any files.
