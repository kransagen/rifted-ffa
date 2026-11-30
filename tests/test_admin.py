from __future__ import annotations

from types import SimpleNamespace

from rifted.cogs.admin import AdminCog


def test_rolesync_commands_are_registered():
    cog = AdminCog(SimpleNamespace())
    names = {command.name for command in cog.sync_group.commands}
    assert {"member", "all", "add", "remove", "list"} <= names
