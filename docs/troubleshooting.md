# Updating and troubleshooting

## Updating

Upgrade rekal, then restart your agent so it starts the new server:

```bash
uv tool upgrade rekal    # or: pip install -U rekal
```

The schema migrates in place on the next start and keeps your memories, so you never run a migration by hand.

Update the Claude Code plugin as well, since its hooks run the rekal version the plugin pins. Third-party marketplaces do not auto-update by default ([auto-updates](https://code.claude.com/docs/en/discover-plugins#configure-auto-updates)), so refresh it by hand:

```bash
claude plugin marketplace update rekal
claude plugin install rekal-skills@rekal
```

If hooks or skills are still missing afterwards, Claude Code is serving a stale plugin cache. Clear it, restart Claude Code, and install the plugin again ([common issues](https://code.claude.com/docs/en/discover-plugins#common-issues)):

```bash
rm -rf ~/.claude/plugins/cache
```

## Troubleshooting

### The agent still writes to MEMORY.md

Check that `autoMemoryEnabled` is `false` in `~/.claude/settings.json`, and that `claude plugin list` shows `rekal-skills`.

### No memories show up in Claude Code

Memories arrive with your first prompt, not at session start, and only when one clears the relevance floor. Run `rekal recall --query "<your prompt>"` to see what the hook would inject; add `--project <name>` if `REKAL_PROJECT` is set in Claude Code's `settings.json` rather than in your shell, since without it the search misses project memories. If that prints memories but the session gets none, check that `uv` is on the `PATH` that Claude Code's hooks see, and that `REKAL_PROJECT` and `REKAL_DB_PATH` are set where the hooks can read them (see [Environment variables](reference.md#environment-variables)).

### Memories are not stored

`claude mcp list` should show `rekal`. If it does not, run the `claude mcp add` command from [Set up Claude Code](index.md#set-up-claude-code) again.

### Hooks or skills are missing after a plugin update

Clear the plugin cache as described in [Updating](#updating).
