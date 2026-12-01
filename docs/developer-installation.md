# Developer installation from source

Contributors can use [uv](https://docs.astral.sh/uv/getting-started/installation/)
and an authorized checkout. These commands are for development, not the normal
release install. Install uv first and open a shell that can find it.

From the checkout root:

```text
uv build --wheel ./server --out-dir ./dist
uv tool install --python 3.11 --force --reinstall ./dist/battlemap_mcp-1.5.0-py3-none-any.whl
uv tool update-shell
```

Use the wheel filename actually produced. If uv cannot provision Python, resolve
its reported error first; `uv python install 3.11` explicitly installs the requested
version. Reopen your shell/application after a PATH change. The release companion
avoids these prerequisites. A source install takes the newest `mcp` 2.2 release;
release builds pin the exact SDK version they ship.

With Dungeondraft closed and a writable mods folder configured, either extract
the release mod ZIP and run `battlemap-mcp setup --client codex`, or use the
combined developer installer:

```text
battlemap-mcp install --dry-run --client codex
battlemap-mcp install --client codex
```

Use `--client claude-code` for Claude Code. `setup` also accepts
`--client opencode`, which installs skills and registers through
`opencode mcp add --global` (OpenCode 2), or prints the `opencode.json` entry
to add by hand (OpenCode 1). To replace existing bridge/skills,
add `--force` to preview and install; the installer keeps dated backups outside
active discovery folders. It checks destination access before asking for
confirmation, though permissions can still change between preview and writing.
It neither silently selects another directory nor changes Dungeondraft ACLs.

To install a published release rather than a checkout, see the
[PyPI page](https://pypi.org/project/battlemap-mcp/).

`setup` needs a persistent tool launcher, not a disposable `uvx` cache environment. For
updates, pull the intended revision, rebuild/reinstall its wheel, then replace
the matching mod before restarting Dungeondraft and reconnecting the MCP client.
A source install never updates itself, though like any install it checks GitHub
once a day for a newer release and newer map-making procedures (see
[privacy](PRIVACY.md)).

See [Building and releasing packages](releases.md) for versioning and Actions.
