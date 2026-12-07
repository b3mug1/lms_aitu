from argparse import Namespace

from app import moodle_mac


def test_gui_pairs_with_dialog_code_and_starts_background_updates(monkeypatch, tmp_path):
    monkeypatch.setattr(moodle_mac, "CONFIG", tmp_path / "device.json")
    dialogs = []
    launch_agents = []

    def dialog(_message, mode="notice"):
        dialogs.append(mode)
        return "code-from-telegram" if mode == "code" else "ok"

    def pair(args, read_code):
        assert args.action == "pair"
        assert read_code() == "code-from-telegram"
        return True

    monkeypatch.setattr(moodle_mac, "mac_dialog", dialog)
    monkeypatch.setattr(moodle_mac, "with_profile_lock", pair)
    monkeypatch.setattr(moodle_mac, "manage_launch_agent", lambda install: launch_agents.append(install))
    moodle_mac.run_gui(Namespace(action="gui"))
    assert dialogs == ["start", "code", "notice"]
    assert launch_agents == [True]


def test_gui_cancel_does_not_start_background_updates(monkeypatch, tmp_path):
    monkeypatch.setattr(moodle_mac, "CONFIG", tmp_path / "device.json")
    monkeypatch.setattr(moodle_mac, "mac_dialog", lambda *_: None)
    launch_agents = []
    monkeypatch.setattr(moodle_mac, "manage_launch_agent", lambda install: launch_agents.append(install))
    moodle_mac.run_gui(Namespace(action="gui"))
    assert launch_agents == []
