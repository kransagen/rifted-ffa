from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rifted.config import RoleMapping
from rifted.services.luckperms import LuckPermsService

LINKED = {"minecraft_uuid": "069a79f4-44e9-4726-a5be-fca90e38aaf5", "minecraft_name": "Notch"}


def make_service(mappings):
    config = SimpleNamespace(
        role_mappings=mappings,
        rcon_enabled=True,
    )
    rcon = AsyncMock()
    rcon.command.return_value = "Set mod for user"
    db = AsyncMock()
    db.insert.return_value = [{"id": 1}]
    db.select.return_value = []
    return LuckPermsService(config, rcon, db), rcon


def member_with_roles(*role_ids: int):
    return SimpleNamespace(
        id=123,
        roles=[SimpleNamespace(id=role_id) for role_id in role_ids],
    )


@pytest.mark.asyncio
async def test_reconcile_sends_one_command_per_group():
    service, rcon = make_service(
        [RoleMapping(1, "mod"), RoleMapping(2, "mod"), RoleMapping(3, "vip")]
    )
    await service.reconcile(member_with_roles(1, 3), LINKED)
    commands = [call.args[0] for call in rcon.command.await_args_list]
    assert commands.count("lp user 069a79f4-44e9-4726-a5be-fca90e38aaf5 parent add mod") == 1
    assert commands.count("lp user 069a79f4-44e9-4726-a5be-fca90e38aaf5 parent add vip") == 1
    assert not any(" parent remove " in command for command in commands)


@pytest.mark.asyncio
async def test_removing_one_of_two_mod_roles_keeps_group():
    service, rcon = make_service([RoleMapping(1, "mod"), RoleMapping(2, "mod")])
    await service.apply_changed_roles(member_with_roles(2), {1}, LINKED)
    commands = [call.args[0] for call in rcon.command.await_args_list]
    assert commands == ["lp user 069a79f4-44e9-4726-a5be-fca90e38aaf5 parent add mod"]


@pytest.mark.asyncio
async def test_removing_last_mapped_role_removes_group():
    service, rcon = make_service([RoleMapping(1, "mod"), RoleMapping(2, "mod")])
    await service.apply_changed_roles(member_with_roles(), {1, 2}, LINKED)
    commands = [call.args[0] for call in rcon.command.await_args_list]
    assert commands == ["lp user 069a79f4-44e9-4726-a5be-fca90e38aaf5 parent remove mod"]


@pytest.mark.asyncio
async def test_database_mappings_are_merged_with_env_mappings():
    service, rcon = make_service([RoleMapping(1, "mod")])

    async def select(table, **kwargs):
        if table == "role_mappings":
            return [{"discord_role_id": "3", "group_name": "vip"}]
        return []

    service.db.select.side_effect = select
    await service.reconcile(member_with_roles(1, 3), LINKED)
    commands = [call.args[0] for call in rcon.command.await_args_list]
    assert "lp user 069a79f4-44e9-4726-a5be-fca90e38aaf5 parent add mod" in commands
    assert "lp user 069a79f4-44e9-4726-a5be-fca90e38aaf5 parent add vip" in commands


@pytest.mark.asyncio
async def test_reconcile_removes_groups_that_are_no_longer_mapped():
    service, rcon = make_service([])

    async def select(table, **kwargs):
        if table == "role_sync_log":
            return [{"group_name": "vip"}]
        return []

    service.db.select.side_effect = select
    await service.reconcile(member_with_roles(), LINKED)
    commands = [call.args[0] for call in rcon.command.await_args_list]
    assert commands == ["lp user 069a79f4-44e9-4726-a5be-fca90e38aaf5 parent remove vip"]


@pytest.mark.asyncio
async def test_remove_all_clears_env_and_database_groups():
    service, rcon = make_service([RoleMapping(1, "mod")])

    async def select(table, **kwargs):
        if table == "role_mappings":
            return [{"discord_role_id": "3", "group_name": "vip"}]
        if table == "role_sync_log":
            return [{"group_name": "helper"}]
        return []

    service.db.select.side_effect = select
    await service.remove_all(member_with_roles(), LINKED)
    commands = [call.args[0] for call in rcon.command.await_args_list]
    assert "lp user 069a79f4-44e9-4726-a5be-fca90e38aaf5 parent remove mod" in commands
    assert "lp user 069a79f4-44e9-4726-a5be-fca90e38aaf5 parent remove vip" in commands
    assert "lp user 069a79f4-44e9-4726-a5be-fca90e38aaf5 parent remove helper" in commands
