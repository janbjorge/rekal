# Updating and troubleshooting

## Updating

Upgrade rekal:

```bash
uv tool upgrade rekal    # or: pip install -U rekal
```

The schema migrates in place the next time rekal opens the database and keeps your memories, so you never run a migration by hand.

rekal 4 removed the MCP server. If you upgrade from rekal 3, follow [Upgrading from rekal 3](setup/index.md#upgrading-from-rekal-3).

Update the Claude Code plugin as well, since its hooks run the rekal version the plugin pins. Third-party marketplaces do not auto-update by default ([keep plugins updated](https://code.claude.com/docs/en/plugins/install#keep-plugins-updated)), so refresh it by hand:

```bash
claude plugin marketplace update rekal
claude plugin install rekal-skills@rekal
```

If hooks or skills are still missing afterwards, run `/reload-plugins` and read the Errors tab in `/plugin` ([plugin troubleshooting](https://code.claude.com/docs/en/plugins/troubleshooting#plugin-doesnt-appear-or-its-skills-dont-show-up)). If that does not help, clear the plugin cache, restart Claude Code, and install the plugin again:

```bash
rm -rf ~/.claude/plugins/cache
```

## Troubleshooting

### The agent still writes to MEMORY.md

Check that `autoMemoryEnabled` is `false` in `~/.claude/settings.json`, and that `claude plugin list` shows `rekal-skills`.

### No memories show up in Claude Code

Memories arrive with your first prompt, not at session start, and only when one clears the relevance floor. Run `rekal recall --query "<your prompt>"` to see what the hook would inject; add `--project <name>` if `REKAL_PROJECT` is set in Claude Code's `settings.json` rather than in your shell, since without it the search misses project memories. If that prints memories but the session gets none, check that `uv` is on the `PATH` that Claude Code's hooks see, and that `REKAL_PROJECT` and `REKAL_DB_PATH` are set where the hooks can read them (see [Environment variables](reference.md#environment-variables)).

### Memories are not stored

Run `rekal health` from the agent's shell. If the command is not found, rekal is not on the `PATH` the agent's shell sees: install it with `uv tool install rekal`, or in Claude Code check that the plugin is installed, since its `SessionStart` hook puts rekal on that `PATH`. If `rekal store` exits with code 3, memory is read-only: unset `REKAL_READONLY` or make the database file writable.

### Hooks or skills are missing after a plugin update

Clear the plugin cache as described in [Updating](#updating).
