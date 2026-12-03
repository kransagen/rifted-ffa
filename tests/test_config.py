from __future__ import annotations

import pytest

from rifted.config import Config, ConfigError


@pytest.fixture
def env(monkeypatch):
    values = {
        "DISCORD_TOKEN": "token",
        "SUPABASE_URL": "https://example.supabase.co/",
        "SUPABASE_SERVICE_KEY": "service-key",
        "SUPABASE_DB_URL": "postgresql://postgres:secret@db.example.supabase.co:5432/postgres",
        "API_KEY": "a-very-long-secret",
        "MC_HOST": "play.rifted.test",
        "MC_PORT": "25565",
        "MC_ONLINE_MODE": "false",
        "MOD_ROLE_IDS": "111111111111111111, 222222222222222222",
        "MOD_GROUP": "mod",
        "ROLE_MAPPINGS": "333333333333333333:vip,444444444444444444:mvp",
        "STAFF_ROLE_ID": "555555555555555555",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    for key in (
        "DISCORD_GUILD_ID",
        "RCON_PASSWORD",
        "REPORTS_CHANNEL_ID",
        "TICKET_CATEGORY_ID",
        "TICKET_CATEGORY_IDS",
        "LEADERBOARD_CHANNEL_ID",
        "LEADERBOARD_UPDATE_SECONDS",
        "WEEKLY_REWARD_CHANNEL_ID",
        "WEEKLY_REWARD_KILLS_1",
        "WEEKLY_REWARD_KILLS_2",
        "WEEKLY_REWARD_KILLS_3",
        "WEEKLY_REWARD_PLAYTIME_1",
        "WEEKLY_REWARD_PLAYTIME_2",
        "WEEKLY_REWARD_PLAYTIME_3",
        "LINK_REMINDER_ENABLED",
        "LINK_REMINDER_CHANNEL_ID",
        "LINK_REMINDER_SECONDS",
        "LINK_REMINDER_TEXT",
    ):
        monkeypatch.delenv(key, raising=False)
    return monkeypatch


def test_config_parses_role_mappings(env):
    config = Config.load()
    mapping = {(m.role_id, m.group) for m in config.role_mappings}
    assert (111111111111111111, "mod") in mapping
    assert (222222222222222222, "mod") in mapping
    assert (333333333333333333, "vip") in mapping
    assert (444444444444444444, "mvp") in mapping
    assert config.supabase_url == "https://example.supabase.co"
    assert config.supabase_db_url == "postgresql://postgres:secret@db.example.supabase.co:5432/postgres"
    assert config.mc_address == "play.rifted.test"
    assert config.mc_online_mode is False
    assert config.staff_role_id == 555555555555555555


def test_config_rejects_example_api_key(env):
    env.setenv("API_KEY", "change-me")
    with pytest.raises(ConfigError):
        Config.load()


def test_config_warns_when_optional_features_are_not_configured(env):
    config = Config.load()
    warnings = config.validate_for_features()
    assert any("REPORTS_CHANNEL_ID" in warning for warning in warnings)
    assert any("RCON" in warning for warning in warnings)


def test_config_rejects_non_postgres_database_url(env):
    env.setenv("SUPABASE_DB_URL", "https://example.supabase.co")
    with pytest.raises(ConfigError):
        Config.load()


def test_config_warns_when_database_url_is_missing(env):
    env.delenv("SUPABASE_DB_URL", raising=False)
    config = Config.load()
    warnings = config.validate_for_features()
    assert any("SUPABASE_DB_URL" in warning for warning in warnings)


def test_config_online_mode_defaults_to_true(env):
    env.delenv("MC_ONLINE_MODE", raising=False)
    assert Config.load().mc_online_mode is True


def test_config_api_host_defaults_to_loopback(env):
    env.delenv("API_HOST", raising=False)
    assert Config.load().api_host == "127.0.0.1"


def test_config_parses_per_category_ticket_ids(env):
    env.setenv("TICKET_CATEGORY_IDS", "general:111, player:222, staff_application:333")
    config = Config.load()
    assert config.ticket_category_ids == {
        "general": 111,
        "player": 222,
        "staff_application": 333,
    }
    assert config.ticket_category_for("general") == 111
    assert config.ticket_category_for("vip") is None


def test_config_ticket_category_falls_back_to_shared_id(env):
    env.setenv("TICKET_CATEGORY_ID", "999")
    config = Config.load()
    assert config.ticket_category_for("vip") == 999


def test_config_rejects_invalid_ticket_category_ids(env):
    env.setenv("TICKET_CATEGORY_IDS", "general=111")
    with pytest.raises(ConfigError):
        Config.load()


def test_config_leaderboard_defaults(env):
    config = Config.load()
    assert config.leaderboard_channel_id is None
    assert config.leaderboard_update_seconds == 600
    assert config.weekly_reward_commands == {}


def test_config_parses_weekly_reward_commands(env):
    env.setenv("WEEKLY_REWARD_KILLS_1", "give %player% diamond 16")
    env.setenv("WEEKLY_REWARD_PLAYTIME_2", "give %player% emerald 4")

    config = Config.load()

    assert config.weekly_reward_commands == {
        "kills": {1: "give %player% diamond 16"},
        "playtime": {2: "give %player% emerald 4"},
    }


def test_config_weekly_reward_channel_falls_back_to_leaderboard(env):
    env.setenv("LEADERBOARD_CHANNEL_ID", "123")
    assert Config.load().weekly_reward_channel_id == 123

    env.setenv("WEEKLY_REWARD_CHANNEL_ID", "456")
    assert Config.load().weekly_reward_channel_id == 456


def test_config_link_reminder_defaults(env):
    config = Config.load()

    assert config.link_reminder_enabled is True
    assert config.link_reminder_channel_id is None
    assert config.link_reminder_seconds == 3600
    assert config.link_reminder_text == ""


def test_config_link_reminder_falls_back_to_leaderboard(env):
    env.setenv("LEADERBOARD_CHANNEL_ID", "123")
    assert Config.load().link_reminder_channel_id == 123

    env.setenv("LINK_REMINDER_CHANNEL_ID", "456")
    assert Config.load().link_reminder_channel_id == 456


def test_config_link_reminder_clamps_the_interval(env):
    env.setenv("LINK_REMINDER_SECONDS", "10")
    assert Config.load().link_reminder_seconds == 300

    env.setenv("LINK_REMINDER_SECONDS", "1800")
    assert Config.load().link_reminder_seconds == 1800


def test_config_link_reminder_can_be_disabled(env):
    env.setenv("LINK_REMINDER_ENABLED", "false")
    assert Config.load().link_reminder_enabled is False
