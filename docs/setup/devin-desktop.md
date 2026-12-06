# Devin Desktop (Windsurf)

Windsurf is now Devin Desktop, and its default agent is Devin Local ([Devin Desktop FAQ](https://docs.devin.ai/desktop/devin-desktop-faq), [Devin Local docs](https://docs.devin.ai/desktop/devin-local/overview)). This page sets rekal up for Devin Local.

## Install

Install rekal so that `rekal` is on your `PATH` ([Install rekal](../index.md#install)). To scope memory to one project, set `REKAL_PROJECT` in the shell environment that Devin Local inherits. Leave it unset for global memory. See [Environment variables](../reference.md#environment-variables) for the other settings.

## Tell the agent about rekal

rekal's automatic hooks exist only for Claude Code, so Devin Local does not recall memory on its own. Devin Local reads `AGENTS.md` at the project root as an always-on rule, and `~/.config/devin/AGENTS.md` for every project ([Rules and AGENTS.md](https://docs.devin.ai/cli/extensibility/rules)). Add the [instructions block](index.md#instructions-block) to one of them.

Legacy Cascade had its own Memories feature, but Cascade no longer starts conversations ([Cascade (legacy)](https://docs.devin.ai/desktop/cascade)). Devin Local replaces memories with rules and skills, so there is no built-in memory to turn off ([Devin Desktop FAQ](https://docs.devin.ai/desktop/devin-desktop-faq)).

## Check that it works

Run `rekal health` in a terminal to confirm the install and the database. Then start a task in a new conversation and check that Devin Local runs `rekal recall` before it reads any files.
