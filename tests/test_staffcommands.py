from __future__ import annotations

from types import SimpleNamespace

from rifted.services.staffcommands import (
    CommandEntry,
    build_embeds,
    build_sections,
    chunk_embeds,
    discord_entries,
    is_staff_command,
    live_entries,
    normalize_snapshot,
)


def test_staff_command_filter_keeps_staff_and_drops_player_noise():
    assert is_staff_command("ban", "riftedffa.ban", "RiftedFFA")
    assert is_staff_command("spawn", "spawn.use", "Skript")
    assert is_staff_command("poll", "", "Skript")
    assert is_staff_command("rg", "worldguard.region.define", "WorldGuard")
    assert not is_staff_command("report", "riftedffa.report", "RiftedFFA")
    assert not is_staff_command("home", "essentials.home", "Essentials")
    assert not is_staff_command("scmsg", "", "RiftedFFA")
    assert not is_staff_command("ban", "minecraft.command.ban", "Server")


def test_live_entries_deduplicates_and_uses_snapshot_fields():
    snapshot = {
        "commands": [
            {
                "name": "ban",
                "usage": "/ban <player>",
                "description": "Ban a player.",
                "permission": "riftedffa.ban",
                "plugin": "RiftedFFA",
            },
            {
                "name": "Ban",
                "usage": "/ban <player>",
                "description": "Duplicate.",
                "permission": "riftedffa.ban",
                "plugin": "RiftedFFA",
            },
            {
                "name": "report",
                "usage": "/report",
                "description": "Player report.",
                "permission": "riftedffa.report",
                "plugin": "RiftedFFA",
            },
        ]
    }

    entries = live_entries(snapshot)

    assert [entry.name for entry in entries] == ["ban"]
    assert entries[0].usage == "/ban <player>"
    assert entries[0].permission == "riftedffa.ban"


def test_normalize_snapshot_sanitizes_and_timestamps():
    snapshot = normalize_snapshot(
        {
            "server": "RIFTED FFA",
            "plugins": [{"name": "RiftedFFA", "version": "1.0.0"}],
            "commands": [
                {
                    "name": "/Ban",
                    "usage": "ban <player>",
                    "description": " x " * 400,
                    "permission": "riftedffa.ban",
                    "plugin": "RiftedFFA",
                    "aliases": ["b"],
                }
            ],
        }
    )

    assert snapshot["server"] == "RIFTED FFA"
    assert snapshot["plugins"][0] == {
        "name": "RiftedFFA",
        "version": "1.0.0",
        "enabled": True,
    }
    command = snapshot["commands"][0]
    assert command["name"] == "ban"
    assert command["usage"] == "/ban <player>"
    assert len(command["description"]) <= 512
    assert command["aliases"] == ["b"]
    assert snapshot["received_at"]


def test_sections_are_grouped_in_a_stable_order():
    entries = [
        CommandEntry(
            name="//set",
            usage="//set stone",
            description="Fill the selection.",
            permission="worldedit.region.set",
            plugin="FastAsyncWorldEdit",
        ),
        CommandEntry(
            name="ban",
            usage="/ban <player>",
            description="Ban a player.",
            permission="riftedffa.ban",
            plugin="RiftedFFA",
        ),
        CommandEntry(
            name="staffchat",
            usage="/staffchat <message>",
            description="Send a staff message.",
            permission="staffchat.use",
            plugin="RiftedFFA",
        ),
        CommandEntry(
            name="rolesync",
            usage="/rolesync list",
            description="List mappings.",
            plugin="Discord",
            category="discord_staff",
            discord=True,
        ),
    ]

    sections = build_sections(entries)

    assert [section.key for section in sections] == [
        "punishments",
        "communication",
        "world",
        "discord_staff",
    ]
    assert "`/ban <player>`" in sections[0].lines[0]
    assert "`riftedffa.ban`" in sections[0].lines[0]


def test_discord_entries_build_usage_and_staff_category():
    command = SimpleNamespace(
        name="add",
        qualified_name="rolesync add",
        description="Map a role.",
        parameters=[
            SimpleNamespace(name="role", required=True),
            SimpleNamespace(name="group", required=False),
        ],
    )
    tree = SimpleNamespace(walk_commands=lambda: [command])

    entries = discord_entries(tree)

    assert entries[0].usage == "/rolesync add <role> [group]"
    assert entries[0].category == "discord_staff"
    assert entries[0].discord is True


def test_build_embeds_adds_header_and_chunks_messages():
    config = SimpleNamespace(bot_name="RIFTED FFA", mc_address="play.example.com")
    entries = [
        CommandEntry(
            name=f"cmd{index}",
            usage=f"/cmd{index} <player>",
            description="A command used by staff.",
            permission="staff.test",
            plugin="RiftedFFA",
        )
        for index in range(300)
    ]
    sections = build_sections(entries)

    embeds = build_embeds(
        sections,
        {
            "commands": [{"name": "cmd1"}],
            "plugins": [{"name": "RiftedFFA", "version": "1.0.0"}],
            "received_at": "2026-12-11T12:00:00+00:00",
        },
        config=config,
    )
    chunks = chunk_embeds(embeds)

    assert embeds[0].title == "🛡️ RIFTED FFA • A-team command reference"
    assert any(field.name == "Minecraft commands" for field in embeds[0].fields)
    assert len(embeds) > 2
    assert all(len(chunk) <= 10 for chunk in chunks)
    assert all(sum(len(embed) for embed in chunk) <= 5500 for chunk in chunks)
