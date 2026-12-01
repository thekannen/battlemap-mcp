"""Tests for the Dungeondraft bridge payload included with the package."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from email import message_from_bytes
from pathlib import Path
from zipfile import ZipFile

import pytest

from battlemap_mcp import updates
from tests.test_release_packages import release_module

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("name", ["LICENSE", "NOTICE.md"])
def test_the_packaged_license_texts_match_the_repository_ones(name):
    """A build may only take license files from inside server/."""
    assert (ROOT / "server" / name).read_bytes() == (ROOT / name).read_bytes()


def test_payload_root_contains_the_bridge_manifest():
    """Installer packaging must expose the canonical bridge mod directory."""
    from battlemap_mcp.installer import payload_root

    manifest = payload_root().joinpath("mcp_bridge.ddmod")

    assert manifest.is_file()
    contents = manifest.read_text()
    assert '"unique_id": "thekannen.MCPBridge"' in contents
    assert '"dd_version": "1.2.0.1"' in contents


def test_bridge_payload_supports_vanilla_only_asset_filtering():
    """The server's vanilla_only option must be understood by the shipped bridge."""
    from battlemap_mcp.installer import payload_root

    bridge = payload_root().joinpath("scripts", "tools", "mcp_bridge.gd").read_text()

    assert 'req.get("vanilla_only", false)' in bridge
    assert 'begins_with("res://textures/")' in bridge


def test_bridge_payload_never_writes_into_its_own_folder():
    """Installing a mod under Program Files must not cause a startup write error."""
    from battlemap_mcp.installer import payload_root

    bridge = payload_root().joinpath("scripts", "tools", "mcp_bridge.gd").read_text()

    assert payload_root().joinpath("icons", "mcp_bridge.png").read_bytes().startswith(b"\x89PNG")
    assert 'var path = "user://mcp_bridge.png"' in bridge
    # The icon function saves only to that user:// path.
    icon = re.search(r"func _panel_icon\(\).*?(?=\nfunc )", bridge, re.S).group(0)
    assert re.findall(r"save_png\((\w+)\)", icon) == ["path"]


def test_bridge_payload_accepts_a_dedicated_listen_port():
    """A dedicated launch must not rely on the user's shared bridge port file."""
    from battlemap_mcp.installer import payload_root

    bridge = payload_root().joinpath("scripts", "tools", "mcp_bridge.gd").read_text()

    assert 'const LISTEN_PORT_ENV := "BATTLEMAP_MCP_LISTEN_PORT"' in bridge
    assert "OS.get_environment(LISTEN_PORT_ENV)" in bridge
    port_publisher = bridge.split("func _write_port_file", 1)[1].split("func update", 1)[0]
    assert 'if OS.get_environment(LISTEN_PORT_ENV) != "":' in port_publisher


def test_skills_payload_contains_discoverable_skills_and_shared_references():
    """The installable package must carry the entire Codex skill bundle."""
    from battlemap_mcp.installer import skills_payload_root

    payload = skills_payload_root()

    assert payload.joinpath("battlemap-art-direction", "SKILL.md").is_file()
    assert payload.joinpath("_shared", "build-loop.md").is_file()


def test_default_build_includes_the_bridge_in_the_wheel(tmp_path):
    """A release build must retain the mod after its sdist-to-wheel step."""
    result = subprocess.run(
        [sys.executable, "-m", "build", "--outdir", str(tmp_path)],
        cwd=ROOT / "server",
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )

    assert result.returncode == 0, result.stderr

    wheel = next(tmp_path.glob("*.whl"))
    with ZipFile(wheel) as archive:
        names = archive.namelist()
        manifest_path = "battlemap_mcp/bridge_payload/battlemap-mcp-bridge/mcp_bridge.ddmod"
        assert manifest_path in names
        assert '"dd_version": "1.2.0.1"' in archive.read(manifest_path).decode()
        assert "battlemap_mcp/skills_payload/battlemap-art-direction/SKILL.md" in names
        assert "battlemap_mcp/skills_payload/_shared/build-loop.md" in names
        # What a package index shows: a description and the license texts
        # (NOTICE.md carries the notice for the ported snapping code).
        (metadata_name,) = [n for n in names if n.endswith(".dist-info/METADATA")]
        metadata = message_from_bytes(archive.read(metadata_name))
        assert metadata["Description-Content-Type"] == "text/markdown"
        assert "battlemap-mcp install" in metadata.get_payload()
        assert metadata.get_all("License-File") == ["LICENSE", "NOTICE.md"]
        licenses = metadata_name.removesuffix("METADATA") + "licenses/"
        for name in ("LICENSE", "NOTICE.md"):
            assert archive.read(licenses + name) == (ROOT / name).read_bytes()

    # The source archive holds nothing beyond what builds the package. A build
    # from a checkout also carries the ignore file hatchling found.
    release = release_module()
    (sdist,) = tmp_path.glob("*.tar.gz")
    assert release.sdist_members(sdist) - {".gitignore"} == release.sdist_files()


def test_protocol_version_matches_the_doc():
    """PROTOCOL.md's stated version tracks the mod's PROTOCOL_VERSION.

    The version is how a client detects that it is talking to an older mod than
    it expects, so a bump that only lands in one of the two places makes the
    check lie.
    """
    root = Path(__file__).resolve().parents[2]
    mod = (root / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd").read_text()
    doc = (root / "docs" / "PROTOCOL.md").read_text()

    in_mod = re.search(r"const PROTOCOL_VERSION := (\d+)", mod)
    assert in_mod, "PROTOCOL_VERSION not found in the mod"
    in_doc = re.search(r"Current protocol version:\*\* (\d+)", doc)
    assert in_doc, "PROTOCOL.md does not state a current protocol version"

    assert in_mod.group(1) == in_doc.group(1), (
        f"mod is protocol v{in_mod.group(1)} but PROTOCOL.md documents v{in_doc.group(1)}"
    )


def test_the_pypi_page_names_the_mcp_registry_server():
    """The registry lists a PyPI package only if that version's description
    holds this exact text, and a published version cannot be replaced."""
    project = tomllib.loads((ROOT / "server/pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["readme"] == "README.md"
    lines = (ROOT / "server/README.md").read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if "mcp-name" in line] == [
        f"<!-- mcp-name: io.github.{updates.REPOSITORY} -->"
    ]


def test_package_metadata_names_the_official_project():
    """pyproject and the mod manifest are data files, so they repeat the URL."""
    root = Path(__file__).resolve().parents[2]
    project = tomllib.loads((root / "server/pyproject.toml").read_text(encoding="utf-8"))
    url = updates.PROJECT_URL
    assert project["project"]["authors"] == [{"name": "thekannen"}]
    # What people search a package index for. The export renames the quoted
    # lower-case word, so this fails there if the capital is ever lost.
    assert "Dungeondraft" in project["project"]["keywords"]
    assert project["project"]["urls"] == {
        "Homepage": url,
        "Documentation": "https://knownframe.com/battlemap-mcp/docs/",
        "Repository": url,
        "Issues": f"{url}/issues",
        "Releases": f"{url}/releases",
    }
    bridge = root / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"
    line = f"Battlemap MCP official releases:\\n{url.removeprefix('https://')}"
    assert f'const PANEL_OFFICIAL := "{line}"' in bridge.read_text(encoding="utf-8")
    manifest = root / "mod/battlemap-mcp-bridge/mcp_bridge.ddmod"
    ddmod = json.loads(manifest.read_text(encoding="utf-8"))
    assert ddmod["unique_id"] == "thekannen.MCPBridge"
    assert ddmod["description"].endswith(f"Official releases: {url}")


def test_bridge_save_filename_validation_matches_windows_safety_rules():
    root = Path(__file__).resolve().parents[2]
    mod = (root / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd").read_text()
    filename_validator = mod.split("func _map_filename", 1)[1].split("func _save_map", 1)[0]

    assert 'var invalid = ["<", ">", ":", "\\"", "/", "\\\\", "|", "?", "*"]' in filename_validator
    assert 'name.ends_with(".") or name.ends_with(" ")' in filename_validator
    assert 'var reserved = ["CON", "PRN", "AUX", "NUL"]' in filename_validator
