from __future__ import annotations

import pytest

from battlemap_mcp import cropping, server
from battlemap_mcp.errors import ValidationError

T = 256
WINDOW = cropping.window_woxels((4, 3, 24, 14))  # woxels 1024..7168 x 768..4352


def test_the_window_is_in_woxels():
    assert WINDOW == (1024, 768, 7168, 4352)


@pytest.mark.parametrize(
    ("kind", "element", "where"),
    [
        ("objects", {"bounds": [2000, 2000, 2100, 2100]}, "inside"),
        ("objects", {"bounds": [100, 100, 300, 300]}, "outside"),
        ("objects", {"bounds": [900, 2000, 1100, 2100]}, "crossing"),
        ("lights", {"position": [2000, 2000]}, "inside"),
        ("lights", {"position": [7200, 2000]}, "outside"),
        ("texts", {"position": [500, 500]}, "outside"),
        ("walls", {"points": [[2000, 2000], [3000, 2000]]}, "inside"),
        ("walls", {"points": [[100, 100], [500, 100]]}, "outside"),
        ("walls", {"points": [[500, 2000], [2000, 2000]]}, "crossing"),
        # Both ends outside, but the wall runs straight through the window.
        ("walls", {"points": [[500, 2000], [8000, 2000]]}, "crossing"),
        ("paths", {"points": [[100, 4500], [8000, 4500]]}, "outside"),
        # A closed roof around the whole window touches none of it, and still crosses.
        (
            "roofs",
            {"points": [[0, 0], [9000, 0], [9000, 5000], [0, 5000]], "loop": True},
            "crossing",
        ),
    ],
)
def test_each_kind_is_placed_by_its_own_extent(kind, element, where):
    assert cropping.place(kind, element, WINDOW) == where


def test_a_portal_goes_with_its_wall_and_cave_borders_are_left_alone():
    found = cropping.classify(
        {
            "walls": [
                {"id": 1, "points": [[100, 100], [500, 100]]},
                {"id": 2, "points": [[500, 2000], [2000, 2000]]},
                {
                    "id": 3,
                    "asset": "res://textures/caves/colorable/wall.png",
                    "points": [[0, 0], [10, 10]],
                },
            ],
            "portals": [
                {"id": 10, "wall_id": 1, "position": [300, 100]},
                {"id": 11, "wall_id": 2, "position": [700, 2000]},
                {"id": 12, "wall_id": 2, "position": [1500, 2000]},
            ],
        },
        WINDOW,
    )
    assert found["outside"] == {"walls": [1], "portals": [11]}
    assert found["crossing"] == {"walls": [2]}


class FakeMap:
    """Enough of the bridge for crop_map's preview and confirm."""

    def __init__(self, tmp_path):
        self.file = tmp_path / "keep.dungeondraft_map"
        self.file.write_text("{}")
        self.sent: list[tuple[str, dict]] = []
        self.deleted: list[list[int]] = []
        self.elements = {
            "objects": [
                {"id": 1, "bounds": [2000, 2000, 2100, 2100]},
                {"id": 2, "bounds": [100, 100, 300, 300]},
            ],
            "walls": [{"id": 5, "points": [[500, 2000], [2000, 2000]]}],
        }

    def install(self, monkeypatch):
        monkeypatch.setattr(
            server,
            "get_status",
            lambda: {
                "map_size_woxels": [35 * T, 20 * T],
                "map_file": str(self.file),
                "unofficial_patch": {"loaded": False},
            },
        )
        monkeypatch.setattr(
            server,
            "list_elements",
            lambda kind, **_: {"elements": self.elements.get(kind, []), "truncated": False},
        )
        monkeypatch.setattr(server, "list_levels", lambda: {"levels": [{"id": 0}]})
        monkeypatch.setattr(server, "save_map", lambda: {"completed": True})
        monkeypatch.setattr(server, "delete_elements", lambda ids: self.deleted.append(ids))
        monkeypatch.setattr(
            server.bridge,
            "request",
            lambda cmd, **p: self.sent.append((cmd, p)) or {"content_shift_woxels": [-1024, -768]},
        )


def test_crop_previews_by_default(monkeypatch, tmp_path):
    fake = FakeMap(tmp_path)
    fake.install(monkeypatch)
    preview = server.crop_map([4, 3, 24, 14])
    assert preview["changed"] is False
    assert preview["outside"] == {"objects": [2]}
    assert preview["crossing"] == {"walls": [5]}
    assert preview["content_shift_woxels"] == [-1024, -768]
    assert fake.sent == [] and fake.deleted == []
    assert list(tmp_path.iterdir()) == [fake.file]


def test_confirm_backs_up_crops_then_deletes_what_was_outside(monkeypatch, tmp_path):
    fake = FakeMap(tmp_path)
    fake.install(monkeypatch)
    done = server.crop_map([4, 3, 24, 14], confirm=True)
    assert done["changed"] is True
    assert fake.sent == [("set_map_size", {"width": 24, "height": 14, "left": -4, "top": -3})]
    assert fake.deleted == [[2]]
    assert done["deleted_ids"] == {"objects": [2]} and done["undo_steps"] == 1
    backup = tmp_path / done["backup"].rsplit("/", 1)[-1]
    assert backup.read_text() == "{}" and ".before-crop-" in backup.name


@pytest.mark.parametrize(
    "rect",
    [[-1, 0, 10, 10], [30, 0, 10, 10], [0, 0, 0, 10], [0, 0, 4, 10], [True, 0, 10, 10]],
)
def test_a_window_off_the_map_or_too_small_is_refused(monkeypatch, tmp_path, rect):
    FakeMap(tmp_path).install(monkeypatch)
    with pytest.raises(ValidationError):
        server.crop_map(rect)


def test_an_unsaved_map_is_not_cropped(monkeypatch, tmp_path):
    fake = FakeMap(tmp_path)
    fake.install(monkeypatch)
    monkeypatch.setattr(
        server, "get_status", lambda: {"map_size_woxels": [35 * T, 20 * T], "map_file": ""}
    )
    refused = server.crop_map([4, 3, 24, 14], confirm=True)
    assert "save the map first" in refused["refused"]
    assert fake.sent == []


class ResizingMap(FakeMap):
    """A FakeMap whose size follows the resize, and whose resize can time out."""

    def __init__(
        self, tmp_path, *, resize_applies=True, resize_times_out=True, vanish_after_resize=False
    ):
        super().__init__(tmp_path)
        self.tiles = [35, 20]
        self.resize_applies = resize_applies
        self.resize_times_out = resize_times_out
        self.status_down = False
        self.vanish_after_resize = vanish_after_resize

    def install(self, monkeypatch):
        super().install(monkeypatch)
        monkeypatch.setattr(server, "CROP_SETTLE_SECONDS", 0.05)

        def status():
            if self.status_down:
                raise server.BridgeUnavailableError("could not reach the bridge")
            return {
                "map_size_woxels": [self.tiles[0] * T, self.tiles[1] * T],
                "map_file": str(self.file),
                "unofficial_patch": {"loaded": False},
            }

        def request(cmd, **params):
            self.sent.append((cmd, params))
            if cmd == "set_map_size":
                if self.resize_applies:
                    self.tiles = [params["width"], params["height"]]
                self.status_down = self.vanish_after_resize
                if self.resize_times_out:
                    raise server.BridgeUnavailableError(
                        "may or may not have been executed", last_command={"cmd": cmd}
                    )
            return {}

        monkeypatch.setattr(server, "get_status", status)
        monkeypatch.setattr(server.bridge, "request", request)


@pytest.fixture(autouse=True)
def no_unfinished_crops(monkeypatch):
    monkeypatch.setattr(server, "_UNFINISHED_CROPS", {})


def test_a_resize_that_timed_out_but_applied_still_finishes_the_crop(monkeypatch, tmp_path):
    """The timeout used to raise with the map cropped and nothing deleted."""
    fake = ResizingMap(tmp_path)
    fake.install(monkeypatch)
    done = server.crop_map([4, 3, 24, 14], confirm=True)
    assert done["changed"] is True
    assert done["resize"]["confirmed_by"] == "get_status"
    assert fake.deleted == [[2]]
    assert "backup" in done


def test_a_resize_that_did_not_apply_changes_nothing_and_says_so(monkeypatch, tmp_path):
    fake = ResizingMap(tmp_path, resize_applies=False)
    fake.install(monkeypatch)
    done = server.crop_map([4, 3, 24, 14], confirm=True)
    assert done["changed"] is False and fake.deleted == []
    assert "did not change" in done["refused"] and "backup" in done


def test_an_unknown_outcome_is_reported_and_blocks_the_same_crop_again(monkeypatch, tmp_path):
    """The natural retry validated the same rect against the cropped map."""
    fake = ResizingMap(tmp_path, vanish_after_resize=True)
    fake.install(monkeypatch)
    done = server.crop_map([4, 3, 24, 14], confirm=True)
    assert done["changed"] == "unknown"
    assert done["backup"] and done["remaining_outside"] == {"objects": [2]}
    assert "crop_map again" in done["next"]
    assert fake.deleted == []

    fake.status_down = False
    again = server.crop_map([4, 3, 24, 14], confirm=True)
    assert again["changed"] is False and "already" in again["refused"]
    assert [c for c, _ in fake.sent].count("set_map_size") == 1


def test_a_failed_delete_returns_what_was_done(monkeypatch, tmp_path):
    """One refused chunk discarded the reply that held `backup`."""
    fake = ResizingMap(tmp_path, resize_times_out=False)
    fake.elements["objects"] = [
        {"id": i, "bounds": [100, 100, 300, 300]} for i in range(1, server.BATCH_LIMIT + 6)
    ]
    fake.install(monkeypatch)
    calls = []

    def delete(ids):
        calls.append(ids)
        if len(calls) == 2:
            raise server.BridgeCommandError("no element with id 103")

    monkeypatch.setattr(server, "delete_elements", delete)
    done = server.crop_map([4, 3, 24, 14], confirm=True)
    assert done["changed"] == "partial"
    assert done["deleted"] == server.BATCH_LIMIT
    assert done["remaining_outside"] == {"objects": list(range(server.BATCH_LIMIT + 1, 106))}
    assert "no element with id 103" in done["error"] and done["backup"]
