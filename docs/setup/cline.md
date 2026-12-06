# Cline

Cline runs rekal as a shell command, in the VS Code extension and in the Cline CLI.

## Install

Install rekal so that `rekal` is on your `PATH` ([Install rekal](../index.md#install)). To scope memory to one project, set `REKAL_PROJECT` in the shell environment that Cline inherits. Leave it unset for global memory. See [Environment variables](../reference.md#environment-variables) for the other settings.

## Tell the agent about rekal

rekal ships automatic recall hooks only for Claude Code, so Cline does not recall memory on its own. Cline reads `AGENTS.md` at the project root, and `~/.agents/AGENTS.md` for every project. It also reads workspace rules from `.clinerules/` or `.cline/rules/` ([Cline rules docs](https://docs.cline.bot/customization/cline-rules)). Add the [instructions block](index.md#instructions-block) to one of those files.

Cline has no built-in memory switch to turn off. Its Memory Bank is a set of rules and markdown files that you add yourself ([Cline Memory Bank docs](https://docs.cline.bot/best-practices/memory-bank)). If you use rekal, do not set up Memory Bank as well.

## Check that it works

Run `rekal health` in a terminal to confirm the install and the database. Then start a task and check that Cline runs `rekal recall` before it reads any files.
