"""The build tools are installed from a hashed lock of their whole closure.

packaging/build-requirements.txt names the tools a build asks for;
packaging/build-constraints.txt is what it installs. These fail when the two
stop naming the same versions, or when a locked package loses its hash.
"""

import importlib.util
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[2]
REQUIREMENTS = "packaging/build-requirements.txt"
LOCK = "packaging/build-constraints.txt"
PLATFORMS = {
    "windows-x64": {"sys_platform": "win32", "platform_machine": "AMD64", "os_name": "nt"},
    "macos-x64": {"sys_platform": "darwin", "platform_machine": "x86_64", "os_name": "posix"},
    "macos-arm64": {"sys_platform": "darwin", "platform_machine": "arm64", "os_name": "posix"},
    "linux-x64": {"sys_platform": "linux", "platform_machine": "x86_64", "os_name": "posix"},
}
# What PyInstaller imports on one platform only. A lock resolved for the
# build host alone would miss the others, and hash checking then stops them.
PLATFORM_ONLY = {
    "windows-x64": {"pefile", "pywin32-ctypes", "colorama"},
    "macos-x64": {"macholib"},
    "macos-arm64": {"macholib"},
    "linux-x64": set(),
}


def release_module():
    spec = importlib.util.spec_from_file_location("release_build", ROOT / "tools/release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entries(text):
    """Each locked requirement as its lines: the pin, then hashes and comments."""
    found = []
    for line in text.splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            found.append([line])
        elif found:
            found[-1].append(line)
    return found


def pins(lines, environment):
    """{name: version} from the `name==version` lines that apply to a platform."""
    versions = {}
    for line in lines:
        requirement = Requirement(line.removesuffix("\\").strip())
        if requirement.marker and not requirement.marker.evaluate(environment):
            continue
        (specifier,) = requirement.specifier
        assert specifier.operator == "==", f"not an exact pin: {line}"
        name = canonicalize_name(requirement.name)
        assert name not in versions, f"{name} is pinned twice"
        versions[name] = specifier.version
    return versions


def check_lock(requirements, lock):
    wanted = [line for line in requirements.splitlines() if line and not line.startswith("#")]
    locked_entries = entries(lock)
    for entry in locked_entries:
        assert any("--hash=sha256:" in line for line in entry), f"no hash: {entry[0]}"
    for platform, environment in PLATFORMS.items():
        asked = pins(wanted, environment)
        locked = pins([entry[0] for entry in locked_entries], environment)
        for name, version in asked.items():
            assert locked.get(name) == version, (
                f"{platform}: {REQUIREMENTS} says {name}=={version}, {LOCK} says {locked.get(name)}"
            )
        missing = (PLATFORM_ONLY[platform] | {"pyinstaller-hooks-contrib"}) - set(locked)
        assert not missing, f"{platform}: not locked: {sorted(missing)}"


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_the_lock_agrees_with_the_build_requirements():
    check_lock(read(REQUIREMENTS), read(LOCK))


@pytest.mark.parametrize(
    "name,old,new",
    [
        # A tool raised in one file and not the other, either way round.
        (REQUIREMENTS, "pyinstaller==6.16.0", "pyinstaller==6.17.0"),
        (LOCK, "\nbuild==1.3.0 ", "\nbuild==1.4.0 "),
        # A tool added without regenerating the lock.
        (REQUIREMENTS, "pip==", "wheel==0.45.1\npip=="),
        # A platform's own dependency gone.
        (LOCK, "\nmacholib==", "\nnot-macholib=="),
    ],
)
def test_a_mismatched_copy_fails(name, old, new):
    texts = {path: read(path) for path in (REQUIREMENTS, LOCK)}
    assert texts[name].count(old) == 1
    texts[name] = texts[name].replace(old, new)
    with pytest.raises(AssertionError):
        check_lock(texts[REQUIREMENTS], texts[LOCK])


def test_a_locked_package_without_a_hash_fails():
    first = entries(read(LOCK))[0]
    bare = read(LOCK).replace("\n".join(first), first[0].removesuffix("\\").strip())
    with pytest.raises(AssertionError, match="no hash"):
        check_lock(read(REQUIREMENTS), bare)


def test_build_tools_install_under_hash_checking():
    args = release_module().build_tool_install_args(ROOT)
    assert args[0] == "install"
    assert "--require-hashes" in args
    assert "--only-binary=:all:" in args
    assert args[args.index("-r") + 1] == ROOT / LOCK


def test_the_source_requirement_is_the_locked_entry(tmp_path):
    """The Windows build compiles PyInstaller from its source archive, whose
    hash is one of the locked ones."""
    release = release_module()
    entry = release.locked_requirement(ROOT, "pyinstaller")
    (locked,) = [e for e in entries(read(LOCK)) if e[0].startswith("pyinstaller==")]
    hashes = [line.split()[0] for line in locked if "--hash=" in line]
    assert entry.startswith("pyinstaller==6.16.0")
    assert entry.endswith("\n")
    assert [line.split()[0] for line in entry.splitlines() if "--hash=" in line] == hashes
    assert "pyinstaller-hooks-contrib" not in entry
    with pytest.raises(ValueError, match="not locked"):
        release.locked_requirement(ROOT, "nothing-here")
