# OpenCode

OpenCode runs rekal as a shell command.

## Install

Install rekal so that `rekal` is on your `PATH` ([Install rekal](../index.md#install)). To scope memory to one project, set `REKAL_PROJECT` in the shell environment that OpenCode inherits. Leave it unset for global memory. See [Environment variables](../reference.md#environment-variables) for the other settings.

## Tell the agent about rekal

rekal ships automatic recall hooks only for Claude Code, so OpenCode does not recall memory on its own. OpenCode reads `AGENTS.md` from the project root, and `~/.config/opencode/AGENTS.md` for every project ([OpenCode rules docs](https://opencode.ai/docs/instructions/)). Add the [instructions block](index.md#instructions-block) to one of them.

OpenCode documents no built-in cross-session memory, so there is nothing to turn off.

## Check that it works

Run `rekal health` in a terminal to confirm the install and the database. Then start a task and check that the agent runs `rekal recall` before it reads any files.
