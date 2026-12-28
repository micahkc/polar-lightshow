"""Shows made on one computer are sent to the show computer (here: two app instances)."""
import importlib
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_song import make  # noqa: E402
from lightshow import transfer  # noqa: E402
from lightshow.models import Controller, Setup  # noqa: E402
from lightshow.store import Store  # noqa: E402


def test_normalize_url():
    assert transfer.normalize_url("192.168.0.50") == "http://192.168.0.50:8000"
    assert transfer.normalize_url("http://showpc:9000/") == "http://showpc:9000"
    assert transfer.normalize_url(" showpc ") == "http://showpc:8000"
    assert transfer.normalize_url("") == ""


def test_merge_setup_keeps_their_port_and_audio():
    mine = Setup.example()
    mine.controllers = [Controller(id="mega", name="Mega", port="/dev/ttyACM0", channels=37, header="~!")]
    mine.audio_device = "Speakers (laptop)"
    theirs = Setup.example()
    theirs.controllers = [Controller(id="mega", name="Old", port="COM3", channels=16)]
    theirs.audio_device = "Headphones (aux)"
    m = transfer.merge_setup(mine, theirs)
    assert m.controllers[0].port == "COM3" and m.controllers[0].channels == 37 and m.controllers[0].header == "~!"
    assert m.audio_device == "Headphones (aux)"
    assert [p.id for p in m.props] == [p.id for p in mine.props]


def test_pack_unpack_roundtrip_and_bad_files(tmp_path):
    from lightshow.models import Show
    a, b = Store(tmp_path / "a"), Store(tmp_path / "b")
    s = Show(name="Jingle", song_file="song.mp3")
    a.save_show(s, snapshot=False)
    (a.show_dir(s.id) / "song.mp3").write_bytes(b"ID3fake")
    a.save_analysis(s.id, {"tempo": 120})
    got = transfer.unpack_show(b, transfer.pack_show(a, s.id))
    assert got.name == "Jingle" and b.get_show(s.id).updated == a.get_show(s.id).updated
    assert (b.show_dir(s.id) / "song.mp3").read_bytes() == b"ID3fake"
    assert b.get_analysis(s.id) == {"tempo": 120}
    # sending again replaces it, and the old version is in undo history
    transfer.unpack_show(b, transfer.pack_show(a, s.id))
    assert len(b.history(s.id)) == 1
    with pytest.raises(transfer.TransferError):
        transfer.unpack_show(b, b"not a zip")


@pytest.fixture()
def show_computer(tmp_path_factory):
    """A real second server on a free port, with its own data folder."""
    import socket
    import uvicorn
    data = tmp_path_factory.mktemp("showpc")
    mp = pytest.MonkeyPatch()
    mp.setenv("LIGHTSHOW_DATA", str(data))
    import lightshow.api as api_mod
    api2 = importlib.reload(api_mod)          # separate app state for the second server
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    srv = uvicorn.Server(uvicorn.Config(api2.app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True); t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", data
    srv.should_exit = True; t.join(5); mp.undo()
    importlib.reload(api_mod)


def test_send_to_show_computer(show_computer, tmp_path, monkeypatch):
    url, their_data = show_computer
    song = tmp_path / "s.wav"; make(str(song), duration=12)
    mine = Store(tmp_path / "mine")
    from lightshow.models import Show
    s = Show(name="Ours", song_file="song.wav")
    mine.save_show(s, snapshot=False)
    (mine.show_dir(s.id) / "song.wav").write_bytes(song.read_bytes())
    setup = mine.get_setup(); setup.controllers[0].port = "/dev/ttyACM0"; setup.audio_device = "laptop"; mine.save_setup(setup)

    assert transfer.remote_status(url)["shows"] == {}
    transfer.send_show(mine, url, s.id)
    st = transfer.remote_status(url)
    assert st["shows"] == {s.id: mine.get_show(s.id).updated}
    theirs = Store(their_data)
    assert (theirs.show_dir(s.id) / "song.wav").exists()
    assert transfer.send_setup(mine, url) == 1
    merged = Store(their_data).get_setup()
    assert merged.controllers[0].port != "/dev/ttyACM0" and merged.audio_device != "laptop"
    with pytest.raises(transfer.TransferError, match="Can't reach"):
        transfer.remote_status("http://127.0.0.1:1")
