"""Downloads come only from allowed hosts, and archives unpack only inside their folder."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import sys
import tarfile
import threading
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from battlemap_mcp import safe_fetch as sf
from battlemap_mcp import signed_manifest
from tests.fake_release_server import fake_host
from tests.signing_helpers import manifest, new_key, signed

LOCAL = sf.Source(allowed_hosts=frozenset({"127.0.0.1"}), insecure_localhost=True)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def failure(call, *args, **kwargs) -> str:
    with pytest.raises(sf.FetchError) as caught:
        call(*args, **kwargs)
    return caught.value.reason


# URLs


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/x",  # not https
        "https://evil.example/x",  # not an allowed host
        "https://github.com.evil.example/x",
        "https://user@github.com/x",  # credentials in the URL
        "https://github.com:8443/x",  # another port
        "file:///etc/passwd",
        "ftp://github.com/x",
    ],
)
def test_only_https_to_allowed_hosts(url):
    assert failure(sf.check_url, url, sf.DEFAULT_SOURCE) == "url_not_allowed"


def test_the_default_hosts_are_githubs_release_hosts():
    sf.check_url("https://github.com/o/r/releases/download/v1/a.zip", sf.DEFAULT_SOURCE)
    sf.check_url("https://release-assets.githubusercontent.com/x", sf.DEFAULT_SOURCE)
    sf.check_url("https://objects.githubusercontent.com/x", sf.DEFAULT_SOURCE)


@pytest.mark.parametrize(
    "url", ["https://raw.githubusercontent.com/x", "https://gist.github.com/x"]
)
def test_other_github_hosts_are_not_release_hosts(url):
    assert sf.ALLOWED_HOSTS == {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
    assert failure(sf.check_url, url, sf.DEFAULT_SOURCE) == "url_not_allowed"


def test_plain_http_is_only_for_localhost_and_only_when_asked():
    sf.check_url("http://127.0.0.1:8000/x", LOCAL)
    # The host IS allowed here; only the missing opt-in refuses plain http.
    not_opted_in = sf.Source(allowed_hosts=frozenset({"127.0.0.1"}))
    assert not not_opted_in.insecure_localhost
    assert failure(sf.check_url, "http://127.0.0.1:8000/x", not_opted_in) == "url_not_allowed"
    assert failure(sf.check_url, "http://127.0.0.1:8000/x", sf.DEFAULT_SOURCE) == (
        "url_not_allowed"
    )
    insecure_remote = sf.Source(allowed_hosts=frozenset({"github.com"}), insecure_localhost=True)
    assert failure(sf.check_url, "http://github.com/x", insecure_remote) == "url_not_allowed"


# Downloads


def test_a_file_is_written_only_when_size_and_hash_match(tmp_path):
    body = b"x" * 100_000
    with fake_host() as host:
        host.add("/a.zip", body)
        target = tmp_path / "a.zip"
        sf.fetch_file(f"{host.base}/a.zip", target, size=len(body), sha256=sha(body), source=LOCAL)
    assert target.read_bytes() == body
    assert not list(tmp_path.glob("*.part"))


def test_a_tampered_file_is_deleted(tmp_path):
    with fake_host() as host:
        host.add("/a.zip", b"evil")
        target = tmp_path / "a.zip"
        reason = failure(
            sf.fetch_file, f"{host.base}/a.zip", target, size=4, sha256=sha(b"good"), source=LOCAL
        )
    assert reason == "hash_mismatch"
    assert list(tmp_path.iterdir()) == []


def test_an_oversized_file_stops_at_the_expected_size(tmp_path):
    with fake_host() as host:
        host.add("/a.zip", b"x" * 10_000, headers={"Content-Length": "10000"})
        reason = failure(
            sf.fetch_file,
            f"{host.base}/a.zip",
            tmp_path / "a.zip",
            size=10,
            sha256="0" * 64,
            source=LOCAL,
        )
    assert reason == "too_large"
    assert list(tmp_path.iterdir()) == []


def test_a_lying_content_length_is_still_capped(tmp_path):
    with fake_host() as host:
        host.add("/a.zip", b"x" * 10_000, headers={"Content-Length": "5"})
        # http.client then reads only 5 bytes: the size check, not the header, decides.
        reason = failure(
            sf.fetch_file,
            f"{host.base}/a.zip",
            tmp_path / "a.zip",
            size=10,
            sha256="0" * 64,
            source=LOCAL,
        )
    assert reason in {"truncated", "too_large"}
    assert list(tmp_path.iterdir()) == []


def test_a_partial_download_leaves_nothing(tmp_path):
    body = b"y" * 50_000
    with fake_host() as host:
        host.add("/a.zip", body, cut_after=1000)
        reason = failure(
            sf.fetch_file,
            f"{host.base}/a.zip",
            tmp_path / "a.zip",
            size=len(body),
            sha256=sha(body),
            source=LOCAL,
        )
    assert reason in {"truncated", "network_error"}
    assert list(tmp_path.iterdir()) == []


def test_an_existing_target_is_never_overwritten(tmp_path):
    (tmp_path / "a.zip").write_bytes(b"keep")
    with fake_host() as host:
        host.add("/a.zip", b"new!")
        reason = failure(
            sf.fetch_file,
            f"{host.base}/a.zip",
            tmp_path / "a.zip",
            size=4,
            sha256=sha(b"new!"),
            source=LOCAL,
        )
    assert reason == "target_exists"
    assert (tmp_path / "a.zip").read_bytes() == b"keep"


def test_redirects_are_followed_only_to_allowed_hosts():
    with fake_host() as host:
        host.add("/final", b"ok")
        host.add("/hop", status=302, headers={"Location": f"{host.base}/final"})
        host.add("/away", status=302, headers={"Location": "https://evil.example/x"})
        host.add("/insecure", status=302, headers={"Location": "http://localhost.evil/x"})
        assert sf.fetch_bytes(f"{host.base}/hop", limit=10, source=LOCAL) == b"ok"
        assert failure(sf.fetch_bytes, f"{host.base}/away", limit=10, source=LOCAL) == (
            "url_not_allowed"
        )
        assert failure(sf.fetch_bytes, f"{host.base}/insecure", limit=10, source=LOCAL) == (
            "url_not_allowed"
        )
        assert "/final" in host.requests


def test_redirect_loops_stop():
    with fake_host() as host:
        for n in range(10):
            host.add(f"/r{n}", status=302, headers={"Location": f"{host.base}/r{n + 1}"})
        assert failure(sf.fetch_bytes, f"{host.base}/r0", limit=10, source=LOCAL) == (
            "too_many_redirects"
        )
        assert len(host.requests) <= sf.MAX_REDIRECTS + 1


def test_http_errors_and_limits_on_small_fetches():
    with fake_host() as host:
        host.add("/big", b"z" * 100)
        assert failure(sf.fetch_bytes, f"{host.base}/missing", limit=10, source=LOCAL) == (
            "http_error"
        )
        assert failure(sf.fetch_bytes, f"{host.base}/big", limit=10, source=LOCAL) == "too_large"


def test_nothing_listens_means_network_error():
    assert (
        failure(sf.fetch_bytes, "http://127.0.0.1:9/x", limit=10, source=LOCAL, timeout=1)
        == "network_error"
    )


@contextmanager
def close_delimited_host(body: bytes) -> Iterator[str]:
    """A host whose replies carry no Content-Length: the body ends when the socket closes."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - the http.server API
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def log_message(self, *_args) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_a_body_without_content_length_is_capped_by_the_stream(tmp_path):
    with close_delimited_host(b"x" * 11) as base:
        assert failure(sf.fetch_bytes, f"{base}/a", limit=10, source=LOCAL) == "too_large"
        reason = failure(
            sf.fetch_file,
            f"{base}/a",
            tmp_path / "a.zip",
            size=10,
            sha256=sha(b"x" * 10),
            source=LOCAL,
        )
    assert reason == "too_large"
    assert list(tmp_path.iterdir()) == []


def test_a_body_of_exactly_the_limit_is_accepted(tmp_path):
    with close_delimited_host(b"x" * 10) as base:
        assert sf.fetch_bytes(f"{base}/a", limit=10, source=LOCAL) == b"x" * 10
        sf.fetch_file(f"{base}/a", tmp_path / "a.zip", size=10, sha256=sha(b"x" * 10), source=LOCAL)
    assert (tmp_path / "a.zip").read_bytes() == b"x" * 10
    assert list(tmp_path.glob("*.part")) == []


def test_downloads_from_a_disallowed_host_send_no_request(tmp_path):
    elsewhere = sf.Source(allowed_hosts=frozenset({"github.com"}), insecure_localhost=True)
    with fake_host() as host:
        host.add("/a", b"data")
        assert failure(sf.fetch_bytes, f"{host.base}/a", limit=10, source=elsewhere) == (
            "url_not_allowed"
        )
        reason = failure(
            sf.fetch_file,
            f"{host.base}/a",
            tmp_path / "a.zip",
            size=4,
            sha256=sha(b"data"),
            source=elsewhere,
        )
        assert reason == "url_not_allowed"
        assert host.requests == []
    assert list(tmp_path.iterdir()) == []


def test_an_existing_partial_file_is_refused_and_left_alone(tmp_path):
    (tmp_path / "a.zip.part").write_bytes(b"someone else's")
    with fake_host() as host:
        host.add("/a.zip", b"new!")
        reason = failure(
            sf.fetch_file,
            f"{host.base}/a.zip",
            tmp_path / "a.zip",
            size=4,
            sha256=sha(b"new!"),
            source=LOCAL,
        )
        assert host.requests == []
    assert reason == "target_exists"
    assert (tmp_path / "a.zip.part").read_bytes() == b"someone else's"
    assert not (tmp_path / "a.zip").exists()


# Signed manifests through the network


def _fetch_manifest(host, **kwargs):
    private, public = kwargs.pop("keys")
    return sf.fetch_signed_manifest(
        host.base,
        "m.json",
        kind="release",
        source=LOCAL,
        trusted_keys=(public,),
        now=datetime(2026, 11, 30, tzinfo=UTC),
    )


def _publish(host, private, **fields):
    raw, signature = signed(manifest(**fields), private)
    host.add("/m.json", raw)
    host.add("/m.json.sig", signature)
    return raw, signature


def test_a_signed_manifest_is_fetched_and_verified():
    private, public = new_key()
    with fake_host() as host:
        raw, signature = _publish(host, private)
        result, got_raw, got_signature = _fetch_manifest(host, keys=(private, public))
    assert (got_raw, got_signature) == (raw, signature)
    assert result.sequence == 7


def test_an_oversized_manifest_or_signature_is_refused_while_downloading():
    private, public = new_key()
    with fake_host() as host:
        _publish(host, private)
        host.add("/m.json", b"x" * (signed_manifest.MAX_MANIFEST_BYTES + 1))
        assert failure(_fetch_manifest, host, keys=(private, public)) == "too_large"
    with fake_host() as host:
        _publish(host, private)
        host.add("/m.json.sig", b"x" * (signed_manifest.MAX_SIGNATURE_BYTES + 1))
        assert failure(_fetch_manifest, host, keys=(private, public)) == "too_large"


def test_a_manifest_older_than_the_floor_is_refused(tmp_path, monkeypatch):
    private, public = new_key()
    floor = tmp_path / "floor.json"
    monkeypatch.setattr(signed_manifest, "floor_path", lambda: floor)
    floor.write_bytes(signed_manifest.canonical_bytes({"release": 8}))
    with fake_host() as host:
        _publish(host, private, sequence=7)
        with pytest.raises(signed_manifest.NotVerified) as caught:
            _fetch_manifest(host, keys=(private, public))
    assert caught.value.reason == "rollback"


def test_a_floor_that_cannot_be_read_refuses_the_fetch(tmp_path, monkeypatch):
    private, public = new_key()
    floor = tmp_path / "floor.json"
    floor.mkdir()  # reading a folder raises an OSError that is not "not found"
    monkeypatch.setattr(signed_manifest, "floor_path", lambda: floor)
    with fake_host() as host:
        _publish(host, private)
        with pytest.raises(signed_manifest.NotVerified) as caught:
            _fetch_manifest(host, keys=(private, public))
    assert caught.value.reason == "floor_unreadable"


# Archives


def make_tar(path: Path, members: list[tuple[str, str, bytes | str]]) -> Path:
    """members: (name, type, data-or-link-target); type is file, dir, sym, hard, fifo."""
    with tarfile.open(path, "w:gz") as tar:
        for name, kind, data in members:
            info = tarfile.TarInfo(name)
            if kind == "file":
                assert isinstance(data, bytes)
                info.size = len(data)
                info.mode = 0o755 if name.endswith(".sh") else 0o644
                tar.addfile(info, io.BytesIO(data))
                continue
            info.type = {
                "dir": tarfile.DIRTYPE,
                "sym": tarfile.SYMTYPE,
                "hard": tarfile.LNKTYPE,
                "fifo": tarfile.FIFOTYPE,
            }[kind]
            if kind in {"sym", "hard"}:
                info.linkname = str(data)
            tar.addfile(info)
    return path


def make_zip(path: Path, members: list[tuple[str, bytes]], symlink: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members:
            archive.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "../../outside")
    return path


def unpack(archive: Path, destination: Path, **kwargs):
    kwargs.setdefault("max_entries", 100)
    kwargs.setdefault("max_bytes", 1_000_000)
    return sf.extract_archive(archive, destination, **kwargs)


def test_a_tar_unpacks_files_and_dirs(tmp_path):
    archive = make_tar(
        tmp_path / "a.tar.gz",
        [("app/", "dir", b""), ("app/run.sh", "file", b"#!/bin/sh\n"), ("app/x.txt", "file", b"x")],
    )
    out = tmp_path / "out"
    written = unpack(archive, out)
    assert sorted(written) == ["app/run.sh", "app/x.txt"]
    assert (out / "app/x.txt").read_bytes() == b"x"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no executable permission bits")
def test_a_tar_keeps_the_executable_bit_only_where_it_was_set(tmp_path):
    archive = make_tar(
        tmp_path / "a.tar.gz", [("app/run.sh", "file", b"#!/bin/sh\n"), ("app/x.txt", "file", b"x")]
    )
    out = tmp_path / "out"
    unpack(archive, out)
    assert os.stat(out / "app/run.sh").st_mode & 0o111
    assert not os.stat(out / "app/x.txt").st_mode & 0o111


def test_a_zip_unpacks(tmp_path):
    archive = make_zip(tmp_path / "a.zip", [("app/a.txt", b"a"), ("app/sub/b.txt", b"b")])
    out = tmp_path / "out"
    assert sorted(unpack(archive, out)) == ["app/a.txt", "app/sub/b.txt"]


@pytest.mark.parametrize(
    "name",
    [
        "../evil",
        "app/../../evil",
        "/abs/evil",
        "C:/evil",
        "app\\..\\evil",
        "app/./x",
        "app//x",
        "app/x\x00y",
        "app/con:stream",
        "app/trailing.",
        "app/trailing ",
        "app/a\x1bb",
        "",
    ],
)
def test_unsafe_member_names_are_refused(name):
    assert not sf.safe_member_name(name)


@pytest.mark.parametrize("name", ["../evil", "app/../../evil", "/abs/evil", "C:/evil"])
def test_an_archive_with_an_unsafe_name_writes_nothing(tmp_path, name):
    for archive in (
        make_zip(tmp_path / "a.zip", [("app/ok", b"ok"), (name, b"x")]),
        make_tar(tmp_path / "a.tar.gz", [("app/ok", "file", b"ok"), (name, "file", b"x")]),
    ):
        out = tmp_path / "out"
        assert failure(unpack, archive, out) == "unsafe_member"
        assert not out.exists()
        assert not (tmp_path / "evil").exists()


def test_member_names_are_bounded_at_1024_characters():
    assert sf.safe_member_name("a" * 1024)
    assert not sf.safe_member_name("a" * 1025)


def test_ordinary_bundle_names_are_safe():
    for name in ("battlemap-mcp/_internal/certifi/cacert.pem", "a/b c+d@e~f.txt", "app/"):
        assert sf.safe_member_name(name.rstrip("/"))


def test_names_that_differ_only_in_case_are_refused(tmp_path):
    archive = make_zip(tmp_path / "a.zip", [("app/A.txt", b"1"), ("app/a.txt", b"2")])
    assert failure(unpack, archive, tmp_path / "out") == "duplicate_member"


def test_zip_symlinks_are_refused(tmp_path):
    archive = make_zip(tmp_path / "a.zip", [("app/a.txt", b"a")], symlink="app/link")
    assert failure(unpack, archive, tmp_path / "out", allow_symlinks=True) == "unsafe_member"


@pytest.mark.parametrize("kind", ["hard", "fifo"])
def test_tar_hard_links_and_special_files_are_refused(tmp_path, kind):
    archive = make_tar(tmp_path / "a.tar.gz", [("app/a", "file", b"a"), ("app/b", kind, "app/a")])
    assert failure(unpack, archive, tmp_path / "out", allow_symlinks=True) == "unsafe_member"


def test_tar_symlinks_are_refused_unless_allowed(tmp_path):
    archive = make_tar(
        tmp_path / "a.tar.gz", [("app/lib.so", "file", b"lib"), ("app/link.so", "sym", "lib.so")]
    )
    assert failure(unpack, archive, tmp_path / "out") == "unsafe_member"


@pytest.mark.skipif(sys.platform.startswith("win"), reason="symlinks need privileges on Windows")
def test_an_inside_symlink_chain_is_kept_when_allowed(tmp_path):
    # The macOS companion's layout: _internal/Python -> framework -> Versions/Current.
    archive = make_tar(
        tmp_path / "a.tar.gz",
        [
            ("app/F.framework/Versions/3.11/Python", "file", b"py"),
            ("app/F.framework/Versions/Current", "sym", "3.11"),
            ("app/Python", "sym", "F.framework/Versions/Current/Python"),
        ],
    )
    out = tmp_path / "out"
    written = unpack(archive, out, allow_symlinks=True)
    assert written == ["app/F.framework/Versions/3.11/Python"]
    assert (out / "app/Python").read_bytes() == b"py"
    assert (out / "app/Python").is_symlink()


@pytest.mark.skipif(sys.platform.startswith("win"), reason="symlinks need privileges on Windows")
@pytest.mark.parametrize(
    "members",
    [
        [("app/out", "sym", "../../outside")],
        [("app/out", "sym", "/etc/passwd")],
        # ".." after a name: refused by the lexical rule before anything is written.
        [("app/x/", "dir", b""), ("app/x/up", "sym", ".."), ("app/esc", "sym", "x/up/../..")],
        [("app/up", "sym", ".."), ("app/esc", "sym", "up/up/../outside")],
    ],
)
def test_symlinks_lexically_outside_are_refused(tmp_path, members):
    archive = make_tar(tmp_path / "a.tar.gz", [("app/a", "file", b"a"), *members])
    out = tmp_path / "out"
    assert failure(unpack, archive, out, allow_symlinks=True) == "unsafe_member"
    assert not out.exists()


@pytest.mark.skipif(sys.platform.startswith("win"), reason="symlinks need privileges on Windows")
def test_a_file_cannot_be_written_through_a_symlink(tmp_path):
    """Each target is lexically inside; only the link-prefix check stops this."""
    archive = make_tar(
        tmp_path / "a.tar.gz",
        [("app/sub/", "dir", b""), ("app/dir", "sym", "sub"), ("app/dir/file", "file", b"x")],
    )
    out = tmp_path / "out"
    assert failure(unpack, archive, out, allow_symlinks=True) == "unsafe_member"
    assert not out.exists()


@pytest.mark.skipif(sys.platform.startswith("win"), reason="symlinks need privileges on Windows")
def test_a_link_nested_under_a_link_is_refused(tmp_path):
    """x/b points at y; x/b/L is lexically dest/elsewhere, but created through x/b it
    lands in y and its target climbs out of the folder. Every target names
    something, so the lexical rule passes; the link-prefix check refuses first,
    and the resolve check would refuse after creation."""
    archive = make_tar(
        tmp_path / "a.tar.gz",
        [
            ("app/x/", "dir", b""),
            ("app/y/", "dir", b""),
            ("app/x/b", "sym", "../y"),
            ("app/x/b/L", "sym", "../../../elsewhere"),
        ],
    )
    out = tmp_path / "out"
    assert failure(unpack, archive, out, allow_symlinks=True) == "unsafe_member"
    assert not out.exists()


@pytest.mark.skipif(sys.platform.startswith("win"), reason="symlinks need privileges on Windows")
def test_the_final_resolve_check_confines_links(tmp_path, monkeypatch):
    """With the lexical rule switched off, the check after creation still refuses."""
    monkeypatch.setattr(sf, "_symlink_target_ok", lambda name, target: True)
    archive = make_tar(
        tmp_path / "a.tar.gz", [("app/a", "file", b"a"), ("app/out", "sym", "../../outside")]
    )
    out = tmp_path / "out"
    assert failure(unpack, archive, out, allow_symlinks=True) == "unsafe_member"
    assert not out.exists()


@pytest.mark.skipif(sys.platform.startswith("win"), reason="symlinks need privileges on Windows")
def test_a_dangling_link_is_refused(tmp_path):
    archive = make_tar(
        tmp_path / "a.tar.gz", [("app/a", "file", b"a"), ("app/dangle", "sym", "missing")]
    )
    assert failure(unpack, archive, tmp_path / "out", allow_symlinks=True) == "unsafe_member"


def test_archive_bombs_stop_at_the_byte_cap(tmp_path):
    archive = make_zip(tmp_path / "a.zip", [("app/zeros", b"\0" * 2_000_000)])
    assert archive.stat().st_size < 50_000
    out = tmp_path / "out"
    assert failure(unpack, archive, out, max_bytes=1_000_000) == "too_large"
    assert not out.exists()


def test_too_many_entries_are_refused(tmp_path):
    archive = make_zip(tmp_path / "a.zip", [(f"app/{n}", b"") for n in range(20)])
    assert failure(unpack, archive, tmp_path / "out", max_entries=10) == "too_many_entries"


def test_an_unknown_format_is_refused(tmp_path):
    archive = tmp_path / "a.bin"
    archive.write_bytes(b"not an archive at all")
    assert failure(unpack, archive, tmp_path / "out") == "unknown_format"


def test_the_destination_must_be_new(tmp_path):
    archive = make_zip(tmp_path / "a.zip", [("app/a", b"a")])
    (tmp_path / "out").mkdir()
    assert failure(unpack, archive, tmp_path / "out") == "target_exists"


def test_a_corrupt_archive_is_refused(tmp_path):
    good = make_zip(tmp_path / "a.zip", [("app/a", b"a" * 1000)]).read_bytes()
    broken = tmp_path / "b.zip"
    broken.write_bytes(good[:-40])
    out = tmp_path / "out"
    assert failure(unpack, broken, out) in {"corrupt_archive", "unknown_format"}
    assert not out.exists()


def test_a_tar_cut_inside_a_later_member_leaves_no_folder(tmp_path):
    noise = os.urandom(200_000)  # does not compress, so a cut lands inside the second member
    full = make_tar(tmp_path / "full.tar.gz", [("app/a", "file", b"a"), ("app/b", "file", noise)])
    cut = tmp_path / "cut.tar.gz"
    cut.write_bytes(full.read_bytes()[:120_000])
    out = tmp_path / "out"
    assert failure(unpack, cut, out) == "corrupt_archive"
    assert not out.exists()


def test_a_zip_member_with_a_flipped_byte_leaves_no_folder(tmp_path):
    noise = b"0123456789abcdef" * 64
    path = tmp_path / "a.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("app/a", b"first member")
        archive.writestr("app/b", noise)
    data = bytearray(path.read_bytes())
    data[data.index(noise) + 100] ^= 0xFF  # stored bytes: only the CRC notices
    path.write_bytes(bytes(data))
    out = tmp_path / "out"
    assert failure(unpack, path, out) == "corrupt_archive"
    assert not out.exists()


def test_an_encrypted_zip_member_is_refused(tmp_path):
    path = make_zip(tmp_path / "a.zip", [("app/a", b"secret")])
    data = bytearray(path.read_bytes())
    # The "encrypted" bit of the general-purpose flags, in the local and central headers.
    data[data.index(b"PK\x03\x04") + 6] |= 0x1
    data[data.index(b"PK\x01\x02") + 8] |= 0x1
    path.write_bytes(bytes(data))
    out = tmp_path / "out"
    assert failure(unpack, path, out) == "unsafe_member"
    assert not out.exists()


@pytest.mark.parametrize("kind", [stat.S_IFIFO, stat.S_IFCHR, stat.S_IFBLK, stat.S_IFSOCK])
def test_zip_special_files_are_refused(tmp_path, kind):
    path = tmp_path / "a.zip"
    with zipfile.ZipFile(path, "w") as archive:
        info = zipfile.ZipInfo("app/special")
        info.external_attr = (kind | 0o644) << 16
        archive.writestr(info, b"")
    out = tmp_path / "out"
    assert failure(unpack, path, out) == "unsafe_member"
    assert not out.exists()


# Checking an unpacked tree


def test_verify_tree_requires_exactly_the_listed_files(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a/x").write_bytes(b"x")
    expected = {"a/x": (1, sha(b"x"))}
    sf.verify_tree(tmp_path, expected)
    (tmp_path / "a/extra").write_bytes(b"")
    assert failure(sf.verify_tree, tmp_path, expected) == "unexpected_file"
    (tmp_path / "a/extra").unlink()
    (tmp_path / "a/x").write_bytes(b"y")
    assert failure(sf.verify_tree, tmp_path, expected) == "hash_mismatch"
    (tmp_path / "a/x").unlink()
    assert failure(sf.verify_tree, tmp_path, expected) == "missing_file"


@pytest.mark.parametrize(
    "name",
    [
        "app/CON",
        "app/con.txt",
        "app/Nul.tar.gz",
        "app/COM1",
        "app/lpt9.log",
        "app/AUX ",
        "app/prn.",
        "app/com\u00b9",
        "app/CONIN$",
        "app/aux .txt",
    ],
)
def test_windows_reserved_names_are_refused(name):
    assert not sf.safe_member_name(name)


def test_names_that_only_start_like_reserved_ones_are_fine():
    for name in ("app/console.py", "app/nullable.txt", "app/com10", "app/auxiliary"):
        assert sf.safe_member_name(name)


def test_reserved_names_can_be_allowed_for_bundles_never_unpacked_on_windows(tmp_path):
    archive = make_tar(tmp_path / "a.tar.gz", [("app/aux.py", "file", b"x")])
    assert failure(unpack, archive, tmp_path / "out") == "unsafe_member"
    assert unpack(archive, tmp_path / "out2", windows_names=False) == ["app/aux.py"]


def test_a_malformed_http_reply_is_a_network_error_not_a_traceback():
    import socket
    import threading

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def answer():
        connection, _ = server.accept()
        connection.recv(65536)
        connection.sendall(b"NOT-HTTP garbage\r\n\r\n")
        connection.close()

    threading.Thread(target=answer, daemon=True).start()
    source = sf.Source(allowed_hosts=frozenset({"127.0.0.1"}), insecure_localhost=True)
    with pytest.raises(sf.FetchError) as caught:
        sf.fetch_bytes(f"http://127.0.0.1:{port}/x", limit=100, source=source)
    server.close()
    assert caught.value.reason == "network_error"


def _trickle(head: bytes, body: bytes, gap: float = 0.1, stop_after: float = 6.0):
    """A local server that sends `head` at once, then `body` one byte per `gap`."""
    import socket
    import threading
    import time

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def answer():
        connection, _ = server.accept()
        connection.recv(65536)
        started = time.monotonic()
        try:
            connection.sendall(head)
            for byte in body:
                if time.monotonic() - started > stop_after:
                    break
                connection.sendall(bytes([byte]))
                time.sleep(gap)
        except OSError:
            pass
        connection.close()
        server.close()

    threading.Thread(target=answer, daemon=True).start()
    return server.getsockname()[1]


LOCAL_ONLY = sf.Source(allowed_hosts=frozenset({"127.0.0.1"}), insecure_localhost=True)


@pytest.mark.parametrize(
    ("head", "body"),
    [
        (b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n", b"x" * 1000),
        (b"", b"HTTP/1.1 200 OK\r\nX-Slow: " + b"y" * 1000),
    ],
    ids=["slow body", "slow headers"],
)
def test_a_download_that_trickles_stops_at_its_overall_deadline(head, body, tmp_path):
    import time

    port = _trickle(head, body)
    started = time.monotonic()
    with pytest.raises(sf.FetchError) as caught:
        sf.fetch_file(
            f"http://127.0.0.1:{port}/x",
            tmp_path / "x",
            size=1000,
            sha256="0" * 64,
            source=LOCAL_ONLY,
            timeout=5.0,
            deadline=1.0,
        )
    assert (caught.value.reason, caught.value.detail) == ("network_error", "deadline")
    assert time.monotonic() - started < 4.0
    assert list(tmp_path.iterdir()) == []


def test_a_slow_manifest_stops_at_its_deadline():
    port = _trickle(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n", b"x" * 1000)
    with pytest.raises(sf.FetchError) as caught:
        sf.fetch_bytes(
            f"http://127.0.0.1:{port}/x", limit=2000, source=LOCAL_ONLY, timeout=5.0, deadline=1.0
        )
    assert caught.value.detail == "deadline"


def test_the_overall_deadlines_bound_every_download():
    assert sf.MANIFEST_DEADLINE <= 60
    assert sf.ARCHIVE_DEADLINE <= 15 * 60
