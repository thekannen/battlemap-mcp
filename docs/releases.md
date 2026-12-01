# Building release packages

Releases are published on GitHub from a version tag. The workflow builds the Windows and Linux companions, the mod, and the wheel into a draft release. The macOS companions (Apple Silicon and Intel), and the Claude bundle that carries all four companions, are built, signed, and notarized on a Mac by the maintainer and attached to the draft before it is published. After the release is published, the workflow sends its Python packages to PyPI (see Publishing to PyPI). Windows companions are unsigned; their launcher is pinned across releases.

## Versions and local builds

Keep Python, mod, and plugin versions aligned; `set-version` also points the plugin at that version's bundle. From the repository root:

```text
python tools/release.py check
python tools/release.py set-version 1.0.0
python tools/release.py check --tag v1.0.0
python tools/release.py build --out dist/release --companion --tag v1.0.0
```

Use the intended version consistently; the version above is an example. The builder uses an isolated build environment and requires network access for dependencies. A companion's runtime dependencies are installed from `packaging/constraints.txt`, with exact versions and hash checking; its header says how to update it. Build each companion on its target OS/architecture. Resulting companions start without downloading a runtime.

Outputs include a universal `battlemap-mcp-mod-<version>.zip`, a Python wheel and source archive (both carry the mod and the skills), the native `battlemap-mcp-companion-<version>-<platform>` archive, on Linux a `battlemap-mcp_<version>_amd64.deb` (see The Debian package), and `SHA256SUMS`. Windows uses ZIP; macOS/Linux use tar.gz to preserve executable permissions and symlinks. Keep the complete extracted companion folder together.

After extracting an archive, run:

```text
python tools/release.py smoke PATH_TO_EXTRACTED_EXECUTABLE
```

This checks version, bundled payload identity, and MCP startup/tool discovery. It does not establish live editor acceptance, signing, or reproducible binary output. Retain the dependency inventory and test the exact downloaded files.

## The Debian package

A Linux companion build also packs the same folder as a `.deb` with `dpkg-deb`, which Debian and Ubuntu already have; no other tool is needed. Elsewhere, or without `dpkg-deb`, the build says it is skipping the package, and the release assembly then refuses a Linux set without it.

It installs the folder in `/opt/battlemap-mcp`, links `/usr/bin/battlemap-mcp` to it, and puts the licence and notices in `/usr/share/doc/battlemap-mcp/`. It has only a control file: no maintainer scripts run, and nothing touches a home folder. `Depends` names the build host's glibc or newer, so build releases on the oldest supported Ubuntu. Owners, permissions, compression and file times are fixed, so one companion folder packs to the same bytes with the same `dpkg-deb`; the companion itself is not byte-reproducible. `SOURCE_DATE_EPOCH` overrides the time.

The build smoke-tests the package without installing it: it extracts it into a scratch folder, checks every placed path and the control scripts, and runs the companion inside. To repeat that on a downloaded package, on Linux:

```text
python tools/release.py smoke PATH_TO_DEB
```

The hosted Linux job also installs it with `apt`, runs `--version`, removes it, and fails if anything it placed remains. That does not test the editor: before a release claims a distribution, install the package on it, run `setup` and `doctor --live --brief`, and check a live map. There is no APT repository and no signing key; `SHA256SUMS` covers the download.

## Hosted builds

The workflow checks the repository identity, versions, and the offline gate, then builds Windows x64 and Linux x64 companions. Each archive is extracted and smoke-tested before the assets are assembled with `SHA256SUMS`.

Manual workflow dispatch produces artifacts retained for 14 days. Pushing a matching version tag also creates a draft release. Only that draft job has repository write permission, and it does not run repository code. The draft is never published automatically, and existing releases are not overwritten.

## Publishing to PyPI

The `pypi` job publishes `battlemap-mcp` by [trusted publishing](https://docs.pypi.org/trusted-publishers/): PyPI trusts this repository's workflow, and no API token exists or is stored. It runs only for a pushed version tag, after the gate, the companion builds and the draft.

**A version on PyPI can never be replaced.** So the job publishes only from a published GitHub release: it downloads that release's wheel and source archive, checks both against its `SHA256SUMS`, and uploads those exact files, the ones that were scanned and tested. While the release is still a draft it fails and uploads nothing.

For each release: on the tag push, the `signed` job runs as soon as the draft exists, fails because the release is still a draft, and `pypi` is skipped. That is expected, and nothing waits for approval yet. Publish the GitHub release (step 4 under Before publishing), then use **Re-run failed jobs** on that run: `signed` runs again, and `pypi` then waits for your approval under Actions. Do not re-run every job, which fails at the draft step because the release exists. GitHub allows a re-run only within 30 days of the run, so publish within that time. Then check that `uvx battlemap-mcp@latest --version` reports the new version. A version with a bad upload can only be yanked on PyPI and replaced by a new version number.

One-time setup, by the owner:

1. On GitHub, under the repository's **Settings > Environments**, create an environment named `pypi`. Add yourself as a **required reviewer** and leave **Prevent self-review** off, or you cannot approve a run you started. Under deployment branches and tags allow only tags matching `v*`.
2. On PyPI, signed in with two-factor authentication, open **Account settings > Publishing** and add a **pending publisher** for GitHub:
   - PyPI project name: `battlemap-mcp`
   - Owner: `thekannen`
   - Repository name: `battlemap-mcp`
   - Workflow name: `release.yml`
   - Environment name: `pypi`
3. A pending publisher does not reserve the name; the first successful upload creates the project and claims it. Publish soon after adding it.

## The Windows launcher

The Windows companion is a small launcher, `battlemap-mcp.exe`, with the Python program beside it in `battlemap-mcp.pkg`. Every release ships the **same launcher bytes**, recorded in `packaging/windows-launcher.json`, so the antivirus reputation and Microsoft clearance a launcher earns carry over from release to release instead of starting again with each new build. Only the `.pkg` changes per release.

Whenever a launcher is pinned, the Windows build downloads it, checks its SHA-256, and puts it in place of the one it just compiled; the extracted archive's smoke test checks the hash again. On a tag push the workflow also refuses to build when no launcher is pinned, so the first launcher of a generation must be published, and its pin committed, before the release that ships it is tagged.

A launcher changes only when PyInstaller is upgraded, because a launcher runs only its own PyInstaller's `.pkg` format, or when its icon changes, because the icon is built into it. To publish one (for a generation already set in `packaging/windows-launcher.json`, start at step 2):

1. For a new generation, raise `generation` in `packaging/windows-launcher.json` and clear `sha256` and `url` to `null`. For a PyInstaller upgrade, also raise `pyinstaller` in `packaging/build-requirements.txt` and set the same version in the pin.
2. Run the release workflow manually. Download the `windows-launcher-candidate` artifact, which holds the launcher and its `SHA256`.
3. Scan it with VirusTotal. If Microsoft flags it, submit it to Microsoft as a false positive and wait for the clearance.
4. Publish it as a prerelease, so the update check never reports it:

   ```text
   gh release create windows-launcher-N battlemap-mcp.exe --prerelease --title "Windows launcher N" --notes "Pinned launcher for releases built with PyInstaller X.Y.Z."
   ```

5. Record its `sha256` and download `url` in `packaging/windows-launcher.json`, and commit. Tagged builds then ship exactly this file.

## Maintainer-built assets

The macOS companions and the Claude bundle (`battlemap-mcp-<version>.mcpb`, which carries all four companions and is both the Claude Desktop extension and the Claude Code plugin's server) need the maintainer's Apple signing identity, so the maintainer builds, signs and notarizes them on a Mac, adds them to the draft and regenerates `SHA256SUMS`. A bundle built without notarization is for local testing only and is never published.

Once every asset is attached, the maintainer signs a release manifest with a key kept offline and uploads `release-manifest.json` and `release-manifest.json.sig`. A companion installs an update only when that signature and every checksum match. After publication, the workflow's `signed` job verifies the manifest with the companion's own verifier, and the `pypi` job publishes only the packages it lists.

`.claude-plugin/plugin.json` names the bundle by its release URL, and `release.py set-version` keeps it current. That URL only works once the release is published, so `main` must not reach users before then: the version commit is tagged on a release branch, and `main` is fast-forwarded to it only after publishing.

## Before publishing

1. Set the CHANGELOG heading's date before tagging: the release page's notes are built from the tagged commit, and an undated heading is refused.
2. Scan every download with VirusTotal, including the Python packages, the `.deb`, the `.mcpb`, and the Windows launcher and `battlemap-mcp.pkg` inside the Windows ZIP. Fix a detection at its source before publishing.
3. Install the exact draft downloads on each platform, connect a client, and run a live map check, including save and reopen. Install the downloaded `.mcpb` in Claude Desktop and connect it from a cold start.
4. Publish the draft. Then install the plugin in Claude Code from the release branch and connect it from a cold start: its bundle URL works only now. Only then fast-forward `main` to the tagged commit, which is what plugin users receive.
5. Re-run the failed jobs and approve the `pypi` job (see Publishing to PyPI), only after step 4's checks of the published release.
6. Update the release's directory listings, which point at its `.mcpb` and so can only follow publication.

## Release order at a glance

1. If the launcher's pin is empty, publish the launcher first (see The Windows launcher).
2. Commit the version and dated CHANGELOG on a release branch, and push a `v` tag there; the workflow builds the draft.
3. The maintainer adds the macOS companions and the Claude bundle, and regenerates `SHA256SUMS`.
4. Run the checks above, sign the release manifest and upload it, publish, and fast-forward `main`.
5. Re-run the failed jobs, then approve the `pypi` job.
6. Update the directory listings.
