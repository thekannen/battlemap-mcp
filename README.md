# battlemap-mcp: a Dungeondraft MCP server

An AI collaborator for your Dungeondraft maps: a local bridge that lets your AI assistant (Claude Desktop, Claude Code, Codex, OpenCode, or any other MCP client) build, inspect, and refine the map you have open, using assets you already own.

**Documentation: [knownframe.com/battlemap-mcp/docs](https://knownframe.com/battlemap-mcp/docs/)** · **Setup video: [install it in five minutes](https://youtu.be/z4hD-ntjhGE)** (YouTube)

<img src="docs/media/tavern-build.gif" alt="An AI agent building a tavern interior in Dungeondraft, sped up" width="100%">

<sub>Sped up 11×; the full build took about five minutes. [Watch the narrated build](https://youtu.be/Okt4S9iLsyM) (YouTube).</sub>

## Support creators first

This is a local automation layer for your own Dungeondraft map-making session. It does **not** generate original assets or art for you; it drives what you already own in Dungeondraft. Please buy and support Dungeondraft, and support the artists whose asset packs you use.

## Supported mods

battlemap-mcp notices these Dungeondraft mods when they are loaded and works with them. Without them, nothing changes.

| Mod | What your assistant does with it |
|---|---|
| [Unofficial Patch](https://github.com/Moulkator/UnofficialPatch) by Moulk | Resizes maps up to 200 tiles a side and uses the Above Lights layer. Keeps your Free Transform shapes and groups when it moves or copies objects, and leaves the patch's extra terrain slots alone. |
| [Custom Snap Mod](https://github.com/Lievven/Snappy-Mod) by Lievven | Reads your square, hex or custom grid and, when you ask, places things on it, as your cursor would. It never changes your snap settings. |
| [Soft Shadows](https://github.com/Moulkator/SoftShadows) by Moulk | Adds, adjusts and removes soft shadows on objects, walls and paths, and keeps your own shadows when it moves, edits, deletes, undoes or copies them. Roof and pattern shadows are left as you set them. |
| Theme Search by Moulk | Searches objects by theme, such as "kitchen" or "tavern". |
| Better Terrain Tool by Moulk | Keeps its painted layers in place when a map is trimmed from the left or top, and saves its latest layers. |
| [Sketch Tool](https://github.com/Moulkator/SketchTool) by Moulk | Keeps your sketch notes out of the map images it exports, as Dungeondraft's own Export does. |
| Animated Doors by CePeU | Marks free-standing doors and objects as animated doors, changes their settings, and keeps those settings when it copies them. Doors set into walls are left out, as the mod leaves them. Its animated Universal VTT comes only from the mod's own Export window. |

Some steps depend on a mod's version, and run only on the versions they were checked against. Details: [Using other mods](https://knownframe.com/battlemap-mcp/docs/other-mods/).

## What you can make

Build a whole map from a brief, plan an encounter together, furnish one room, export to or rebuild from a Universal VTT file, or hand off tedious placement. See [example prompts](https://knownframe.com/battlemap-mcp/docs/example-prompts/).

## Videos

- [Install it in five minutes](https://youtu.be/z4hD-ntjhGE) with the Claude desktop app
- [Two ways to update](https://youtu.be/n8eLsJLZQKY): by hand, or by asking Claude Code
- [Build a tavern](https://youtu.be/Okt4S9iLsyM), from a short brief to a lit map
- [Design a two-floor magic shop](https://youtu.be/GflhKJFX9SI)
- [Build a harvest feast hall](https://youtu.be/kTVf01AOqyg) that turns into an ambush, with default assets and asset packs side by side
- [Rebuild a map from only its VTT file](https://youtu.be/W38H3SL1HJo)

All of them, plus Shorts: [knownframe.com/battlemap-mcp/videos](https://knownframe.com/battlemap-mcp/videos/) · [the YouTube playlist](https://www.youtube.com/playlist?list=PLLvJUovZmqhw).

## Get started

You need **Dungeondraft 1.2.0.1** and an AI app that can run local MCP servers, on the same computer. Follow **[Get started](https://knownframe.com/battlemap-mcp/docs/get-started/)**, then the [Windows](https://knownframe.com/battlemap-mcp/docs/windows/), [macOS](https://knownframe.com/battlemap-mcp/docs/macos/) or [Linux](https://knownframe.com/battlemap-mcp/docs/linux/) guide. Downloads are on the [Releases](https://github.com/thekannen/battlemap-mcp/releases) page. Prefer to watch? The [setup video](https://youtu.be/z4hD-ntjhGE) installs everything with the Claude desktop app, start to finish.

### Install with uv or pip

If you have [uv](https://docs.astral.sh/uv/) or Python 3.11 or newer, you can install the server from [PyPI](https://pypi.org/project/battlemap-mcp/) instead of downloading a companion (from 1.5.0):

```text
uv tool install battlemap-mcp
uv tool update-shell
```

Then, in a new terminal and with Dungeondraft closed:

```text
battlemap-mcp install
battlemap-mcp setup --client claude-code
```

**This installs the server. The Dungeondraft mod is a second step, which the tool does for you:** `install` copies it into your mods folder (or ask your assistant to install the bridge), and you still enable it in Dungeondraft. `setup` also takes `codex` and `opencode`.

Upgrade with `uv tool upgrade battlemap-mcp`, then run `battlemap-mcp install --force` and `battlemap-mcp setup --client claude-code --force` (which updates the skills), and restart Dungeondraft and your AI app. [The PyPI page](https://pypi.org/project/battlemap-mcp/) also covers `uvx`, `pipx` and `pip`.

### Debian and Ubuntu package

From 1.5.0, each release has a `battlemap-mcp_<version>_amd64.deb` for 64-bit Intel/AMD Linux. Download it from [Releases](https://github.com/thekannen/battlemap-mcp/releases), then:

```bash
sudo apt install ./battlemap-mcp_<version>_amd64.deb
```

The package installs the program only. Then, as yourself (not with `sudo`) and with Dungeondraft closed:

```bash
battlemap-mcp install
```

```bash
battlemap-mcp setup --client claude-code
```

`install` copies the mod into your mods folder, and you enable it in Dungeondraft. `setup` also takes `codex` and `opencode`. With a map open, check the connection with `battlemap-mcp doctor --live --brief`.

There is no package repository, so to update, install the next release's `.deb` the same way. Then run `battlemap-mcp install --force` and `battlemap-mcp setup --client claude-code --force`. `sudo apt remove battlemap-mcp` removes the program and leaves your settings, the mod and the skills. The package has not been tried with the editor on a native Linux desktop yet.

### Update

From 1.5.0, a downloaded companion can update in one step: ask your assistant to update, or run `battlemap-mcp update` in its folder. It shows what it will do and waits for your yes. Moving to 1.5.0 from an older version, and every other kind of install, uses that install's own upgrade; see [Update or remove](https://knownframe.com/battlemap-mcp/docs/update-or-remove/) and [how updates are checked](docs/updates.md).

<a id="5-include-your-asset-packs"></a>

### Include your asset packs

See [Include your asset packs](https://knownframe.com/battlemap-mcp/docs/asset-packs/).

### Install from Claude

Use the Claude desktop extension or the Claude Code plugin: see [Install from Claude](https://knownframe.com/battlemap-mcp/docs/install-from-claude/).

### Platform limits

- **Emoji on Windows.** A request containing most emoji (such as 😀; any character outside Unicode's Basic Multilingual Plane), such as a text label, is refused and nothing runs, even though the error says the command may have run. Dungeondraft on Windows does not keep those characters in labels either. Symbols such as ⚔ or ★ go through, though the label's font may draw nothing for them.
- **A pack's first load.** The first time Dungeondraft loads an asset pack, building its preview pictures can crash it (seen on Windows, macOS and Linux). Start it again and reopen the map; pictures already made are kept.

See [Platform limits](https://knownframe.com/battlemap-mcp/docs/known-limitations/#platform-limits).

### If something does not work

See [Troubleshooting](https://knownframe.com/battlemap-mcp/docs/troubleshooting/).

## Documentation

- [Example prompts](https://knownframe.com/battlemap-mcp/docs/example-prompts/)
- [Tool reference](https://knownframe.com/battlemap-mcp/docs/tools/): every tool, generated from the server
- [Technical reference](https://knownframe.com/battlemap-mcp/docs/technical-reference/) · [Known limitations](https://knownframe.com/battlemap-mcp/docs/known-limitations/)
- [Privacy](https://knownframe.com/battlemap-mcp/docs/privacy/) · [Legal and attribution](https://knownframe.com/battlemap-mcp/docs/legal/)

For contributors: [Bridge protocol](docs/PROTOCOL.md), [Developer installation](docs/developer-installation.md), [Building releases](docs/releases.md), [Contributing](CONTRIBUTING.md), [Changelog](CHANGELOG.md).

## Glama listing

battlemap-mcp is listed on [Glama](https://glama.ai/mcp/servers/thekannen/battlemap-mcp), where you can browse its tools and its quality score before installing.

[![thekannen/battlemap-mcp MCP server](https://glama.ai/mcp/servers/thekannen/battlemap-mcp/badges/score.svg)](https://glama.ai/mcp/servers/thekannen/battlemap-mcp)

## Affiliation and legal

`battlemap-mcp` is an independent, unofficial project and is **not** sponsored, operated, or endorsed by Megasploot or Tailwind Games, LLC. It does not include or redistribute Dungeondraft software, maps, or art assets. See [Legal and attribution](https://knownframe.com/battlemap-mcp/docs/legal/).
