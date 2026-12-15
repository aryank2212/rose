import pytest

from rosekit.core.settings import OwnerOnlyError, OwnerPass, Settings, SettingsError, dump_toml
from rosekit.core.tools import Tool, ToolBox
from rosekit.core.guard import Guard
from rosekit.core.activity import ActivityLog


def test_owner_switches_need_the_settings_window():
    s = Settings.load()
    assert s.get("owner_only", "auto_texter") is False
    assert s.get("owner_only", "webcam") is False
    with pytest.raises(OwnerOnlyError):
        s.set("owner_only", "auto_texter", True)
    with pytest.raises(OwnerOnlyError):
        OwnerPass("voice")
    s.set("owner_only", "auto_texter", True, owner=OwnerPass("settings-window"))
    assert s.get("owner_only", "auto_texter") is True


def test_round_trip_and_reload(tmp_path):
    s = Settings.load()
    s.set("voice", "follow_up_seconds", 5.5)
    s.set("messaging", "important_contacts", ["Mom", "Riya \"R\""])
    s.set("owner", "name", "Aryan\nK")
    path = s.save()
    again = Settings.load(path)
    assert again.get("voice", "follow_up_seconds") == 5.5
    assert again.get("messaging", "important_contacts") == ["Mom", 'Riya "R"']
    assert again.get("owner", "name") == "Aryan\nK"
    assert again.reload() is True and again.reload() is False


def test_bad_values_are_explained(tmp_path):
    p = tmp_path / "s.toml"
    p.write_text('[voice]\nfollow_up_seconds = "soon"\n')
    with pytest.raises(SettingsError, match="follow_up_seconds"):
        Settings.load(p)
    p.write_text('[brief]\nmorning = "8"\n')
    with pytest.raises(SettingsError, match="08:30"):
        Settings.load(p)
    assert "[owner_only]" in dump_toml(Settings.load().values)


def test_no_tool_may_touch_owner_switches():
    box = ToolBox(Guard(ActivityLog()))

    async def h():
        return "x"

    for name in ("enable_webcam", "set_auto_texter", "change_reply_style"):
        with pytest.raises(ValueError):
            box.add(Tool(name, "d", h))
