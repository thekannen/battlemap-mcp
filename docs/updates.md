# Updates and downloaded skills

How battlemap-mcp updates itself, and what it checks first. User steps are at
[knownframe.com/battlemap-mcp/docs/update-or-remove](https://knownframe.com/battlemap-mcp/docs/update-or-remove/).

## What you are asked

Nothing installs in the background. Once a day the companion asks GitHub for
the latest release's version number, and your assistant, Check connection and
the MCP Bridge panel in Dungeondraft's Settings say when a newer one exists.
To update, ask your assistant, or run `battlemap-mcp update` in a terminal.
The assistant shows you a preview first: the version, the download size and
what will happen. The companion refuses to download a version it has not
previewed in that chat, and installs the mod only after showing what it would
change. What you control is your answer to the assistant and your AI client's
own approval of each tool call (or the terminal's `[y/N]` question). Then the
companion:

1. downloads the release's signed list of files, `release-manifest.json`, and
   its signature, `release-manifest.json.sig`, from this repository's GitHub
   release for that version;
2. checks the signature against public keys built into your companion, the list's
   version against the release, and that the list is not older than one your
   computer has already accepted;
3. downloads the one archive for your computer named in that list, checking its
   size and SHA-256 against the list while it downloads;
4. unpacks it into `versions/<version>/` inside your companion folder, checks
   every file against the archive's own inventory, and runs the new program once
   to confirm it reports the expected version;
5. leaves your running version untouched. The new one starts with your next chat
   (the program your AI client is set up with hands over to it). If it does not
   finish starting three times, your previous version runs again by itself and
   that build is not installed again.

At the next update, older versions in `versions/` that nothing needs any more
are removed, and the assistant says how much space that freed. Never removed:
the version that starts next, the last one that worked, one a chat is still
running, or anything in that folder that is not a downloaded version.

The Dungeondraft mod comes from the new version's own files, after a preview you
are shown, and loads the next time you restart Dungeondraft. If the new mod
speaks a newer protocol than the version you are running, it is installed from
the new version instead, so chats still on the old one keep working.

One-step updating starts with 1.5.0: an older version cannot use it to get
1.5.0. On Windows, a release that replaces the program that starts the
companion (`battlemap-mcp.exe`) is refused here; download it and replace the
companion folder by hand that once.

A Python-package install (`uvx`, `uv tool`, `pipx`, `pip`), the `.deb`, the
Claude Code plugin and the Claude Desktop extension are never updated this way:
you are given the update command for that install instead.

## Map-making procedures (skills)

Skills can improve between releases. At most once a day the companion downloads
the newest skill set from this repository's `skills` release, signed the same
way, and keeps it only if the signature and every file's checksum match. It is
also refused if it holds anything but plain markdown: no links outside the set,
no web addresses, HTML, images, or invisible or look-alike characters. A set is
used only when your companion has every tool and argument its skills use and
your Dungeondraft mod is new enough; otherwise the copy packed with your
companion is used. `get_skill` reports which copy it served and why.

## What each request carries

Every request is an HTTPS `GET` to GitHub: `api.github.com` for the daily
version check, and `github.com` (redirected only to GitHub's file hosts) for
signed lists, signatures and archives. It carries the product name
(`User-Agent: battlemap-mcp`) and nothing about your installation, not even its
version: no cookies, no account, no body, no query string. GitHub sees your IP
address, as for any web request. Each download also has an overall time limit
(a minute for a list, fifteen minutes for an archive), so a slow connection
fails cleanly instead of holding the update open.

## What is verified

- **Who published it.** Releases and skill sets are signed with an ed25519 key
  the maintainer keeps offline. It is never in GitHub, CI or this repository,
  so changing release files on GitHub cannot make them pass.
- **That nothing changed.** Every downloaded file must match the size and
  SHA-256 in the signed list, and unpacked files must match the archive's
  inventory.
- **Where it comes from.** Every address is built into the companion: HTTPS to
  GitHub's release hosts only, redirects checked. No tool argument, assistant
  or file can point it elsewhere.
- **That it is not a replay.** A list older than one already accepted on your
  computer is refused.

What it does not cover: someone holding the maintainer's private key; software
on your computer that can already change your companion folder; and a
withheld release, which you would simply not be offered. The Windows companion
has no code-signing certificate; the macOS companion is notarized, but files the
companion downloads itself are not quarantined, so the signature check is what
protects them.

## Turning it off

Turning off **Check for updates** in Dungeondraft's Settings, MCP Bridge panel,
stops the daily update check, the daily skill download and updates through your
assistant: the companion then makes no request to GitHub, on its own or because
an assistant asked. The one exception is `battlemap-mcp update` typed by you in a
terminal. It says that automatic checks are off, checks once because you asked,
and shows the usual preview before anything is downloaded. It leaves the setting
off and starts nothing in the background.
While the setting is off it runs only where it can ask its question in a
terminal; `--yes` alone is refused. That guards against mistakes; it is not a
security boundary, since any program running as you, an assistant with a shell
included, can do what you can.

Setting `BATTLEMAP_MCP_UPDATE_CHECK=0` stops all of it and wins over the panel
either way. The typed command reads it from its own terminal: set it for your
user account to stop that command too. Set only in your AI client's settings
for this server, it does not reach a command you type. Your assistant can read these
settings but cannot change them.
