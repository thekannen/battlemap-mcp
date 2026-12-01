"""Serve the map-making skills to clients that cannot load them as skills.

The Claude desktop extension (.mcpb) carries only this server, so a desktop
session had the tools without the procedures. The skills already ship inside
the package (`skills_payload`), so the server hands them out itself.

Only files named by the skill index, and the shared references, can be read:
a request is matched against that allowlist, never joined onto a path.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

from .errors import ValidationError
from .installer import skills_payload_root

INDEX = "skill-index.json"
SHARED = "_shared"


class Library:
    def __init__(
        self, root: Path | Traversable | None = None, data: Mapping[str, bytes] | None = None
    ) -> None:
        self._root = root if root is not None or data is not None else skills_payload_root()
        self._data = data

    def text(self, key: str) -> str:
        if self._data is not None:
            return self._data[key].decode("utf-8")
        assert self._root is not None
        return self._root.joinpath(*key.split("/")).read_text(encoding="utf-8")

    def index(self) -> list[dict[str, Any]]:
        return json.loads(self.text(INDEX))["skills"]

    def files(self) -> list[str]:
        """Every readable file, keyed by its path relative to the skills folder."""
        found = [f"{entry['name']}/SKILL.md" for entry in self.index()]
        if self._data is not None:
            shared = sorted(k for k in self._data if k.startswith(f"{SHARED}/"))
        else:
            assert self._root is not None
            folder = self._root.joinpath(SHARED)
            shared = (
                [
                    f"{SHARED}/{item.name}"
                    for item in folder.iterdir()
                    if item.name.endswith(".md") and item.is_file()
                ]
                if folder.is_dir()
                else []
            )
        return found + [k for k in shared if k.endswith(".md")]


def _description(text: str) -> str:
    """The `description:` line of a SKILL.md's front matter."""
    match = re.match(r"---\n(.*?)\n---", text.replace("\r\n", "\n"), re.DOTALL)
    if match:
        for line in match.group(1).splitlines():
            if line.startswith("description:"):
                return line[len("description:") :].strip()
    return ""


def files(library: Library | None = None) -> list[str]:
    """Every readable file of `library` (the packed skills by default)."""
    return (library or Library()).files()


def _key(requested: str, base: str = "") -> str:
    """Normalise a link as a skill writes it (`../_shared/x.md`) to a key."""
    path = requested.strip().replace("\\", "/")
    parts: list[str] = [p for p in base.split("/")[:-1] if p] if base else []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/".join(parts)


def _links(key: str, text: str, known: set[str]) -> list[str]:
    """The files this one links to, as keys get_skill(file=...) accepts."""
    out: list[str] = []
    for target in re.findall(r"\]\(([^)#\s]+\.md)\)", text):
        linked = _key(target, key)
        if linked in known and linked != key and linked not in out:
            out.append(linked)
    return out


def listing(library: Library | None = None, served: dict[str, Any] | None = None) -> dict[str, Any]:
    """Every skill with when to use it; `served` says which copy and why."""
    library = library or Library()
    entries = []
    for entry in library.index():
        text = library.text(f"{entry['name']}/SKILL.md")
        entries.append(
            {
                "name": entry["name"],
                "use_when": _description(text),
                "also_read": entry.get("requires", []),
            }
        )
    result: dict[str, Any] = {
        "skills": entries,
        "note": (
            "Read the skill that fits the request with get_skill(name) before "
            "building, then the files it links to with get_skill(file=...)."
        ),
    }
    if served is not None:
        result["served"] = served
    return result


def read(name: str = "", file: str = "", library: Library | None = None) -> str:
    """One skill or shared file as markdown, with what it links to appended."""
    library = library or Library()
    known = set(library.files())
    if file:
        key = _key(file)
    else:
        key = f"{name.strip()}/SKILL.md"
    if key not in known:
        names = ", ".join(entry["name"] for entry in library.index())
        shared = ", ".join(sorted(k for k in known if k.startswith(f"{SHARED}/")))
        raise ValidationError(
            f"no skill file {file or name!r}. Skills: {names}. Shared files: {shared}."
        )
    text = library.text(key).replace("\r\n", "\n")
    links = _links(key, text, known)
    footer = f"\n\n---\n[{key}]"
    if links:
        footer += " Linked files, read with get_skill(file=...): " + ", ".join(links)
    return text.rstrip("\n") + footer + "\n"
