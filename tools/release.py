"""Build versioned, allowlisted release artifacts in an isolated environment."""

from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import threading
import tomllib
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOD_FILES = (
    "mcp_bridge.ddmod",
    "scripts/tools/mcp_bridge.gd",
    "LICENSE",
    "icons/mcp_bridge.png",
)
# Text payload, held to LF. The panel icon is binary: a PNG header itself
# contains a CR byte (\x89PNG\r\n), so it is exempt from require_lf.
MOD_TEXT_FILES = tuple(name for name in MOD_FILES if not name.endswith(".png"))
# Desktop shells drop these into any directory a user browses, at any depth.
OS_METADATA = frozenset({".DS_Store", "Thumbs.db", "desktop.ini", ".AppleDouble"})
# Artifacts the running editor writes back into a payload directory, by path
# relative to that directory. Both these and OS_METADATA are gitignored and are
# never archived, because build_mod writes MOD_FILES explicitly. validate_tree
# used to reject them anyway as unexpected payload, so a macOS checkout whose
# mod/ folder had been opened in Finder, or any checkout Dungeondraft had
# generated its mod icon into, could not package a release at all. The
# allowlist still rejects everything else, which is what guards against a
# stray log or key sitting in the payload directory.
# The panel icon used to be generated INTO this folder at runtime and was
# tolerated here; now it is a real, shipped file drawn by
# the icon generator, and the bridge only reads it.
MOD_ARTIFACTS: frozenset[str] = frozenset()
MOD_ROOT = "battlemap-mcp-bridge"
SERVER_FILES = (
    "__init__.py",
    "__main__.py",
    "arrangement.py",
    "cropping.py",
    "asset_packs.py",
    "asset_search.py",
    "bridge_client.py",
    "cli.py",
    "client_config.py",
    "colors.py",
    "companion_update.py",
    "errors.py",
    "floorplan.py",
    "geometry.py",
    "handshake.py",
    "image_import.py",
    "pack_contents.py",
    "installer.py",
    "layout.py",
    "lifecycle.py",
    "mapfile.py",
    "placement.py",
    "preflight.py",
    "safe_fetch.py",
    "scene.py",
    "server.py",
    "shared_walls.py",
    "signed_manifest.py",
    "skill_updates.py",
    "skills.py",
    "snapping.py",
    "state_paths.py",
    "timing.py",
    "update_staging.py",
    "updates.py",
    "user_settings.py",
    "uvtt.py",
    "validation.py",
)
SKILL_FILES = (
    "skill-index.json",
    "skills-sequence.json",
    "_shared/build-loop.md",
    "_shared/review-rubric.md",
    "_shared/style-bible.md",
    *(
        f"battlemap-{name}/SKILL.md"
        for name in (
            "art-direction",
            "composition-audit",
            "environments",
            "interiors",
            "lighting-hierarchy",
            "material-language",
            "visual-review",
            "vtt-rebuild",
        )
    ),
)
# Beside pyproject.toml: the package index page and the license texts.
PACKAGE_TEXTS = ("README.md", "LICENSE", "NOTICE.md")
VERSION_RE = r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"


def python_runtime_license():
    for directory in (Path(sys.base_prefix), Path(sysconfig.get_path("stdlib"))):
        for name in ("LICENSE.txt", "LICENSE"):
            candidate = directory / name
            if candidate.is_file():
                return candidate
    raise ValueError("Python runtime license not found")


def versions(root):
    result = {
        "server/pyproject.toml": tomllib.loads(
            (root / "server/pyproject.toml").read_text(encoding="utf-8")
        )["project"]["version"],
        "server/battlemap_mcp/__init__.py": re.search(
            r'__version__ = "([^"]+)"',
            (root / "server/battlemap_mcp/__init__.py").read_text(encoding="utf-8"),
        ).group(1),
    }
    for name in (
        f"mod/{MOD_ROOT}/mcp_bridge.ddmod",
        ".claude-plugin/plugin.json",
        ".claude-plugin/marketplace.json",
    ):
        path = root / name
        if not path.exists() and name != ".claude-plugin/marketplace.json":
            raise ValueError(f"Missing required version manifest: {name}")
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if "version" in data:
                result[name] = data["version"]
            for plugin in data.get("plugins", []):
                if "version" in plugin:
                    result[name + ":" + plugin["name"]] = plugin["version"]
    return result


def check_versions(root, tag=None):
    found = versions(root)
    if len(set(found.values())) != 1:
        raise ValueError(f"Release version mismatch: {found}")
    version = next(iter(found.values()))
    plugin = json.loads(
        (root / ".claude-plugin/plugin.json").read_text(encoding="utf-8")
    )
    bundle = plugin.get("mcpServers")
    if bundle is not None and bundle != mcpb_url(version):
        raise ValueError(
            f"plugin.json mcpServers is {bundle!r}, not this release's bundle "
            f"{mcpb_url(version)!r}"
        )
    if not re.fullmatch(VERSION_RE, version):
        raise ValueError(f"Invalid version: {version}")
    if tag is not None and tag != "v" + version:
        raise ValueError(f"Release tag {tag!r} does not match v{version}")
    return version


def _set_top_level_version(text, version, name):
    """Rewrite the top-level "version" value only, keeping the file's layout.

    A nested "version" (a dependency, a schema entry) can come first in the
    text, so each occurrence is tried in turn and kept only when the parsed
    result differs from the original in the top-level version alone.
    """
    expected = json.loads(text)
    if "version" not in expected:
        return text
    expected["version"] = version
    for match in re.finditer(r'("version"\s*:\s*")[^"]+', text):
        candidate = (
            text[: match.start()] + match.group(1) + version + text[match.end() :]
        )
        if json.loads(candidate) == expected:
            return candidate
    raise ValueError(f"Cannot find the top-level version string in {name}")


def set_version(root, version):
    if not re.fullmatch(VERSION_RE, version):
        raise ValueError("Invalid version")
    for name in versions(root):
        if ":" in name:
            continue
        path = root / name
        original = path.read_text(encoding="utf-8")
        if path.suffix == ".toml":
            updated = re.sub(
                r'(?m)^version = "[^"]+"', f'version = "{version}"', original, count=1
            )
        elif path.suffix == ".py":
            updated = re.sub(
                r'__version__ = "[^"]+"', f'__version__ = "{version}"', original
            )
        else:
            updated = _set_top_level_version(original, version, name)
        if name == ".claude-plugin/plugin.json":
            updated = re.sub(
                r'("mcpServers"\s*:\s*")[^"]+',
                lambda m: m.group(1) + mcpb_url(version),
                updated,
            )
        path.write_text(updated, encoding="utf-8", newline="\n")
    market = root / ".claude-plugin/marketplace.json"
    if market.exists():
        data = json.loads(market.read_text(encoding="utf-8"))
        for plugin in data.get("plugins", []):
            if "version" in plugin:
                plugin["version"] = version
        market.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    check_versions(root)


def validate_tree(base, allowed=None, artifacts=frozenset()):
    if base.is_symlink():
        raise ValueError(f"Symlink payload: {base}")
    for path in base.rglob("*"):
        if path.name in OS_METADATA:
            continue
        if path.relative_to(base).as_posix() in artifacts:
            continue
        if path.is_symlink():
            raise ValueError(f"Symlink payload: {path}")
        if (
            path.is_file()
            and allowed is not None
            and path.relative_to(base).as_posix() not in allowed
        ):
            raise ValueError(f"Unexpected payload file: {path.relative_to(base)}")


def require_lf(base, names):
    """Refuse CR bytes, so every host bundles the same payload bytes.

    The companion is frozen on each platform's own checkout while the mod ZIP
    comes from the Linux job. v1.0.0's Windows runner converted to CRLF, and
    `smoke` compared that payload with the same converted checkout, so nothing
    noticed until the installed mod failed the checker. .gitattributes keeps
    these LF; this is what fails the build if it stops doing so.
    """
    for name in names:
        if b"\r" in (base / name).read_bytes():
            raise ValueError(
                f"CRLF line endings in release payload {name}; "
                "check out with the repository's .gitattributes"
            )


def sdist_files():
    """Everything the source archive may hold, as paths inside it."""
    payload = "battlemap_mcp/bridge_payload/" + MOD_ROOT
    return {
        "PKG-INFO",
        "pyproject.toml",
        "hatch_build.py",
        *PACKAGE_TEXTS,
        *(f"battlemap_mcp/{name}" for name in SERVER_FILES),
        *(f"{payload}/{name}" for name in MOD_FILES),
        *(f"battlemap_mcp/skills_payload/{name}" for name in SKILL_FILES),
    }


def sdist_members(archive):
    """The paths inside a source archive, without its top folder."""
    with tarfile.open(archive) as tar:
        return {m.name.split("/", 1)[1] for m in tar.getmembers() if not m.isdir()}


def check_sdist(archive):
    """The source archive is published, so it holds exactly sdist_files()."""
    names = sdist_members(archive)
    expected = sdist_files()
    if names != expected:
        raise ValueError(
            f"{archive.name} has unexpected {sorted(names - expected)} "
            f"or lacks {sorted(expected - names)}"
        )


def build_mod(root, out, version):
    base = root / "mod" / MOD_ROOT
    validate_tree(base, MOD_FILES, MOD_ARTIFACTS)
    require_lf(base, MOD_TEXT_FILES)
    out.mkdir(parents=True, exist_ok=True)
    archive = out / f"battlemap-mcp-mod-{version}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zipped:
        for name in MOD_FILES:
            zipped.write(base / name, f"{MOD_ROOT}/{name}")
    return archive


# The MCP SDK a frozen companion ships, exactly. pyproject allows any 2.2.x,
# and a release used to take whatever was newest on the day it was built: 1.1.0
# shipped mcp 2.2.0, and a build on 2026-10-05 picked up 2.3.0 unannounced.
# A new SDK can change what a client sees on connect (see handshake.py for
# the cold-start failure the 2026-07-28 protocol era brought), so raise this
# deliberately, and only after a cold-start test in a real client.
MCP_SDK_PINS = ("mcp==2.2.0", "mcp-types==2.2.0")
# The companion's whole runtime closure, with hashes. Its header says how to
# regenerate it. It also holds cryptography below 49 on Intel macOS only: mcp
# pulls it in through pyjwt[crypto], and it stopped publishing Intel macOS
# wheels at 49.0.0. Building it from source there links the wrong OpenSSL, and
# the frozen companion cannot import it.
CONSTRAINTS = "packaging/constraints.txt"


def runtime_install_args(root, wheel, work):
    """pip arguments that install the built wheel and its locked dependencies.

    A hash anywhere puts pip in hash-checking mode, where every requirement
    needs one, so the wheel built a moment ago is listed with its own.
    MCP_SDK_PINS repeats the constraints on purpose: a build whose two pins
    disagree stops here. --force-reinstall hash-checks even a package the
    build tools already brought in, and --only-binary refuses a source
    archive, whose own build requirements nothing pins.
    """
    requirement = work / "companion-requirement.txt"
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    requirement.write_text(
        f"{wheel.as_uri()} --hash=sha256:{digest}\n", encoding="utf-8"
    )
    return [
        "install",
        "--require-hashes",
        "--only-binary=:all:",
        "--force-reinstall",
        "-c",
        root / CONSTRAINTS,
        "-r",
        requirement,
        *MCP_SDK_PINS,
    ]


def version_constraints(root):
    """The constraints file without its hashes, for installs that add dev tools.

    pip cannot hash-check those: an editable install and unlisted tools have
    no hash. They still get the versions a release ships.
    """
    lines = (root / CONSTRAINTS).read_text(encoding="utf-8").splitlines()
    return "".join(
        line.removesuffix("\\").rstrip() + "\n"
        for line in lines
        if line and not line[0].isspace() and not line.startswith("#")
    )


# The build tools' closure, with hashes, resolved from build-requirements.txt.
BUILD_CONSTRAINTS = "packaging/build-constraints.txt"


def build_tool_install_args(root):
    """pip arguments that install the build tools and all they pull in."""
    return [
        "install",
        "--require-hashes",
        "--only-binary=:all:",
        "-r",
        root / BUILD_CONSTRAINTS,
    ]


def locked_requirement(root, name):
    """One package's pin and hashes from BUILD_CONSTRAINTS, as requirement text."""
    entry = []
    for line in (root / BUILD_CONSTRAINTS).read_text(encoding="utf-8").splitlines():
        hashed = bool(entry) and line.lstrip().startswith("--hash=")
        if hashed or line.startswith(f"{name}=="):
            entry.append(line)
        elif entry:
            break
    if not entry:
        raise ValueError(f"{name} is not locked in {BUILD_CONSTRAINTS}")
    return "\n".join(entry) + "\n"


def run(*args, **kwargs):
    subprocess.run([str(a) for a in args], check=True, **kwargs)


# Windows antivirus false positives.
#
# PyInstaller's prebuilt Windows bootloader is the same file in every
# PyInstaller app, malware included, so heuristic engines score it on sight:
# v1.0.1's companion drew 2/70 on VirusTotal (SecureAge "Malicious", Skyhigh
# "BehavesLike.Win64.Dropper"). Windows builds therefore compile their own
# bootloader and refuse to package the stock one, and the executable carries
# a version resource naming what it is. This is the prebuilt run.exe shipped by
# both the pinned pyinstaller wheel and its sdist.
STOCK_WINDOWS_BOOTLOADER = (
    "c384e3d8007a0117ec61c8ff5c0e9032e398de1a25c3103978e9f02b43ab7145"
)


def compile_windows_bootloader(root, python, work):
    """Reinstall the pinned PyInstaller from source with a freshly built bootloader.

    Needs a C compiler; GitHub's Windows runners have MSVC. The source archive
    is hash-checked like every other build tool, and builds with the locked
    setuptools already installed: an isolated build environment would fetch
    unpinned, unhashed ones.
    """
    requirement = work / "pyinstaller-requirement.txt"
    requirement.write_text(locked_requirement(root, "pyinstaller"), encoding="utf-8")
    run(
        python,
        "-m",
        "pip",
        "install",
        "--require-hashes",
        "--force-reinstall",
        "--no-deps",
        "--no-binary",
        "pyinstaller",
        "--no-build-isolation",
        "-r",
        requirement,
        env={**os.environ, "PYINSTALLER_COMPILE_BOOTLOADER": "1"},
    )
    package = subprocess.run(
        [
            str(python),
            "-c",
            "import os, PyInstaller; print(os.path.dirname(PyInstaller.__file__))",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    bootloader = Path(package) / "bootloader/Windows-64bit-intel/run.exe"
    digest = hashlib.sha256(bootloader.read_bytes()).hexdigest()
    if digest == STOCK_WINDOWS_BOOTLOADER:
        raise ValueError("PyInstaller kept its prebuilt Windows bootloader")
    print(f"compiled Windows bootloader: {digest}")
    return digest


def windows_pyinstaller_args(root, work, launcher):
    """What makes the Windows executable identify itself instead of looking
    like every other PyInstaller build: a version resource, the Knownframe
    icon in place of PyInstaller's default (which unsigned malware shares),
    and no UPX packing, another antivirus heuristic."""
    icon = root / "packaging/icon.ico"
    if not icon.is_file():
        raise ValueError(f"Windows icon missing: {icon}")
    version_file = work / "version_info.txt"
    version_file.write_text(windows_version_info(launcher))
    return ["--version-file", version_file, "--icon", icon, "--noupx"]


def windows_version_info(launcher):
    """PyInstaller --version-file text: an unlabelled executable scores worse.

    It names the launcher generation, never the release: the launcher is
    reused across releases, so nothing in it may change per release.
    """
    generation = launcher["generation"]
    numbers = (generation, 0, 0, 0)
    label = f"launcher {generation} (PyInstaller {launcher['pyinstaller']})"
    strings = {
        "CompanyName": "Knownframe",
        "FileDescription": "battlemap-mcp: MCP server for Dungeondraft",
        "FileVersion": label,
        "Comments": (
            "Connects AI assistants to a running Dungeondraft. Runs "
            "battlemap-mcp.pkg from its own folder. "
            "https://github.com/thekannen/battlemap-mcp"
        ),
        "InternalName": "battlemap-mcp",
        "LegalCopyright": "Copyright (c) 2026 Brandon Florian, thekannen. MIT License.",
        "OriginalFilename": "battlemap-mcp.exe",
        "ProductName": "battlemap-mcp",
        "ProductVersion": label,
    }
    table = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())
    return (
        "VSVersionInfo(\n"
        f"  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3F,"
        " flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),\n"
        f"  kids=[StringFileInfo([StringTable('040904B0', [{table}])]),"
        " VarFileInfo([VarStruct('Translation', [1033, 1200])])],\n"
        ")\n"
    )


# The pinned Windows launcher.
#
# A PyInstaller exe is the bootloader with the whole Python payload appended,
# so every release had a new hash, and the antivirus reputation the last one
# had earned, Microsoft's clearance included, started again from zero. In
# 1.1.0, Microsoft's ML verdict flipped between builds that differed only in
# the PE timestamp. Windows builds therefore keep the payload OUT of the exe
# (append_pkg=False: battlemap-mcp.pkg beside it) and ship the same
# launcher bytes every release, recorded in packaging/windows-launcher.json.
# A launcher only changes on a PyInstaller upgrade, which bumps its
# generation; the bootloader and the .pkg format must come from the same
# PyInstaller, which load_launcher_pin enforces.
LAUNCHER_PIN = "packaging/windows-launcher.json"
SHA256_HEX = re.compile(r"[0-9a-f]{64}")


def load_launcher_pin(root):
    """Read and check the pinned launcher record. sha256/url are null until
    the first launcher of a generation is published."""
    pin = json.loads((root / LAUNCHER_PIN).read_text(encoding="utf-8"))
    if not isinstance(pin.get("generation"), int) or pin["generation"] < 1:
        raise ValueError(f"{LAUNCHER_PIN}: generation must be a positive integer")
    stamp = pin.get("build_timestamp")
    if not isinstance(stamp, int) or stamp <= 0:
        raise ValueError(f"{LAUNCHER_PIN}: build_timestamp must be an integer")
    requirements = (root / "packaging/build-requirements.txt").read_text()
    (pyinstaller,) = (
        line.strip().split("==", 1)[1]
        for line in requirements.splitlines()
        if line.strip().lower().startswith("pyinstaller==")
    )
    if pin.get("pyinstaller") != pyinstaller:
        raise ValueError(
            f"{LAUNCHER_PIN} is for PyInstaller {pin.get('pyinstaller')}, but the "
            f"build pins {pyinstaller}. A launcher only runs the .pkg format of its "
            "own PyInstaller: bump the generation, clear sha256 and url, and "
            "publish a new launcher."
        )
    digest, url = pin.get("sha256"), pin.get("url")
    if (digest is None) != (url is None):
        raise ValueError(f"{LAUNCHER_PIN}: set sha256 and url together")
    if digest is not None and not SHA256_HEX.fullmatch(digest):
        raise ValueError(f"{LAUNCHER_PIN}: sha256 must be 64 lowercase hex digits")
    if url is not None and not url.startswith("https://github.com/"):
        raise ValueError(f"{LAUNCHER_PIN}: url must be a GitHub release download")
    return pin


def windows_spec(spec):
    """Rewrite a generated spec so the payload ships beside the exe."""
    text = spec.read_text(encoding="utf-8")
    anchor = "    exclude_binaries=True,\n"
    if text.count(anchor) != 1:
        raise ValueError("generated spec has no single EXE(exclude_binaries=True)")
    spec.write_text(
        text.replace(anchor, anchor + "    append_pkg=False,\n"), encoding="utf-8"
    )


def pinned_launcher_bytes(pin, launcher_file=None):
    """The pinned launcher, from a local copy or its release URL, by hash."""
    if launcher_file is not None:
        data = Path(launcher_file).read_bytes()
    else:
        import urllib.request

        with urllib.request.urlopen(pin["url"], timeout=60) as response:
            data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != pin["sha256"]:
        raise ValueError(
            f"pinned launcher hash mismatch: got {digest}, {LAUNCHER_PIN} says "
            f"{pin['sha256']}"
        )
    return data


def pin_windows_launcher(
    bundle, pin, launcher_file=None, require=False, candidate_dir=None
):
    """Swap the freshly built launcher for the pinned one.

    The fresh one is kept in candidate_dir when given: it is what a new
    generation is published from. Returns a short description of what
    shipped.
    """
    executable = bundle / "battlemap-mcp.exe"
    package = bundle / "battlemap-mcp.pkg"
    if not package.is_file():
        raise ValueError("Windows build has no battlemap-mcp.pkg beside the exe")
    built = executable.read_bytes()
    built_digest = hashlib.sha256(built).hexdigest()
    print(f"built Windows launcher: {built_digest} ({len(built)} bytes)")
    if candidate_dir is not None:
        candidate_dir = Path(candidate_dir)
        candidate_dir.mkdir(parents=True, exist_ok=True)
        (candidate_dir / "battlemap-mcp.exe").write_bytes(built)
        (candidate_dir / "SHA256").write_text(
            f"{built_digest}  battlemap-mcp.exe\n", encoding="utf-8"
        )
    if pin["sha256"] is None:
        if require:
            raise ValueError(
                f"{LAUNCHER_PIN} pins no launcher, and this build requires one. "
                "Publish a launcher first; see docs/releases.md."
            )
        print("WARNING: no pinned launcher; shipping the freshly built one")
        return f"unpinned {built_digest}"
    executable.write_bytes(pinned_launcher_bytes(pin, launcher_file))
    same = "identical to" if built_digest == pin["sha256"] else "replacing"
    print(f"pinned Windows launcher {pin['sha256']} ({same} the fresh build)")
    return f"pinned {pin['sha256']}"


# macOS notarization.
#
# Unsigned builds are killed by Gatekeeper the moment they run, and on the
# Terminal path with no message at all -- just SIGKILL and exit 137. That was
# the outcome of the first clean macOS install run, so signing is the fix that
# makes a Mac install work at all.
#
# Credentials never appear here, in the repository, or on a command line. The
# maintainer creates a notarytool keychain profile once:
#
#   xcrun notarytool store-credentials <profile> \
#       --apple-id <id> --team-id <team> --password <app-specific-password>
#
# and this passes only the profile NAME. Signing identity likewise comes from
# the keychain by name.
MACHO_MAGIC = (
    b"\xcf\xfa\xed\xfe",  # 64-bit little-endian
    b"\xce\xfa\xed\xfe",  # 32-bit little-endian
    b"\xca\xfe\xba\xbe",  # universal
)


def is_macho(path):
    """Return whether the file starts with a Mach-O magic number."""
    try:
        with open(path, "rb") as handle:
            return handle.read(4) in MACHO_MAGIC
    except OSError:
        return False


def sign_bundle(bundle, identity):
    """Sign every Mach-O in the bundle, nested first, then the executable.

    Hardened runtime and a secure timestamp are both required for
    notarization; without either, submission is accepted and the result comes
    back Invalid.
    """
    executable = bundle / "battlemap-mcp"
    if not executable.is_file():
        raise ValueError(f"Companion executable missing: {executable}")
    nested = sorted(
        (
            p
            for p in bundle.rglob("*")
            if p.is_file() and not p.is_symlink() and p != executable and is_macho(p)
        ),
        key=lambda p: len(p.parts),
        reverse=True,
    )
    for target in [*nested, executable]:
        run(
            "codesign",
            "--force",
            "--timestamp",
            "--options",
            "runtime",
            "--sign",
            identity,
            target,
        )
    # Verify before spending a notarization round trip on a bad signature.
    run("codesign", "--verify", "--strict", "--verbose=2", executable)
    return len(nested) + 1


def write_inventory(bundle):
    """Record every shipped file's hash, as the bundle will be published."""
    inventory = {
        p.relative_to(bundle).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(bundle.rglob("*"))
        if p.is_file() and not p.is_symlink() and p.name != "INVENTORY.json"
    }
    (bundle / "INVENTORY.json").write_text(
        json.dumps(inventory, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


def seal_bundle(bundle, out, identity=None, notary_profile=None):
    """Sign (with an identity), inventory, then notarize (with a profile).

    Signing rewrites every Mach-O, so an inventory taken earlier lists hashes
    no shipped file has. Every bundle goes through here, signed or not."""
    if identity:
        signed = sign_bundle(bundle, identity)
        print(f"{bundle.name}: signed {signed} Mach-O file(s) with {identity!r}")
    write_inventory(bundle)
    if notary_profile:
        submission = notarize_bundle(bundle, out, notary_profile)
        submission.unlink(missing_ok=True)
        print(f"{bundle.name}: notarization accepted")


def _anonymous(info):
    # Archive members name no account: a local build would otherwise carry
    # the builder's user name and uid in every header.
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def write_tarball(archive, bundle):
    with tarfile.open(archive, "w:gz", dereference=False) as tar:
        tar.add(bundle, arcname=bundle.name, filter=_anonymous)


def notarize_bundle(bundle, out, profile):
    """Submit the signed bundle and wait for Apple's verdict.

    Returns the path of the zip submitted. The ticket is published against the
    signature hashes, so the shipped .tar.gz is covered by it; Gatekeeper looks
    the ticket up online. A loose folder cannot be stapled, so a first run on a
    machine with no network can still be refused -- shipping a .dmg or .pkg is
    what would make it work offline.
    """
    submission = out / f"{bundle.name}-notarize.zip"
    if submission.exists():
        submission.unlink()
    # ditto, not zip: it preserves the symlinks and metadata the signature
    # covers, and a plain zip invalidates them.
    run("ditto", "-c", "-k", "--keepParent", bundle, submission)
    run(
        "xcrun",
        "notarytool",
        "submit",
        submission,
        "--keychain-profile",
        profile,
        "--wait",
    )
    return submission


def validate_companion_links(bundle):
    """Retain native library symlinks only when their targets stay in the bundle."""
    for path in bundle.rglob("*"):
        if path.is_symlink() and not path.resolve().is_relative_to(bundle.resolve()):
            raise ValueError(f"Companion symlink escapes archive: {path.name}")


def smoke(executable, via=None):
    """Check a frozen companion's payload, version, CLI and MCP startup.

    via: start it through this command instead, e.g. ["/bin/sh", launch.sh]
    for an MCP bundle; the payload is still checked beside `executable`.
    """
    executable = executable.resolve()
    command = [str(part) for part in via] if via else [str(executable)]
    if executable.suffix.lower() == ".exe" and not via:
        check_windows_launcher(executable)
    payloads = list(executable.parent.rglob("bridge_payload/battlemap-mcp-bridge"))
    if len(payloads) != 1:
        raise ValueError("Frozen bridge payload missing or duplicated")
    payload = payloads[0]
    for name in MOD_FILES:
        if (payload / name).read_bytes() != (
            ROOT / "mod" / MOD_ROOT / name
        ).read_bytes():
            raise ValueError(f"Frozen bridge payload mismatch: {name}")
    for name in SKILL_FILES:
        if (payload.parent.parent / "skills_payload" / name).read_bytes() != (
            ROOT / "skills" / name
        ).read_bytes():
            raise ValueError(f"Frozen skills payload mismatch: {name}")
    with tempfile.TemporaryDirectory(prefix="dd-mcp-smoke-") as scratch:
        env = os.environ.copy()
        for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
            env.pop(key, None)
        for key in (
            "HOME",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "XDG_CONFIG_HOME",
            "XDG_STATE_HOME",
            "CODEX_HOME",
        ):
            env[key] = scratch
        version = subprocess.check_output(
            [*command, "--version"], cwd=scratch, env=env, text=True, timeout=30
        )
        if version.splitlines()[:1] != [f"battlemap-mcp {check_versions(ROOT)}"]:
            raise ValueError(f"Unexpected frozen version: {version}")
        invalid = subprocess.run(
            [*command, "invalid-release-smoke-command"],
            cwd=scratch,
            env=env,
            capture_output=True,
            timeout=30,
            check=False,
        )
        if invalid.returncode == 0:
            raise ValueError("Frozen CLI incorrectly accepted an invalid command")
        messages = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "release-smoke", "version": "1"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ]
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as errors:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=errors,
                text=True,
                encoding="utf-8",
                cwd=scratch,
                env=env,
            )
            responses = queue.Queue()

            def read_responses():
                for line in process.stdout:
                    responses.put(line)
                responses.put(None)

            reader = threading.Thread(target=read_responses, daemon=True)
            reader.start()
            try:
                for message in messages:
                    process.stdin.write(json.dumps(message) + "\n")
                    process.stdin.flush()
                    if "id" not in message:
                        continue
                    line = responses.get(timeout=45)
                    if line is None:
                        errors.seek(0)
                        raise ValueError(f"MCP exited before response: {errors.read()}")
                    response = json.loads(line)
                    if response.get("id") != message["id"] or "result" not in response:
                        raise ValueError(f"Invalid MCP response: {response}")
                    if message["method"] == "tools/list" and not response["result"].get(
                        "tools"
                    ):
                        raise ValueError("MCP companion reported no tools")
                process.stdin.close()
                if process.wait(timeout=20) != 0:
                    raise ValueError("MCP companion exited unsuccessfully")
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=20)
                process.stdout.close()
                reader.join(timeout=5)


def check_windows_launcher(executable):
    """A Windows bundle is the launcher plus its .pkg, and when a launcher is
    pinned the shipped exe must be exactly it. Smoke runs again on the
    extracted archive, so this also gates what users download."""
    if not executable.with_suffix(".pkg").is_file():
        raise ValueError(
            f"{executable.with_suffix('.pkg').name} missing beside the exe"
        )
    pin = load_launcher_pin(ROOT)
    if pin["sha256"] is not None:
        digest = hashlib.sha256(executable.read_bytes()).hexdigest()
        if digest != pin["sha256"]:
            raise ValueError(
                f"shipped launcher {digest} is not the pinned {pin['sha256']}"
            )


def write_shortcuts(bundle, system):
    """Create clickable entry points without changing PATH or installing runtimes."""
    actions = {
        "Connect Codex": "setup --client codex --yes",
        "Connect Claude Code": "setup --client claude-code --yes",
        "Connect OpenCode": "setup --client opencode --yes",
        "Check connection": "doctor --live --brief",
    }
    for name, arguments in actions.items():
        if system == "Windows":
            content = (
                "@echo off\nsetlocal DisableDelayedExpansion\n"
                f'"%~dp0battlemap-mcp.exe" {arguments}\n'
                'set "dd_result=%errorlevel%"\n'
                "echo.\npause\nexit /b %dd_result%\n"
            )
            (bundle / f"{name}.cmd").write_text(
                content, encoding="utf-8", newline="\r\n"
            )
        else:
            content = (
                "#!/bin/sh\n"
                'bundle_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1\n'
                f'"$bundle_dir/battlemap-mcp" {arguments}\n'
                'dd_result=$?\nprintf "\\nPress Enter to close..."\nread -r answer\n'
                'exit "$dd_result"\n'
            )
            path = bundle / f"{name}.command"
            path.write_text(content, encoding="utf-8")
            path.chmod(0o755)


# The .deb: the Linux companion laid out for apt (docs/releases.md). The
# package installs the same folder the tarball holds under /opt and links it
# onto PATH. It has no maintainer scripts, and nothing in it touches a home
# folder: each user still runs `install` and `setup`.
DEB_PACKAGE = "battlemap-mcp"
# The only package built: there is no Linux ARM release.
DEB_ARCH = "amd64"
# The time every packaged file carries, unless SOURCE_DATE_EPOCH says another.
DEB_TIMESTAMP = 1790000000
# Beside the installed executable; the update notice looks for it (updates.py).
DEB_MARKER = "DEB-PACKAGE"
# A noreply address: the field is required, and the package is public.
DEB_MAINTAINER = "thekannen <thekannen@users.noreply.github.com>"
DEB_NOTICES = ("NOTICE.md", "PYTHON-LICENSE.txt", "DEPENDENCIES.json")


def deb_name(version):
    return f"{DEB_PACKAGE}_{version}_{DEB_ARCH}.deb"


def deb_control(version, installed_kib, libc):
    """The control file. The frozen companion needs the build host's glibc or
    newer, which is why releases are built on the oldest Ubuntu runner."""
    return (
        f"Package: {DEB_PACKAGE}\n"
        f"Version: {version}\n"
        f"Architecture: {DEB_ARCH}\n"
        f"Maintainer: {DEB_MAINTAINER}\n"
        f"Installed-Size: {installed_kib}\n"
        f"Depends: libc6 (>= {libc}), zlib1g\n"
        "Section: utils\n"
        "Priority: optional\n"
        "Homepage: https://github.com/thekannen/battlemap-mcp\n"
        "Description: MCP server connecting AI assistants to Dungeondraft\n"
        " Lets an AI assistant build and refine the map open in a running\n"
        " Dungeondraft. Self-contained: no Python needed. Dungeondraft itself is\n"
        " not included.\n"
        " .\n"
        " Installing this package changes nothing in anyone's home folder. Each\n"
        " user then runs, with Dungeondraft closed:\n"
        f"  {DEB_PACKAGE} install\n"
        f"  {DEB_PACKAGE} setup --client claude-code\n"
        " (or codex, or opencode), enables Battlemap MCP Bridge in Dungeondraft, opens a map\n"
        " and checks the connection with:\n"
        f"  {DEB_PACKAGE} doctor --live --brief\n"
    )


def stage_deb(bundle, root, version, libc, timestamp):
    """Lay out the package tree for dpkg-deb from a finished companion folder.

    Modes and times are set here, so neither the builder's umask nor the
    checkout's file times reach the package.
    """
    companion = root / "opt" / DEB_PACKAGE
    shutil.copytree(bundle, companion, symlinks=True)
    (companion / DEB_MARKER).write_text(
        "Installed from the .deb; apt upgrades and removes this folder.\n",
        encoding="utf-8",
    )
    write_inventory(companion)
    link = root / "usr/bin" / DEB_PACKAGE
    link.parent.mkdir(parents=True)
    # Absolute, as Debian policy has it for links between top-level folders.
    link.symlink_to(f"/opt/{DEB_PACKAGE}/{DEB_PACKAGE}")
    doc = root / "usr/share/doc" / DEB_PACKAGE
    doc.mkdir(parents=True)
    shutil.copy2(bundle / "LICENSE", doc / "copyright")
    for name in DEB_NOTICES:
        shutil.copy2(bundle / name, doc / name)
    shutil.copytree(bundle / "THIRD_PARTY_NOTICES", doc / "THIRD_PARTY_NOTICES")
    installed_kib = sum(
        -(-p.lstat().st_size // 1024)
        for p in root.rglob("*")
        if p.is_symlink() or p.is_file()
    )
    control = root / "DEBIAN/control"
    control.parent.mkdir()
    control.write_text(
        deb_control(version, installed_kib, libc),
        encoding="utf-8",
        newline="\n",
    )
    for path in (root, *root.rglob("*")):
        if not path.is_symlink():
            executable = path.is_dir() or path.stat().st_mode & 0o111
            path.chmod(0o755 if executable else 0o644)
        os.utime(path, (timestamp, timestamp), follow_symlinks=False)


def build_deb(bundle, out, version, arch):
    """Package a Linux companion, or say why not and return None."""
    if platform.system() != "Linux" or arch != "x64":
        print(
            "Skipping the .deb: it is built only on Linux, from the 64-bit Intel/AMD "
            "companion."
        )
        return None
    if shutil.which("dpkg-deb") is None:
        print("Skipping the .deb: dpkg-deb is not installed on this computer.")
        return None
    # With no argument this reports the build host's own glibc.
    library, libc = platform.libc_ver()
    if library != "glibc" or not libc:
        raise ValueError("the .deb states a glibc version; this build host has none")
    # A fixed time, so one companion folder always packs to the same bytes.
    timestamp = int(os.environ.get("SOURCE_DATE_EPOCH") or DEB_TIMESTAMP)
    out.mkdir(parents=True, exist_ok=True)
    target = out / deb_name(version)
    with tempfile.TemporaryDirectory(prefix="dd-mcp-deb-") as temporary:
        tree = Path(temporary) / "root"
        stage_deb(bundle, tree, version, libc, timestamp)
        # xz: every supported dpkg reads it, and so does Python's tarfile.
        run(
            "dpkg-deb",
            "--root-owner-group",
            "-Zxz",
            "--build",
            tree,
            target,
            env={**os.environ, "SOURCE_DATE_EPOCH": str(timestamp)},
        )
    return target


def check_deb_tree(root):
    """An extracted package places only these. Returns the executable."""
    places = (
        ("opt", DEB_PACKAGE),
        ("usr", "bin", DEB_PACKAGE),
        ("usr", "share", "doc", DEB_PACKAGE),
    )
    for path in root.rglob("*"):
        if path.is_dir() and not path.is_symlink():
            continue
        parts = path.relative_to(root).parts
        if not any(parts[: len(place)] == place for place in places):
            raise ValueError(
                f"the .deb places an unexpected file: {path.relative_to(root).as_posix()}"
            )
    link = root / "usr/bin" / DEB_PACKAGE
    wanted_target = f"/opt/{DEB_PACKAGE}/{DEB_PACKAGE}"
    if not link.is_symlink() or os.readlink(link) != wanted_target:
        raise ValueError(f"usr/bin/{DEB_PACKAGE} must link to {wanted_target}")
    doc = root / "usr/share/doc" / DEB_PACKAGE
    for name in ("copyright", *DEB_NOTICES):
        if not (doc / name).is_file():
            raise ValueError(f"the .deb lacks usr/share/doc/{DEB_PACKAGE}/{name}")
    if not (doc / "THIRD_PARTY_NOTICES").is_dir():
        raise ValueError("the .deb lacks the third-party notices")
    executable = root / "opt" / DEB_PACKAGE / DEB_PACKAGE
    if not executable.is_file():
        raise ValueError("the .deb lacks the companion executable")
    return executable


def smoke_deb(deb):
    """Extract a .deb into a scratch root, without installing it, and smoke
    the companion inside. The /usr/bin link is checked, not followed: it
    names the installed path."""
    if shutil.which("dpkg-deb") is None:
        raise ValueError("checking a .deb needs dpkg-deb; run this on Linux")
    deb = deb.resolve()
    with tempfile.TemporaryDirectory(prefix="dd-mcp-deb-smoke-") as temporary:
        scratch = Path(temporary)
        run("dpkg-deb", "-e", deb, scratch / "control")
        scripts = sorted(p.name for p in (scratch / "control").iterdir())
        if scripts != ["control"]:
            raise ValueError(f"the .deb may carry only a control file, not {scripts}")
        run("dpkg-deb", "-x", deb, scratch / "root")
        smoke(check_deb_tree(scratch / "root"))


def build(
    root,
    out,
    companion=False,
    tag=None,
    sign_identity=None,
    notary_profile=None,
    launcher_file=None,
    require_pinned_launcher=False,
    launcher_candidate=None,
):
    if sign_identity or notary_profile:
        # Check this first: discovering it after a multi-minute build is the
        # kind of thing that trains people to skip signing.
        if platform.system() != "Darwin":
            raise ValueError(
                "signing and notarization are macOS-only; Windows builds are deliberately unsigned"
            )
        if not (sign_identity and notary_profile):
            raise ValueError(
                "pass both --sign-identity and --notary-profile: notarizing an "
                "unsigned bundle always comes back Invalid"
            )
    version = check_versions(root, tag)
    check_release_inputs(root, tagged=tag is not None)
    windows = companion and os.name == "nt"
    # Read the pin before a multi-minute build, so a stale one fails first.
    launcher = load_launcher_pin(root) if windows else None
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    artifacts = [build_mod(root, out, version)]
    validate_tree(root / "skills", SKILL_FILES)
    require_lf(root / "skills", SKILL_FILES)
    with tempfile.TemporaryDirectory(prefix="dd-mcp-build-") as temporary:
        work = Path(temporary)
        # Stage explicit source inputs, never freeze the developer environment.
        stage = work / "source"
        package = stage / "server/battlemap_mcp"
        package.mkdir(parents=True)
        unexpected = {
            p.name for p in (root / "server/battlemap_mcp").glob("*.py")
        } - set(SERVER_FILES)
        if unexpected:
            raise ValueError(f"Unexpected server source files: {sorted(unexpected)}")
        for name in SERVER_FILES:
            path = root / "server/battlemap_mcp" / name
            if path.is_symlink():
                raise ValueError(f"Symlink source: {path}")
            shutil.copy2(path, package / path.name)
        for name in ("pyproject.toml", "hatch_build.py", *PACKAGE_TEXTS):
            shutil.copy2(root / "server" / name, stage / "server" / name)
        ignore_metadata = shutil.ignore_patterns(*OS_METADATA)
        shutil.copytree(root / "mod", stage / "mod", ignore=ignore_metadata)
        shutil.copytree(root / "skills", stage / "skills", ignore=ignore_metadata)
        environment = work / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        python = environment / (
            "Scripts/python.exe" if os.name == "nt" else "bin/python"
        )
        run(python, "-m", "pip", *build_tool_install_args(root))
        if windows:
            compile_windows_bootloader(root, python, work)
        # With neither --sdist nor --wheel, build makes the source archive and
        # then the wheel from it, which proves the archive is complete.
        run(python, "-m", "build", "--no-isolation", "--outdir", out, stage / "server")
        stem = f"battlemap_mcp-{version.replace('-', '_')}"
        wheel = out / f"{stem}-py3-none-any.whl"
        sdist = out / f"{stem}.tar.gz"
        for built in (wheel, sdist):
            if not built.exists():
                raise ValueError(f"Expected package missing: {built.name}")
        check_sdist(sdist)
        with zipfile.ZipFile(wheel) as zipped:
            prefix = f"battlemap_mcp/bridge_payload/{MOD_ROOT}/"
            payload_names = {
                name.removeprefix(prefix)
                for name in zipped.namelist()
                if name.startswith(prefix)
            }
            if payload_names != set(MOD_FILES):
                raise ValueError("Wheel bridge payload has unexpected or missing files")
            for name in MOD_FILES:
                if (
                    zipped.read(prefix + name)
                    != (root / "mod" / MOD_ROOT / name).read_bytes()
                ):
                    raise ValueError(f"Wheel bridge payload mismatch: {name}")
        artifacts += [wheel, sdist]
        if companion:
            run(python, "-m", "pip", *runtime_install_args(root, wheel, work))
            # Python 3.11 venvs include setuptools. PyInstaller then bundles its
            # pkg_resources runtime hook, which fails to import in the frozen
            # companion; nothing at runtime needs setuptools.
            run(python, "-m", "pip", "uninstall", "--yes", "setuptools")
            entry = work / "launcher.py"
            entry.write_text(
                "from battlemap_mcp.cli import main\n"
                "if __name__ == '__main__':\n    raise SystemExit(main())\n"
            )
            windows_args = (
                windows_pyinstaller_args(root, work, launcher) if windows else []
            )
            run(
                python,
                "-m",
                "PyInstaller.utils.cliutils.makespec",
                "--onedir",
                "--name",
                "battlemap-mcp",
                "--collect-all",
                "battlemap_mcp",
                "--collect-data",
                "mcp",
                "--copy-metadata",
                "battlemap-mcp",
                "--specpath",
                work,
                *windows_args,
                entry,
                cwd=work,
            )
            spec = work / "battlemap-mcp.spec"
            environment_vars = os.environ.copy()
            if windows:
                windows_spec(spec)
                # A fixed PE timestamp, so CI rebuilds a byte-identical
                # launcher while its toolchain is unchanged.
                environment_vars["SOURCE_DATE_EPOCH"] = str(launcher["build_timestamp"])
            run(
                python,
                "-m",
                "PyInstaller",
                "--noconfirm",
                "--clean",
                "--distpath",
                work / "dist",
                "--workpath",
                work / "build",
                spec,
                cwd=work,
                env=environment_vars,
            )
            bundle = work / "dist/battlemap-mcp"
            for provenance in bundle.rglob("direct_url.json"):
                # pip records the temporary wheel path; it is not runtime metadata.
                provenance.unlink()
            if windows:
                pin_windows_launcher(
                    bundle,
                    launcher,
                    launcher_file,
                    require_pinned_launcher,
                    launcher_candidate,
                )
            shutil.copy2(root / "LICENSE", bundle / "LICENSE")
            # MIT requires each upstream notice to travel with its derived code.
            shutil.copy2(root / "NOTICE.md", bundle / "NOTICE.md")
            python_license = python_runtime_license()
            shutil.copy2(python_license, bundle / "PYTHON-LICENSE.txt")
            shutil.copy2(root / "packaging/INSTALL.txt", bundle / "INSTALL.txt")
            write_shortcuts(bundle, platform.system())
            # Preserve distribution-provided legal notices and record resolved versions.
            collector = root / "packaging/collect_notices.py"
            run(python, collector, bundle)
            smoke(
                bundle / ("battlemap-mcp.exe" if os.name == "nt" else "battlemap-mcp")
            )
            validate_companion_links(bundle)
            # The two flags were checked as a pair above.
            seal_bundle(bundle, out, sign_identity, notary_profile)
            system = {"Windows": "windows", "Darwin": "macos", "Linux": "linux"}[
                platform.system()
            ]
            machine = platform.machine().lower()
            arch = {
                "amd64": "x64",
                "x86_64": "x64",
                "arm64": "arm64",
                "aarch64": "arm64",
            }.get(machine)
            if arch is None:
                raise ValueError(f"Unsupported architecture: {machine}")
            stem = out / f"battlemap-mcp-companion-{version}-{system}-{arch}"
            if os.name == "nt":
                artifacts.append(
                    Path(
                        shutil.make_archive(
                            str(stem), "zip", bundle.parent, bundle.name
                        )
                    )
                )
            else:
                archive = Path(str(stem) + ".tar.gz")
                write_tarball(archive, bundle)
                artifacts.append(archive)
            deb = build_deb(bundle, out, version, arch)
            if deb is not None:
                smoke_deb(deb)
                artifacts.append(deb)
    (out / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
            for p in artifacts
        ),
        encoding="utf-8",
    )
    return artifacts


# MCP bundle (.mcpb): one file that is both a Claude Desktop extension and the
# MCP server of the Claude Code plugin. It carries every platform's
# companion, because a plugin names ONE bundle URL and Desktop's
# platform_overrides are keyed by OS, not architecture.
#
# Measured on 2026-09-25: Claude Code's extraction turns symlinks
# into small text files holding the target, which left PyInstaller's
# bootloader unable to load Python; replacing them with real files broke the
# macOS code signature ("code signature invalid"); re-signing that layout with
# the Developer ID worked. So: no symlinks, macOS trees signed AFTER the copy.
MCPB_PLATFORMS = ("windows-x64", "macos-arm64", "macos-x64", "linux-x64")
MCPB_LAUNCHER = """#!/bin/sh
# Start this computer's companion. exec replaces the shell, so the AI client
# stays the companion's parent and its exit watchdog still sees it.
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
case "$(uname -s)" in
Darwin)
    # hw.optional.arm64 is 1 on Apple silicon even under Rosetta.
    if [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] && [ -d "$here/macos-arm64" ]; then
        platform=macos-arm64
    else
        platform=macos-x64
    fi ;;
Linux)
    case "$(uname -m)" in
    x86_64 | amd64) platform=linux-x64 ;;
    *) echo "battlemap-mcp: no companion for Linux on $(uname -m)" >&2; exit 1 ;;
    esac ;;
*) echo "battlemap-mcp: no companion for $(uname -s)" >&2; exit 1 ;;
esac
companion="$here/$platform/battlemap-mcp"
if [ ! -f "$companion" ]; then
    echo "battlemap-mcp: this bundle has no $platform companion" >&2
    exit 1
fi
# Some extractors drop the execute bit; the file is ours to fix.
[ -x "$companion" ] || chmod u+x "$companion" 2>/dev/null
exec "$companion" "$@"
"""


def mcpb_name(version):
    return f"battlemap-mcp-{version}.mcpb"


def mcpb_url(version):
    """Where a published release keeps its bundle; plugin.json points here."""
    return (
        "https://github.com/thekannen/battlemap-mcp/releases/download/"
        f"v{version}/{mcpb_name(version)}"
    )


def mcpb_manifest(version, platforms):
    os_of = {"windows": "win32", "macos": "darwin", "linux": "linux"}
    oses = sorted({os_of[name.split("-")[0]] for name in platforms})
    config = {
        "command": "/bin/sh",
        "args": ["${__dirname}/server/launch.sh"],
        "env": {},
    }
    if "windows-x64" in platforms:
        config["platform_overrides"] = {
            "win32": {
                "command": "${__dirname}/server/windows-x64/battlemap-mcp.exe",
                "args": [],
            }
        }
    return {
        "manifest_version": "0.3",
        "name": "battlemap",
        "display_name": "battlemap-mcp",
        "version": version,
        "description": (
            "Build battle maps in a running Dungeondraft: walls, floors, terrain, "
            "lighting and objects, with screenshots so the assistant sees its work."
        ),
        "long_description": (
            "Needs Dungeondraft 1.2.0.1 with the bridge mod installed and a map "
            "open. Ask the assistant to install the bridge: the companion carries "
            "it and shows what it will change before it does."
        ),
        "author": {
            "name": "thekannen",
            "url": "https://github.com/thekannen/battlemap-mcp",
        },
        "homepage": "https://github.com/thekannen/battlemap-mcp",
        "documentation": "https://knownframe.com/battlemap-mcp/docs/",
        "support": "https://knownframe.com/battlemap-mcp/docs/troubleshooting/",
        "privacy_policies": ["https://knownframe.com/privacy/battlemap-mcp/"],
        "repository": {
            "type": "git",
            "url": "https://github.com/thekannen/battlemap-mcp",
        },
        "license": "MIT",
        "icon": "icon.png",
        "keywords": ["battlemap", "battle map", "ttrpg", "map"],
        "server": {
            "type": "binary",
            "entry_point": "server/launch.sh",
            "mcp_config": config,
        },
        "tools_generated": True,
        "compatibility": {"platforms": oses},
    }


def _replace_symlinks(tree, drop_frameworks=False):
    """Copy each symlink's target in place of the link, deepest first.

    drop_frameworks (macOS): a framework copied without its symlinks has real
    files at its root and in Versions/, and codesign then refuses it as
    "bundle format is ambiguous" (measured 2026-10-05). PyInstaller's bootloader
    loads _internal/Python, a link INTO Python.framework, so that link gets the
    real library and the framework directory is removed. Verified: all 91
    Mach-O files re-signed, and the companion answered MCP initialize.
    """
    links = sorted(
        (p for p in tree.rglob("*") if p.is_symlink()),
        key=lambda p: len(p.parts),
        reverse=True,
    )
    frameworks = [
        p for p in tree.rglob("*.framework") if p.is_dir() and not p.is_symlink()
    ]
    for link in links:
        inside = any(link.is_relative_to(fw) for fw in frameworks)
        if drop_frameworks and inside:
            continue
        target = link.resolve()
        if not target.is_relative_to(tree.resolve()):
            raise ValueError(f"symlink escapes the companion: {link}")
        link.unlink()
        if target.is_dir():
            shutil.copytree(target, link, symlinks=False)
        else:
            shutil.copy2(target, link)
    if drop_frameworks:
        for framework in frameworks:
            shutil.rmtree(framework)
    leftover = [p for p in tree.rglob("*") if p.is_symlink()]
    if leftover:
        raise ValueError(f"symlinks remain after copying: {leftover[:3]}")


def _extract_companion(archive, destination):
    staging = destination.parent / (destination.name + "-staging")
    staging.mkdir()
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(staging)
    else:
        with tarfile.open(archive) as bundle:
            bundle.extractall(staging, filter="data")
    (root,) = [p for p in staging.iterdir() if p.is_dir()]
    root.rename(destination)
    staging.rmdir()


def build_mcpb(
    companions,
    out,
    version,
    platforms=MCPB_PLATFORMS,
    sign_identity=None,
    notary_profile=None,
    allow_unnotarized=False,
):
    """Assemble one .mcpb from the release's companion archives."""
    macos = [p for p in platforms if p.startswith("macos")]
    if macos:
        if platform.system() != "Darwin":
            raise ValueError("a bundle with macOS companions must be built on a Mac")
        if not sign_identity:
            raise ValueError(
                "the macOS companions must be re-signed once their symlinks are "
                "copied; pass --sign-identity"
            )
        if not notary_profile and not allow_unnotarized:
            raise ValueError(
                "pass --notary-profile, or --allow-unnotarized for a local test "
                "bundle that must never be published"
            )
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    target = out / mcpb_name(version)
    if target.exists():
        raise ValueError(f"{target.name} already exists")
    with tempfile.TemporaryDirectory(prefix="dd-mcp-mcpb-") as temporary:
        work = Path(temporary)
        stage = work / "bundle"
        server_dir = stage / "server"
        server_dir.mkdir(parents=True)
        for name in platforms:
            if name not in MCPB_PLATFORMS:
                raise ValueError(f"unknown platform {name}")
            ext = "zip" if name.startswith("windows") else "tar.gz"
            archive = companions / f"battlemap-mcp-companion-{version}-{name}.{ext}"
            if not archive.is_file():
                raise ValueError(f"companion archive missing: {archive.name}")
            tree = server_dir / name
            _extract_companion(archive, tree)
            _replace_symlinks(tree, drop_frameworks=name.startswith("macos"))
            # The inventory is rewritten either way: copied links are files
            # now, and re-signing changes every Mach-O.
            if name.startswith("macos"):
                seal_bundle(tree, work, sign_identity, notary_profile)
            else:
                seal_bundle(tree, work)
        launcher = server_dir / "launch.sh"
        launcher.write_text(MCPB_LAUNCHER, encoding="utf-8", newline="\n")
        launcher.chmod(0o755)
        shutil.copy2(root_icon(), stage / "icon.png")
        (stage / "manifest.json").write_text(
            json.dumps(mcpb_manifest(version, platforms), indent=2) + "\n",
            encoding="utf-8",
        )
        partial = work / target.name
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as bundle:
            for path in sorted(stage.rglob("*")):
                if path.is_dir():
                    continue
                info = zipfile.ZipInfo.from_file(
                    path, path.relative_to(stage).as_posix()
                )
                # Keep the Unix mode, execute bits included: the extractors
                # that honour it then need no chmod.
                info.external_attr = (path.stat().st_mode & 0xFFFF) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                with path.open("rb") as source, bundle.open(info, "w") as sink:
                    shutil.copyfileobj(source, sink, 1024 * 1024)
        shutil.move(str(partial), target)
    smoke_mcpb(target)
    return target


def root_icon():
    """The bundle's icon: the brand avatar from the icon generator."""
    icon = ROOT / "packaging/icon.png"
    if not icon.is_file():
        raise ValueError(f"bundle icon missing: {icon}")
    return icon


def smoke_mcpb(bundle_path):
    """Unpack a bundle the way a client does and start this computer's companion."""
    with tempfile.TemporaryDirectory(prefix="dd-mcp-mcpb-smoke-") as temporary:
        root = Path(temporary)
        with zipfile.ZipFile(bundle_path) as bundle:
            bundle.extractall(root)
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("version") != check_versions(ROOT):
            raise ValueError(
                f"bundle version {manifest.get('version')} is not this release"
            )
        if any(p.is_symlink() for p in root.rglob("*")):
            raise ValueError("bundle contains symlinks")
        system = platform.system()
        if system == "Windows":
            executable = root / "server/windows-x64/battlemap-mcp.exe"
            if executable.is_file():
                smoke(executable)
                return
        else:
            native = {
                ("Darwin", "arm64"): "macos-arm64",
                ("Darwin", "x86_64"): "macos-x64",
                ("Linux", "x86_64"): "linux-x64",
            }.get((system, platform.machine()))
            executable = root / "server" / str(native) / "battlemap-mcp"
            if native and executable.is_file():
                # zipfile drops the mode bits, as some clients' extractors do:
                # the launcher has to cope, so it is not helped here.
                smoke(executable, via=["/bin/sh", root / "server/launch.sh"])
                return
        print("bundle carries no companion for this computer; not started")


# Signed updates: what the companion and the owner's signing step need.
#
# A tagged build ships the trusted public keys its companions verify every
# later download with, so it must carry two (the signing key and its offline
# backup): with one, losing that key strands every user on this version.
SIGNED_MANIFEST_SOURCE = "server/battlemap_mcp/signed_manifest.py"
MIN_TRUSTED_KEYS = 2
TOOL_SURFACE = "docs/tool-surface.json"
SKILLS_SEQUENCE = "skills-sequence.json"
SIGNED_OUTPUTS = frozenset({"release-manifest.json", "release-manifest.json.sig"})
# The package the companion is, under its exported name too.
ROOT_PACKAGE = "battlemap_mcp"


def trusted_keys(root):
    """`signed_manifest.TRUSTED_KEYS`, read without importing the package."""
    tree = ast.parse((root / SIGNED_MANIFEST_SOURCE).read_text(encoding="utf-8"))
    for node in tree.body:
        target = (
            getattr(node, "target", None)
            or (getattr(node, "targets", None) or [None])[0]
        )
        if getattr(target, "id", None) == "TRUSTED_KEYS" and node.value is not None:
            return tuple(ast.literal_eval(node.value))
    raise ValueError(f"TRUSTED_KEYS not found in {SIGNED_MANIFEST_SOURCE}")


def check_release_keys(root):
    """Refuse a tagged build without two distinct, well-formed ed25519 public keys."""
    keys = trusted_keys(root)
    if len(keys) < MIN_TRUSTED_KEYS:
        raise ValueError(
            f"signed_manifest.TRUSTED_KEYS holds {len(keys)} key(s); a tagged build "
            f"needs at least {MIN_TRUSTED_KEYS} (the signing key and its backup). "
            "See docs/releases.md, 'Signed updates'."
        )
    for key in keys:
        try:
            raw = base64.b64decode(key, validate=True)
        except ValueError:
            raw = b""
        if len(raw) != 32:
            raise ValueError(f"TRUSTED_KEYS entry is not a base64 32-byte key: {key!r}")
        if len(set(raw)) == 1:
            raise ValueError(f"TRUSTED_KEYS entry is a placeholder pattern: {key!r}")
        problem = ed25519_public_key_problem(raw)
        if problem:
            raise ValueError(
                f"TRUSTED_KEYS entry is not a usable ed25519 key ({problem}): {key!r}"
            )
    if len(set(keys)) != len(keys):
        raise ValueError("TRUSTED_KEYS lists the same key twice")
    for path in sorted((root / "server" / "tests").rglob("*")):
        if path.is_file() and path.suffix in {".py", ".json", ".txt", ".pem", ".pub"}:
            text = path.read_text(encoding="utf-8", errors="replace")
            for key in keys:
                if key in text:
                    raise ValueError(
                        f"TRUSTED_KEYS holds a test key, from {path.name}: {key!r}"
                    )
    return keys


# Ed25519 (RFC 8032 section 5.1.3) without a dependency: release.py runs before
# cryptography is installed. Checks a public key decodes to a curve point of
# large order, so a mistyped or placeholder key cannot reach a release.
_P = 2**255 - 19
_D = -121665 * pow(121666, _P - 2, _P) % _P


def _edwards_add(first, second):
    (x1, y1), (x2, y2) = first, second
    t = _D * x1 * x2 * y1 * y2 % _P
    x3 = (x1 * y2 + y1 * x2) * pow(1 + t, _P - 2, _P) % _P
    y3 = (y1 * y2 + x1 * x2) * pow(1 - t, _P - 2, _P) % _P
    return x3, y3


def ed25519_public_key_problem(raw):
    """Why 32 bytes are not a usable ed25519 public key, or None."""
    value = int.from_bytes(raw, "little")
    sign, y = value >> 255, value & ((1 << 255) - 1)
    if y >= _P:
        return "not canonical"
    square = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(square, (_P + 3) // 8, _P)
    if (x * x - square) % _P:
        x = x * pow(2, (_P - 1) // 4, _P) % _P
    if (x * x - square) % _P:
        return "not on the curve"
    if x == 0 and sign:
        return "not canonical"
    if x % 2 != sign:
        x = _P - x
    point = (x, y)
    for _ in range(3):
        point = _edwards_add(point, point)
    if point == (0, 1):
        return "small order"
    return None


def bridge_protocol(root):
    """The bridge protocol this release speaks: its manifests' minimum_protocol."""
    text = (root / "server/battlemap_mcp/bridge_client.py").read_text(encoding="utf-8")
    return int(re.search(r"^PROTOCOL_VERSION = (\d+)$", text, re.MULTILINE)[1])


def packed_skills_sequence(root):
    """The skills sequence a build packs; downloaded sets must be above it."""
    path = root / "skills" / SKILLS_SEQUENCE
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"skills/{SKILLS_SEQUENCE} is unreadable: {error}") from None
    sequence = value.get("sequence") if isinstance(value, dict) else None
    if (
        set(value) != {"sequence"}
        or type(sequence) is not int
        or not 1 <= sequence <= 2**53
    ):
        raise ValueError(f'skills/{SKILLS_SEQUENCE} must be {{"sequence": N}}, N >= 1')
    return sequence


def tool_surface(root):
    """Every tool a released companion registers, with its argument names."""
    value = json.loads((root / TOOL_SURFACE).read_text(encoding="utf-8"))
    return {name: set(arguments) for name, arguments in value["tools"].items()}


# How skills name tools. Every call, `name(...)`, must be a tool (or one of
# NON_TOOL_CALLS), with every top-level `argument=` one of its arguments; the
# scan matches parentheses, so a nested `dict(a=1)` neither hides nor adds an
# argument. A backticked word that looks like a tool (its first word is a
# tool's verb, as in `plac_object`, or it is one or two edits from a tool
# name, as in `pingg`) must be one, unless NON_TOOL_WORDS lists it. Any word
# that names a tool exactly, in backticks or in prose, is recorded as a use.
_SKILL_CALL = re.compile(r"\b([a-z][a-z0-9_]*)\(")
_SKILL_ARGUMENT = re.compile(r"\s*([a-z_][a-z0-9_]*)\s*=(?!=)")
_SKILL_NAME = re.compile(r"`([a-z][a-z0-9_]*)`")
_SKILL_WORD = re.compile(r"(?<![\w.])([a-z][a-z0-9_]*)(?![\w(])")
_SKILL_LINK = re.compile(r"\]\(([^)#\s]+\.md)\)")
_CLOSERS = {"(": ")", "[": "]", "{": "}"}
# Calls skills may write that are not tools: none yet.
NON_TOOL_CALLS: frozenset[str] = frozenset()
# Backticked words that look like tools but are fields of a tool's result.
NON_TOOL_WORDS = frozenset({"checkpoint_warning", "save_warning"})


def _top_level_arguments(text, start):
    """The `name=` arguments of the call whose `(` is at `start`, and its end."""
    depth, quote, segment, segments = 0, None, [], []
    for index in range(start, len(text)):
        char = text[index]
        if quote:
            quote = None if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char in _CLOSERS:
            depth += 1
            if depth == 1:
                continue
        elif char in _CLOSERS.values():
            depth -= 1
            if depth == 0:
                segments.append("".join(segment))
                names = [
                    m[1] for part in segments if (m := _SKILL_ARGUMENT.match(part))
                ]
                return names, index
        elif char == "," and depth == 1:
            segments.append("".join(segment))
            segment = []
            continue
        segment.append(char)
    return [], len(text)  # unbalanced: no arguments can be read


def _edits(first, second):
    previous = list(range(len(second) + 1))
    for i, a in enumerate(first, 1):
        current = [i]
        for j, b in enumerate(second, 1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a != b))
            )
        previous = current
    return previous[-1]


def _looks_like_a_tool(word, surface):
    if "_" in word and word.split("_")[0] in {name.split("_")[0] for name in surface}:
        return True
    limit = 1 if len(word) < 6 else 2
    return len(word) >= 4 and any(
        abs(len(word) - len(name)) <= limit and _edits(word, name) <= limit
        for name in surface
    )


def skill_uses(text, surface):
    """The tools and arguments `text` uses, and every name it uses that does not exist."""
    uses, problems = {}, []
    for match in _SKILL_CALL.finditer(text):
        name = match[1]
        arguments, _ = _top_level_arguments(text, match.end() - 1)
        if name not in surface:
            if name not in NON_TOOL_CALLS:
                problems.append(f"{name}() is not a tool")
            continue
        found = uses.setdefault(name, set())
        for argument in arguments:
            if argument in surface[name]:
                found.add(argument)
            else:
                problems.append(f"{name}({argument}=) is not an argument of {name}")
    for name in _SKILL_NAME.findall(text):
        if name in surface:
            uses.setdefault(name, set())
        elif name not in NON_TOOL_WORDS and _looks_like_a_tool(name, surface):
            problems.append(f"`{name}` looks like a tool but is not one")
    for name in _SKILL_WORD.findall(text):
        if name in surface:
            uses.setdefault(name, set())
    return uses, problems


def skills_index_with_uses(skills_root, surface):
    """The skill index with each entry's `uses` generated from its text.

    A skill's text is its SKILL.md and the shared files it links, so a tool
    named only in a shared reference still counts for every skill reading it.
    Raises when any skill names a tool or argument the surface lacks.
    """
    index = json.loads((skills_root / "skill-index.json").read_text(encoding="utf-8"))
    problems = []
    for entry in index["skills"]:
        key = f"{entry['name']}/SKILL.md"
        text = (skills_root / key).read_text(encoding="utf-8")
        texts = {key: text}
        for target in _SKILL_LINK.findall(text):
            linked = (skills_root / entry["name"] / target).resolve()
            if linked.parent.name == "_shared" and linked.is_file():
                texts[f"_shared/{linked.name}"] = linked.read_text(encoding="utf-8")
        uses = {}
        for path, body in texts.items():
            found, wrong = skill_uses(body, surface)
            problems += [f"{path}: {problem}" for problem in wrong]
            for name, arguments in found.items():
                uses.setdefault(name, set()).update(arguments)
        entry["uses"] = {name: sorted(uses[name]) for name in sorted(uses)}
    if problems:
        raise ValueError(
            "skills name tools or arguments that do not exist:\n  "
            + "\n  ".join(sorted(set(problems)))
        )
    return index


def write_skills_set(root, out):
    """The skill set published to the rolling `skills` release, ready to sign.

    The index carries generated `uses`; the packed sequence file stays out of
    it (a downloaded set holds only the index, SKILL.md files and _shared).
    """
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out} is not empty")
    skills_root = root / "skills"
    index = skills_index_with_uses(skills_root, tool_surface(root))
    names = [
        name
        for name in SKILL_FILES
        if name not in {"skill-index.json", SKILLS_SEQUENCE}
    ]
    for name in names:
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(skills_root / name, target)
    (out / "skill-index.json").write_text(
        json.dumps(index, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return sorted(names + ["skill-index.json"])


def check_release_inputs(root, tagged):
    """What the companion's signed updates need from a build, checked before it.

    The skills sequence and every skill's uses always; the two trusted keys
    only for a tagged build.
    """
    if tagged:
        check_release_keys(root)
    packed_skills_sequence(root)
    skills_index_with_uses(root / "skills", tool_surface(root))


def verify_signed(directory, version):
    """Verify a release's signed manifest and every file beside it, as a companion would.

    Imports the companion's own verifier (it needs cryptography) and the
    trusted public keys built into this checkout; no private key is involved.
    Returns the manifest's SHA-256, for a later step to check it got the
    same manifest.
    """
    sys.path.insert(0, str(ROOT / "server"))
    package = __import__(ROOT_PACKAGE, fromlist=["signed_manifest"])
    signed_manifest = package.signed_manifest
    raw = (directory / "release-manifest.json").read_bytes()
    signature = (directory / "release-manifest.json.sig").read_bytes()
    try:
        manifest = signed_manifest.verify(raw, signature, kind="release")
    except signed_manifest.NotVerified as error:
        raise ValueError(f"release manifest not verified: {error}") from None
    if manifest.version != version:
        raise ValueError(f"the manifest is for {manifest.version}, not {version}")
    for path in sorted(directory.iterdir()):
        if path.name in SIGNED_OUTPUTS:
            continue
        entry = manifest.file(path.name)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if entry is None or entry.size != path.stat().st_size or entry.sha256 != digest:
            raise ValueError(f"{path.name} is not the file the signed manifest lists")
    return hashlib.sha256(raw).hexdigest()


def release_asset_names(version):
    """Every file of a release, as the owner downloads it from the draft to sign."""
    names = {
        f"battlemap-mcp-mod-{version}.zip",
        f"battlemap_mcp-{version}-py3-none-any.whl",
        f"battlemap_mcp-{version}.tar.gz",
        deb_name(version),
        mcpb_name(version),
        "SHA256SUMS",
    }
    for target in MCPB_PLATFORMS:
        extension = "zip" if target.startswith("windows") else "tar.gz"
        names.add(f"battlemap-mcp-companion-{version}-{target}.{extension}")
    return names


def check_manifest_inputs(directory, version):
    """Check a downloaded draft before signing: every asset, nothing else, sums agree.

    Returns (name, size, sha256) for each file the release manifest will list.
    """
    present = {p.name for p in directory.iterdir() if not p.name.startswith(".")}
    expected = release_asset_names(version)
    missing = sorted(expected - present)
    extra = sorted(present - expected - SIGNED_OUTPUTS)
    if missing or extra:
        raise ValueError(f"release files differ: missing {missing}, unexpected {extra}")
    listed = {}
    for line in (directory / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition("  ")
        listed[name] = digest
    if set(listed) != expected - {"SHA256SUMS"}:
        raise ValueError(
            f"SHA256SUMS lists {sorted(listed)}, not every other release file"
        )
    entries = []
    for name in sorted(expected):
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"not a regular file: {name}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if name in listed and listed[name] != digest:
            raise ValueError(f"{name} does not match SHA256SUMS")
        entries.append((name, path.stat().st_size, digest))
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("--tag")
    bump = commands.add_parser("set-version")
    bump.add_argument("version")
    package = commands.add_parser("build")
    package.add_argument("--out", type=Path, required=True)
    package.add_argument("--companion", action="store_true")
    package.add_argument(
        "--sign-identity",
        default=os.environ.get("DD_SIGN_IDENTITY"),
        help=(
            "Developer ID Application identity name or hash, from "
            "`security find-identity -v -p codesigning`. macOS only. "
            "Defaults to $DD_SIGN_IDENTITY."
        ),
    )
    package.add_argument(
        "--notary-profile",
        default=os.environ.get("DD_NOTARY_PROFILE"),
        help=(
            "notarytool keychain profile NAME created by "
            "`xcrun notarytool store-credentials`. No secret is read or "
            "passed here. Defaults to $DD_NOTARY_PROFILE."
        ),
    )
    package.add_argument("--tag")
    package.add_argument(
        "--launcher",
        type=Path,
        help=(
            "Windows: a local copy of the pinned launcher, used instead of "
            "downloading it. Its hash is still checked."
        ),
    )
    package.add_argument(
        "--require-pinned-launcher",
        action="store_true",
        help="Windows: fail unless packaging/windows-launcher.json pins a launcher.",
    )
    package.add_argument(
        "--launcher-candidate",
        type=Path,
        help="Windows: keep the freshly built launcher and its hash here.",
    )
    locked = commands.add_parser(
        "version-constraints", help="write the runtime constraints without hashes"
    )
    locked.add_argument("--out", type=Path, required=True)
    verify = commands.add_parser("smoke")
    verify.add_argument("executable", type=Path)
    bundle = commands.add_parser(
        "mcpb", help="assemble the MCP bundle from the release's companion archives"
    )
    bundle.add_argument("--companions", type=Path, required=True)
    bundle.add_argument("--out", type=Path, required=True)
    bundle.add_argument("--tag")
    bundle.add_argument("--platform", action="append", choices=MCPB_PLATFORMS)
    bundle.add_argument("--sign-identity", default=os.environ.get("DD_SIGN_IDENTITY"))
    bundle.add_argument("--notary-profile", default=os.environ.get("DD_NOTARY_PROFILE"))
    bundle.add_argument(
        "--allow-unnotarized",
        action="store_true",
        help="local test bundle only; never publish one",
    )
    skills = commands.add_parser(
        "skills-set",
        help="write the skill set for the rolling skills release, ready to sign",
    )
    skills.add_argument("--out", type=Path, required=True)
    inputs = commands.add_parser(
        "manifest-inputs", help="check a downloaded release before signing its manifest"
    )
    inputs.add_argument("directory", type=Path)
    inputs.add_argument("--tag", required=True)
    signed = commands.add_parser(
        "verify-signed",
        help="verify a downloaded release's signed manifest and files with the built-in keys",
    )
    signed.add_argument("directory", type=Path)
    signed.add_argument("--tag", required=True)
    args = parser.parse_args()
    if args.command == "verify-signed":
        version = check_versions(ROOT, args.tag)
        print(f"manifest={verify_signed(args.directory, version)}")
    elif args.command == "check":
        print(check_versions(ROOT, args.tag))
        check_release_inputs(ROOT, tagged=args.tag is not None)
    elif args.command == "skills-set":
        for name in write_skills_set(ROOT, args.out):
            print(name)
        index = json.loads((args.out / "skill-index.json").read_text(encoding="utf-8"))
        print(f"sequence (skills/{SKILLS_SEQUENCE}): {packed_skills_sequence(ROOT)}")
        # The set needs no newer bridge than its most demanding skill.
        print(
            f"minimum protocol: {max(e['minimum_protocol'] for e in index['skills'])}"
        )
    elif args.command == "manifest-inputs":
        version = check_versions(ROOT, args.tag)
        for name, size, digest in check_manifest_inputs(args.directory, version):
            print(f"{digest}  {size:>12}  {name}")
        print(f"version {version}, minimum protocol {bridge_protocol(ROOT)}")
    elif args.command == "set-version":
        set_version(ROOT, args.version)
    elif args.command == "version-constraints":
        args.out.write_text(version_constraints(ROOT), encoding="utf-8")
    elif args.command == "smoke":
        if args.executable.suffix == ".deb":
            smoke_deb(args.executable)
        else:
            smoke(args.executable)
    elif args.command == "mcpb":
        if args.tag is not None:
            check_release_keys(ROOT)
        print(
            build_mcpb(
                args.companions,
                args.out,
                check_versions(ROOT, args.tag),
                tuple(args.platform or MCPB_PLATFORMS),
                args.sign_identity,
                args.notary_profile,
                args.allow_unnotarized,
            )
        )
    else:
        for artifact in build(
            ROOT,
            args.out,
            args.companion,
            args.tag,
            args.sign_identity,
            args.notary_profile,
            args.launcher,
            args.require_pinned_launcher,
            args.launcher_candidate,
        ):
            print(artifact)


if __name__ == "__main__":
    main()
