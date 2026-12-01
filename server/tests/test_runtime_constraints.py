"""One SDK and one Pillow across pyproject, MCP_SDK_PINS and the constraints.

A release installs packaging/constraints.txt; development and CI resolve the
pyproject ranges. These fail when the three stop describing the same build.
"""

import hashlib
import importlib.util
import shutil
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[2]
FILES = ("tools/release.py", "server/pyproject.toml", "packaging/constraints.txt")
# The marker values of every platform a companion is built for.
PLATFORMS = {
    "windows-x64": ("win32", "AMD64"),
    "macos-x64": ("darwin", "x86_64"),
    "macos-arm64": ("darwin", "arm64"),
    "linux-x64": ("linux", "x86_64"),
}
INTEL_MAC = "macos-x64"


def release_module(root=ROOT):
    spec = importlib.util.spec_from_file_location("release_pins", root / FILES[0])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def environment(platform):
    system, machine = PLATFORMS[platform]
    return {"sys_platform": system, "platform_machine": machine}


def exact_versions(requirements, platform=None):
    """{name: version} from `name==version` requirements, one entry per name.

    With a platform, only the entries whose markers select it count."""
    versions = {}
    for text in requirements:
        requirement = Requirement(text)
        if platform and requirement.marker:
            if not requirement.marker.evaluate(environment(platform)):
                continue
        (specifier,) = requirement.specifier
        assert specifier.operator == "==", f"not an exact pin: {text}"
        name = canonicalize_name(requirement.name)
        assert name not in versions, f"{name} is pinned twice"
        versions[name] = specifier.version
    return versions


def check_pins(root):
    release = release_module(root)
    entries = release.version_constraints(root).splitlines()
    sdk = exact_versions(release.MCP_SDK_PINS)
    assert set(sdk) == {"mcp", "mcp-types"}
    project = tomllib.loads((root / FILES[1]).read_text(encoding="utf-8"))
    for platform in PLATFORMS:
        locked = exact_versions(entries, platform)
        for name, version in sdk.items():
            assert locked.get(name) == version, (
                f"{platform}: MCP_SDK_PINS says {name}=={version}, "
                f"constraints say {locked.get(name)}"
            )
        for text in project["project"]["dependencies"]:
            requirement = Requirement(text)
            if requirement.marker and not requirement.marker.evaluate(environment(platform)):
                continue
            name = canonicalize_name(requirement.name)
            assert name in locked, f"{platform}: {name} is not in the constraints"
            assert requirement.specifier.contains(locked[name]), (
                f"{platform}: constraints {name}=={locked[name]} is outside {text}"
            )
        # No Intel macOS wheels from cryptography 49; everyone else gets the
        # releases that fix 48's advisories, the last of them in 50.
        allowed = "cryptography>=48,<49" if platform == INTEL_MAC else "cryptography>=50"
        assert "cryptography" in locked, f"{platform}: cryptography is not locked"
        assert Requirement(allowed).specifier.contains(locked["cryptography"]), (
            f"{platform}: cryptography=={locked['cryptography']}, wanted {allowed}"
        )


@pytest.fixture
def copy(tmp_path):
    for name in FILES:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    return tmp_path


def test_pins_agree():
    check_pins(ROOT)


@pytest.mark.parametrize(
    "name,old,new",
    [
        (FILES[0], '"mcp==2.2.0"', '"mcp==2.2.1"'),
        (FILES[0], '"mcp-types==2.2.0"', '"mcp-types==2.2.1"'),
        (FILES[2], "\nmcp==2.2.0 ", "\nmcp==2.3.0 "),
        (FILES[2], "\nmcp-types==2.2.0 ", "\nmcp-types==2.3.0 "),
        (FILES[1], "mcp>=2.2,<2.3", "mcp>=2.3,<2.4"),
        (FILES[2], "\npillow==13.0.0 ", "\npillow==14.0.0 "),
        (FILES[2], "\npillow==13.0.0 ", "\npillow==12.3.0 "),
        # Intel macOS moved past its last wheels.
        (FILES[2], "\ncryptography==48.0.1 ", "\ncryptography==49.0.0 "),
        # Everyone else held back to an affected release.
        (FILES[2], "\ncryptography==50.0.2 ", "\ncryptography==49.0.0 "),
        # One platform's marker dropped, or widened over the other's.
        (FILES[2], "sys_platform == 'darwin' \\", "sys_platform == 'linux' \\"),
        (FILES[2], " ; platform_machine != 'x86_64' or sys_platform != 'darwin'", ""),
    ],
)
def test_a_mismatched_copy_fails(copy, name, old, new):
    path = copy / name
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8")
    with pytest.raises(AssertionError):
        check_pins(copy)


@pytest.mark.parametrize("platform", PLATFORMS)
def test_a_plain_install_holds_cryptography_back_only_on_intel_macos(platform):
    """pip and uvx read pyproject, not the lock. Without this an Intel Mac gets
    a cryptography with no wheel for it, and has to compile one to install.
    It is a direct dependency (signed manifests), so every platform names it."""
    project = tomllib.loads((ROOT / FILES[1]).read_text(encoding="utf-8"))
    selected = [
        requirement
        for requirement in map(Requirement, project["project"]["dependencies"])
        if requirement.name == "cryptography" and requirement.marker.evaluate(environment(platform))
    ]
    (requirement,) = selected
    if platform == INTEL_MAC:
        assert requirement.specifier.contains("48.0.1")
        assert not requirement.specifier.contains("49.0.0")
    else:
        assert requirement.specifier.contains("50.0.2")
        assert not requirement.specifier.contains("48.0.1")


def test_every_locked_package_carries_a_hash():
    text = (ROOT / FILES[2]).read_text(encoding="utf-8")
    entries = []
    for line in text.splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            entries.append([line])
        elif entries:
            entries[-1].append(line)
    assert entries
    for entry in entries:
        assert any("--hash=sha256:" in line for line in entry), entry[0]


def test_build_installs_the_wheel_under_hash_checking(tmp_path):
    release = release_module()
    wheel = tmp_path / "with space" / "battlemap_mcp-1.0.0-py3-none-any.whl"
    wheel.parent.mkdir()
    wheel.write_bytes(b"wheel")
    args = release.runtime_install_args(ROOT, wheel, tmp_path)
    assert "--require-hashes" in args
    assert args[args.index("-c") + 1] == ROOT / "packaging/constraints.txt"
    requirement = args[args.index("-r") + 1].read_text(encoding="utf-8")
    digest = hashlib.sha256(b"wheel").hexdigest()
    assert requirement == f"{wheel.as_uri()} --hash=sha256:{digest}\n"
    assert list(release.MCP_SDK_PINS) == args[-len(release.MCP_SDK_PINS) :]
