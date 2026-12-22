"""Directory browsing for the source-path picker is confined to /media."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from avior_dedup.server import fs_browse
from avior_dedup.server.server import app


@pytest.fixture
def media(tmp_path: Path) -> Path:
    root = tmp_path / "media"
    root.mkdir()
    (root / "tv").mkdir()
    (root / "tv" / "FilmeHD").mkdir()
    (root / "Filme").mkdir()
    (root / ".hidden").mkdir()
    (root / "movie.mkv").write_text("x", encoding="utf-8")
    return root


def test_root_lists_only_visible_directories_sorted(media: Path):
    data = fs_browse.browse_directories(None, root=media)
    assert data["path"] == str(media)
    assert data["parent"] is None
    assert [item["name"] for item in data["dirs"]] == ["Filme", "tv"]
    assert data["dirs"][1]["path"] == str(media / "tv")


def test_nested_directory_returns_parent(media: Path):
    data = fs_browse.browse_directories(str(media / "tv"), root=media)
    assert data["path"] == str(media / "tv")
    assert data["parent"] == str(media)
    assert [item["name"] for item in data["dirs"]] == ["FilmeHD"]

    leaf = fs_browse.browse_directories(str(media / "tv" / "FilmeHD"), root=media)
    assert leaf["dirs"] == []


@pytest.mark.parametrize("bad", ["..", "tv/ FilmeHD", "relative/path"])
def test_relative_paths_are_refused(media: Path, bad: str):
    with pytest.raises(fs_browse.BrowseError):
        fs_browse.browse_directories(bad, root=media)


def test_path_traversal_outside_root_refused(media: Path):
    with pytest.raises(fs_browse.BrowseError):
        fs_browse.browse_directories(str(media.parent), root=media)
    with pytest.raises(fs_browse.BrowseError):
        fs_browse.browse_directories(str(media / "tv" / ".." / ".." / "etc"), root=media)


def test_symlink_escape_not_listed_or_browsed(media: Path, tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (media / "escape").symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink creation not permitted on this host: {exc}")
    data = fs_browse.browse_directories(None, root=media)
    assert "escape" not in [item["name"] for item in data["dirs"]]
    with pytest.raises(fs_browse.BrowseError):
        fs_browse.browse_directories(str(media / "escape"), root=media)


def test_file_and_missing_path(media: Path):
    with pytest.raises(fs_browse.BrowseError):
        fs_browse.browse_directories(str(media / "movie.mkv"), root=media)
    with pytest.raises(fs_browse.BrowseNotFoundError):
        fs_browse.browse_directories(str(media / "nope"), root=media)


def test_endpoint_returns_dirs_and_maps_errors(monkeypatch, media: Path):
    monkeypatch.setattr(fs_browse, "MEDIA_ROOT", media)
    client = TestClient(app)

    ok = client.get("/api/fs/dirs")
    assert ok.status_code == 200
    assert [d["name"] for d in ok.json()["dirs"]] == ["Filme", "tv"]

    nested = client.get("/api/fs/dirs", params={"path": str(media / "tv")})
    assert nested.status_code == 200
    assert nested.json()["dirs"][0]["name"] == "FilmeHD"

    assert client.get("/api/fs/dirs", params={"path": str(media.parent)}).status_code == 400
    assert client.get("/api/fs/dirs", params={"path": str(media / "missing")}).status_code == 404
