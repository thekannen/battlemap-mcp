"""The .deb is the Linux companion, laid out for apt.

Control fields and layout are checked everywhere; the build and the extraction
need dpkg-deb, so those cases run only where it exists.
"""

from __future__ import annotations

import os
import shutil
import sys

import pytest

from battlemap_mcp import updates
from tests.test_release_packages import inventory_matches, release_module

VERSION = "1.5.0"
STAMP = 1790000000
posix = pytest.mark.skipif(sys.platform == "win32", reason="Unix modes and links")
dpkg = pytest.mark.skipif(
    sys.platform != "linux" or not shutil.which("dpkg-deb"), reason="needs dpkg-deb on Linux"
)


def fields(control: str) -> dict[str, str]:
    found = {}
    for line in control.splitlines():
        if not line.startswith(" "):
            name, value = line.split(": ", 1)
            found[name] = value
    return found


def test_the_control_file_names_the_package_and_what_it_needs():
    release = release_module()
    control = release.deb_control(VERSION, 51234, "2.35")
    found = fields(control)
    assert found["Package"] == "battlemap-mcp"
    assert found["Version"] == VERSION
    assert found["Architecture"] == "amd64"
    assert found["Installed-Size"] == "51234"
    # The frozen companion needs at least the C library it was built against.
    assert found["Depends"] == "libc6 (>= 2.35), zlib1g"
    assert found["Homepage"] == updates.PROJECT_URL
    # A public package index must not carry anyone's own address.
    assert found["Maintainer"].endswith("@users.noreply.github.com>")
    assert control.endswith("\n") and "\n\n" not in control


def test_the_description_says_what_each_user_still_has_to_run():
    description = release_module().deb_control(VERSION, 1, "2.35")
    for command in (
        "battlemap-mcp install",
        "battlemap-mcp setup --client claude-code",
        "battlemap-mcp doctor --live --brief",
    ):
        assert command in description
    lines = description.split("\nDescription: ", 1)[1].splitlines()[1:]
    # Debian's format: every continuation line is indented, blank ones are " .".
    assert lines and all(line.startswith(" ") and line.strip() for line in lines)


def test_the_package_is_named_as_the_update_notice_links_it():
    release = release_module()
    assert release.deb_name(VERSION) == "battlemap-mcp_1.5.0_amd64.deb"
    assert updates.deb_url(VERSION).endswith(f"/v{VERSION}/{release.deb_name(VERSION)}")


def fake_bundle(tmp_path):
    """A companion folder as the build leaves it, symlink included."""
    bundle = tmp_path / "build" / "battlemap-mcp"
    for name, mode in (
        ("battlemap-mcp", 0o700),
        ("LICENSE", 0o600),
        ("NOTICE.md", 0o600),
        ("PYTHON-LICENSE.txt", 0o600),
        ("DEPENDENCIES.json", 0o600),
        ("THIRD_PARTY_NOTICES/mcp/licenses/LICENSE", 0o600),
        ("_internal/libpython3.11.so.1.0", 0o600),
    ):
        path = bundle / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
        path.chmod(mode)
    (bundle / "_internal" / "libpython3.11.so").symlink_to("libpython3.11.so.1.0")
    return bundle


def staged(tmp_path, release):
    root = tmp_path / "root"
    previous = os.umask(0o077)  # A private umask must not reach the package.
    try:
        release.stage_deb(fake_bundle(tmp_path), root, VERSION, "2.35", STAMP)
    finally:
        os.umask(previous)
    return root


@posix
def test_the_layout_is_opt_a_link_and_the_notices(tmp_path):
    release = release_module()
    root = staged(tmp_path, release)
    assert sorted(p.name for p in root.iterdir()) == ["DEBIAN", "opt", "usr"]
    # Only the control file: no maintainer script runs on install or removal.
    assert [p.name for p in (root / "DEBIAN").iterdir()] == ["control"]
    companion = root / "opt" / "battlemap-mcp"
    assert (companion / "battlemap-mcp").read_text() == "battlemap-mcp"
    assert os.readlink(companion / "_internal" / "libpython3.11.so") == "libpython3.11.so.1.0"
    link = root / "usr" / "bin" / "battlemap-mcp"
    assert os.readlink(link) == "/opt/battlemap-mcp/battlemap-mcp"
    assert [p.name for p in (root / "usr" / "bin").iterdir()] == ["battlemap-mcp"]
    doc = root / "usr" / "share" / "doc" / "battlemap-mcp"
    assert (doc / "copyright").read_text() == "LICENSE"
    assert sorted(p.relative_to(doc).as_posix() for p in doc.rglob("*") if p.is_file()) == [
        "DEPENDENCIES.json",
        "NOTICE.md",
        "PYTHON-LICENSE.txt",
        "THIRD_PARTY_NOTICES/mcp/licenses/LICENSE",
        "copyright",
    ]
    # How the update notice knows to point at the next .deb.
    assert (companion / updates.DEB_MARKER).is_file()
    assert updates.DEB_MARKER in (companion / "INVENTORY.json").read_text()
    assert inventory_matches(companion)
    size = int(fields((root / "DEBIAN" / "control").read_text())["Installed-Size"])
    assert size >= 1


@posix
def test_modes_and_times_do_not_depend_on_the_build_host(tmp_path):
    root = staged(tmp_path, release_module())
    executable = root / "opt" / "battlemap-mcp" / "battlemap-mcp"
    for path in (root, *root.rglob("*")):
        assert path.lstat().st_mtime == STAMP, path
        if path.is_symlink():
            continue
        expected = 0o755 if path.is_dir() or path == executable else 0o644
        assert path.stat().st_mode & 0o777 == expected, path


@posix
def test_the_extracted_tree_check_accepts_the_layout_and_refuses_extras(tmp_path):
    release = release_module()
    root = staged(tmp_path, release)
    shutil.rmtree(root / "DEBIAN")
    assert release.check_deb_tree(root) == root / "opt/battlemap-mcp/battlemap-mcp"
    doc = root / "usr/share/doc/battlemap-mcp"
    for missing, words in (
        (doc / "NOTICE.md", "NOTICE.md"),
        (doc / "THIRD_PARTY_NOTICES", "third-party notices"),
        (root / "opt/battlemap-mcp/battlemap-mcp", "companion executable"),
    ):
        aside = tmp_path / "aside"
        missing.rename(aside)
        with pytest.raises(ValueError, match=words):
            release.check_deb_tree(root)
        aside.rename(missing)
    stray = root / "usr" / "lib" / "stray"
    stray.parent.mkdir()
    stray.write_text("x")
    with pytest.raises(ValueError, match="usr/lib/stray"):
        release.check_deb_tree(root)
    shutil.rmtree(stray.parent)
    link = root / "usr" / "bin" / "battlemap-mcp"
    link.unlink()
    link.symlink_to("/srv/elsewhere/battlemap-mcp")
    with pytest.raises(ValueError, match="usr/bin"):
        release.check_deb_tree(root)


@pytest.mark.parametrize(
    "system, arch, tool, reason",
    [
        ("Darwin", "x64", "/usr/bin/dpkg-deb", "only on Linux"),
        ("Linux", "arm64", "/usr/bin/dpkg-deb", "64-bit Intel/AMD"),
        ("Linux", "x64", None, "dpkg-deb is not installed"),
    ],
)
def test_the_package_is_skipped_aloud_where_it_cannot_be_built(
    monkeypatch, tmp_path, capsys, system, arch, tool, reason
):
    release = release_module()
    monkeypatch.setattr(release.platform, "system", lambda: system)
    monkeypatch.setattr(release.shutil, "which", lambda name: tool)
    monkeypatch.setattr(release, "run", lambda *a, **k: pytest.fail("ran a build"))
    assert release.build_deb(tmp_path / "bundle", tmp_path, VERSION, arch) is None
    output = capsys.readouterr().out
    assert "Skipping the .deb" in output and reason in output


@posix
def test_the_build_command_pins_owner_compression_and_time(monkeypatch, tmp_path):
    release = release_module()
    calls = []
    monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)
    monkeypatch.setattr(release.platform, "system", lambda: "Linux")
    monkeypatch.setattr(release.platform, "libc_ver", lambda: ("glibc", "2.35"))
    monkeypatch.setattr(release.shutil, "which", lambda name: "/usr/bin/dpkg-deb")
    monkeypatch.setattr(release, "run", lambda *a, **k: calls.append((a, k)))
    target = release.build_deb(fake_bundle(tmp_path), tmp_path / "out", VERSION, "x64")
    assert target == tmp_path / "out" / "battlemap-mcp_1.5.0_amd64.deb"
    ((args, kwargs),) = calls
    assert args[:4] == ("dpkg-deb", "--root-owner-group", "-Zxz", "--build")
    assert args[-1] == target
    assert kwargs["env"]["SOURCE_DATE_EPOCH"] == str(release.DEB_TIMESTAMP)


def test_a_build_host_without_glibc_is_refused(monkeypatch, tmp_path):
    release = release_module()
    monkeypatch.setattr(release.platform, "system", lambda: "Linux")
    monkeypatch.setattr(release.platform, "libc_ver", lambda: ("", ""))
    monkeypatch.setattr(release.shutil, "which", lambda name: "/usr/bin/dpkg-deb")
    with pytest.raises(ValueError, match="glibc"):
        release.build_deb(tmp_path / "bundle", tmp_path, VERSION, "x64")


def test_smoking_a_package_without_dpkg_says_so(monkeypatch, tmp_path):
    release = release_module()
    monkeypatch.setattr(release.shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="dpkg-deb"):
        release.smoke_deb(tmp_path / "x.deb")


@dpkg
def test_a_real_package_builds_the_same_twice_and_extracts_clean(tmp_path):
    release = release_module()
    bundle = fake_bundle(tmp_path)
    first = release.build_deb(bundle, tmp_path / "one", VERSION, "x64")
    second = release.build_deb(bundle, tmp_path / "two", VERSION, "x64")
    assert first.read_bytes() == second.read_bytes()
    release.run("dpkg-deb", "-x", first, tmp_path / "scratch")
    release.check_deb_tree(tmp_path / "scratch")


def test_an_installed_package_is_told_to_install_the_next_one(monkeypatch, tmp_path):
    companion = tmp_path / "opt" / "battlemap-mcp"
    companion.mkdir(parents=True)
    executable = companion / "battlemap-mcp"
    executable.write_text("x")
    monkeypatch.setattr(updates.sys, "frozen", True, raising=False)
    assert updates.install_channel(str(executable)) == "download"
    (companion / updates.DEB_MARKER).write_text("")
    assert updates.install_channel(str(executable)) == "deb"
    notice = updates.notice("1.5.0", "1.6.0", "deb")
    message = notice["message"]
    assert updates.deb_url("1.6.0") in message and "SHA256SUMS" in message
    assert "sudo apt install ./battlemap-mcp_1.6.0_amd64.deb" in message
    assert "install the bridge" in message
    assert ".tar.gz" not in message and "downloads" not in notice


def test_a_package_carrying_a_maintainer_script_is_refused_unopened(monkeypatch, tmp_path):
    """A postinst would run as root on every install."""
    release = release_module()
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(args[1])
        target = args[3]
        target.mkdir(parents=True)
        for name in ("control", "postinst"):
            (target / name).write_text(name)

    monkeypatch.setattr(release.shutil, "which", lambda name: "/usr/bin/dpkg-deb")
    monkeypatch.setattr(release, "run", fake_run)
    with pytest.raises(ValueError, match="postinst"):
        release.smoke_deb(tmp_path / "x.deb")
    assert calls == ["-e"]


@posix
def test_a_package_started_through_its_usr_bin_link_is_still_a_package(monkeypatch, tmp_path):
    companion = tmp_path / "opt" / "battlemap-mcp"
    companion.mkdir(parents=True)
    (companion / "battlemap-mcp").write_text("x")
    (companion / updates.DEB_MARKER).write_text("")
    link = tmp_path / "usr" / "bin" / "battlemap-mcp"
    link.parent.mkdir(parents=True)
    link.symlink_to(companion / "battlemap-mcp")
    monkeypatch.setattr(updates.sys, "frozen", True, raising=False)
    assert updates.install_channel(str(link)) == "deb"
