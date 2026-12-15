import asyncio

from rosekit.core.activity import ActivityLog
from rosekit.core.guard import Action, Guard, Risk, classify


def test_classify():
    assert classify(Action("shell", "", {"command": "ls -la"})) is Risk.SAFE
    assert classify(Action("shell", "", {"command": "sudo pacman -Syu"})) is Risk.ASK
    assert classify(Action("shell", "", {"command": "rm -rf ~"})) is Risk.NEVER
    assert classify(Action("send_message", "")) is Risk.ASK
    assert classify(Action("agent", "")) is Risk.ASK


async def test_allow_deny_and_timeout():
    g = Guard(ActivityLog(), timeout=0.2)
    closed = []
    g.closed_listeners.append(closed.append)

    async def says_yes(action):
        return True

    g.add_approver(says_yes)
    ran, result = await g.run(Action("delete", "Delete x"), lambda: asyncio.sleep(0, result="gone"))
    assert ran and result == "gone" and len(closed) == 1

    g2 = Guard(ActivityLog(), timeout=0.1)
    ran, _ = await g2.run(Action("delete", "Delete y"), lambda: asyncio.sleep(0))
    assert not ran  # nobody answered: no


async def test_never_is_refused_even_if_allowed():
    g = Guard(ActivityLog())

    async def yes(action):
        return True

    g.add_approver(yes)
    ran, _ = await g.run(Action("shell", "", {"command": "rm -rf /"}), lambda: asyncio.sleep(0))
    assert not ran
