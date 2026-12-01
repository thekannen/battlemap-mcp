"""The companion's THIRD_PARTY_NOTICES hold legal texts, never code."""

import importlib.util
import json
from pathlib import Path, PurePosixPath

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "packaging" / "collect_notices.py"


def _collector():
    # Loaded by path: the folder is named `packaging`, like the PyPI package.
    spec = importlib.util.spec_from_file_location("collect_notices", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "path",
    [
        "click-8.1.8.dist-info/LICENSE.txt",
        "cryptography-46.0.0.dist-info/licenses/LICENSE.APACHE",
        "attrs-25.3.0.dist-info/licenses/AUTHORS.md",
        "pkg/COPYING",
        "pkg/NOTICE",
    ],
)
def test_legal_texts_are_notices(path):
    assert _collector().is_notice(PurePosixPath(path))


@pytest.mark.parametrize(
    "path",
    [
        # Python packages that happen to be called `licenses` (seen in 1.2.0).
        "hatchling/licenses/__init__.py",
        "hatchling/licenses/supported.py",
        "hatchling/licenses/__pycache__/supported.cpython-312.pyc",
        "packaging/licenses/_spdx.py",
        "pip/_vendor/packaging/licenses/__pycache__/_spdx.cpython-312.pyc",
        "click/core.py",
    ],
)
def test_code_is_never_a_notice(path):
    assert not _collector().is_notice(PurePosixPath(path))


class FakeDist:
    def __init__(self, root, name, files):
        self.root = root
        self.metadata = {"Name": name, "License": "MIT"}
        self.version = "1.0"
        self.files = [PurePosixPath(f) for f in files]

    def locate_file(self, file):
        return self.root / file


def test_notices_with_the_same_tail_path_are_all_kept(tmp_path, monkeypatch):
    """Two vendored a/x/LICENSE and b/x/LICENSE used to land on one file."""
    site = tmp_path / "site"
    files = ["pkg/_vendor/a/x/LICENSE", "pkg/_vendor/b/x/LICENSE", "../../bin/NOTICE"]
    for index, name in enumerate(files):
        path = site / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"notice {index}")
    module = _collector()
    monkeypatch.setattr(
        module.importlib.metadata,
        "distributions",
        lambda: [FakeDist(site, "pkg", files)],
    )
    out = tmp_path / "out"
    out.mkdir()
    module.main(out)
    (record,) = json.loads((out / "DEPENDENCIES.json").read_text())
    texts = {(out / notice).read_text() for notice in record["notices"]}
    assert texts == {"notice 0", "notice 1", "notice 2"}
    for notice in record["notices"]:
        assert (out / notice).resolve().is_relative_to((out / "THIRD_PARTY_NOTICES").resolve())


@pytest.mark.parametrize("name", ["battlemap-mcp", "Battlemap_MCP"])
def test_the_project_is_not_its_own_third_party(tmp_path, monkeypatch, name):
    """Its bundled bridge's LICENSE made a second payload folder in the
    notices, and the build's smoke test refused every companion."""
    payload = "battlemap_mcp/bridge_payload/battlemap-mcp-bridge"
    own = [f"{payload}/LICENSE", f"{payload}/mcp_bridge.ddmod"]
    site = tmp_path / "site"
    out = tmp_path / "bundle"
    for relative in [*(f"site/{f}" for f in own), *(f"bundle/_internal/{f}" for f in own)]:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("MIT")
    (site / "dep").mkdir()
    (site / "dep/LICENSE").write_text("dependency")
    module = _collector()
    monkeypatch.setattr(
        module.importlib.metadata,
        "distributions",
        lambda: [FakeDist(site, name, own), FakeDist(site, "dep", ["dep/LICENSE"])],
    )
    module.main(out)
    # The search smoke() makes.
    found = list(out.rglob("bridge_payload/battlemap-mcp-bridge"))
    assert found == [out / "_internal" / payload]
    assert [r["name"] for r in json.loads((out / "DEPENDENCIES.json").read_text())] == ["dep"]
