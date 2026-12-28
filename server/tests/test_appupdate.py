"""App updates from the laptop to the show computer (on throwaway copies of the app)."""
import io
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lightshow import appupdate  # noqa: E402

REAL = Path(__file__).resolve().parents[2]


def copy_app(dst: Path) -> Path:
    shutil.copytree(REAL / "server" / "lightshow", dst / "server" / "lightshow",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (dst / "server" / "requirements.txt").write_bytes((REAL / "server" / "requirements.txt").read_bytes())
    (dst / "web" / "dist").mkdir(parents=True)
    (dst / "web" / "dist" / "index.html").write_text("<html>v1</html>")
    (dst / "web" / "dist" / "old-asset.js").write_text("old")
    (dst / "web" / "dist" / "assets").mkdir()
    (dst / "web" / "dist" / "assets" / "app.js").write_text("app")
    return dst


@pytest.fixture()
def pair(tmp_path):
    laptop = copy_app(tmp_path / "laptop")
    showpc = copy_app(tmp_path / "showpc")
    (showpc / "update.key").write_text("secret-123")
    (laptop / "web" / "dist" / "index.html").write_text("<html>v2</html>")      # the laptop has a newer app
    (laptop / "web" / "dist" / "old-asset.js").unlink()
    (laptop / "web" / "dist" / "new-asset.js").write_text("new")
    with open(laptop / "server" / "lightshow" / "schedule.py", "a") as f:
        f.write("\nNEW_FEATURE = True\n")
    return laptop, showpc


def test_update_installs_backs_up_and_can_be_undone(pair):
    laptop, showpc = pair
    before = appupdate.build_id(showpc)
    assert before != appupdate.build_id(laptop)
    assert appupdate.check_key("secret-123", showpc) and not appupdate.check_key("nope", showpc)
    assert not appupdate.check_key("secret-123", laptop)          # no key file: never accepts updates
    new = appupdate.apply_update(appupdate.pack_app(laptop), showpc)
    assert new == appupdate.build_id(laptop) == appupdate.build_id(showpc)
    assert (showpc / "web" / "dist" / "new-asset.js").exists()
    assert not (showpc / "web" / "dist" / "old-asset.js").exists()     # stale files removed
    assert "NEW_FEATURE" in (showpc / "server" / "lightshow" / "schedule.py").read_text()
    assert (showpc / "update.key").read_text() == "secret-123"         # key and data untouched
    appupdate.restore(showpc)
    assert appupdate.build_id(showpc) == before


def test_broken_update_changes_nothing(pair):
    laptop, showpc = pair
    (laptop / "server" / "lightshow" / "api.py").write_text("this is not python (")
    before = appupdate.build_id(showpc)
    with pytest.raises(appupdate.UpdateError, match="failed to load"):
        appupdate.apply_update(appupdate.pack_app(laptop), showpc)
    assert appupdate.build_id(showpc) == before


def test_rejects_new_packages_and_odd_files(pair):
    laptop, showpc = pair
    with open(laptop / "server" / "requirements.txt", "a") as f:
        f.write("somethingnew\n")
    with pytest.raises(appupdate.UpdateError, match="Python packages"):
        appupdate.apply_update(appupdate.pack_app(laptop), showpc, test_import=False)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.txt", f"{appupdate.KIND}\nx\n{appupdate.requirements_id(showpc)}\n")
        z.writestr("app/../evil.txt", "x")
    with pytest.raises(appupdate.UpdateError, match="Unexpected file"):
        appupdate.apply_update(buf.getvalue(), showpc, test_import=False)
    with pytest.raises(appupdate.UpdateError):
        appupdate.apply_update(b"junk", showpc)


def test_update_endpoint_needs_the_key(tmp_path, monkeypatch):
    monkeypatch.setenv("LIGHTSHOW_DATA", str(tmp_path / "data"))
    from fastapi.testclient import TestClient
    from lightshow.api import app
    with TestClient(app) as c:
        assert c.post("/api/app/update", content=b"x", headers={"X-Update-Key": "guess"}).status_code == 403
        v = c.get("/api/version").json()
        assert len(v["build"]) == 10 and v["accepts_updates"] is False
