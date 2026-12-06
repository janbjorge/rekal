# Gemini CLI

Gemini CLI runs rekal as a shell command.

## Install

Install rekal so that `rekal` is on your `PATH` ([Install rekal](../index.md#install)). To scope memory to one project, set `REKAL_PROJECT` in the shell environment that Gemini CLI inherits. Leave it unset for global memory. See [Environment variables](../reference.md#environment-variables) for the other settings.

## Tell the agent about rekal

rekal ships automatic hooks only for Claude Code, so in Gemini CLI nothing recalls memory on its own. Gemini CLI loads `GEMINI.md` files into every session, from `~/.gemini/GEMINI.md` for all projects and from `GEMINI.md` in the project and its parent directories ([Gemini CLI context docs](https://geminicli.com/docs/cli/gemini-md/)). Add the [instructions block](index.md#instructions-block) to one of them.

## Built-in memory

Gemini CLI saves facts when you ask it to remember something, by editing its `GEMINI.md` memory files ([Gemini CLI memory guide](https://geminicli.com/docs/cli/tutorials/memory-management/)). Ask the agent to store them in rekal instead, so that facts live in one place. The background extraction setting `experimental.autoMemory` is off by default; leave it off ([Gemini CLI configuration](https://geminicli.com/docs/reference/configuration/)).

## Check that it works

Run `rekal health` in a terminal to confirm the install and the database. Then start a task and check that the agent runs `rekal recall` before it reads any files.
