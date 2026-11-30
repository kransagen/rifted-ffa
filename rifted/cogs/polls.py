from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import theme, ui
from ..services.polls import PollError, parse_duration

log = logging.getLogger(__name__)


class PollCog(commands.Cog):
    poll_group = app_commands.Group(name="poll", description="Create and manage yes/no polls.")

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.polls.on_vote = self._handle_vote
        try:
            poll = await self.bot.polls.get_active()
            if poll:
                self.bot.add_view(ui.poll_view(poll, on_vote=self._handle_vote))
        except Exception:
            log.debug("Could not restore the active poll view", exc_info=True)
        self._refresh.start()

    def cog_unload(self) -> None:
        self._refresh.cancel()

    def _is_staff(self, interaction: discord.Interaction) -> bool:
        return ui.is_staff(interaction.user, self.bot.config)

    async def _staff_error(self, interaction: discord.Interaction) -> None:
        embed = theme.error("Staff only.", config=self.bot.config)
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _handle_vote(
        self,
        interaction: discord.Interaction,
        poll_id: str,
        vote: bool,
    ) -> None:
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)

        poll = await self.bot.polls.get(poll_id)
        if not poll or str(poll.get("status")) != "active" or not poll.get("active"):
            await interaction.followup.send(
                embed=theme.error("This poll has already ended.", config=self.bot.config),
                ephemeral=True,
            )
            return

        try:
            state = await self.bot.polls.vote(
                poll_id,
                voter_key=f"discord:{interaction.user.id}",
                voter_name=interaction.user.display_name,
                source="discord",
                vote=vote,
            )
        except PollError as exc:
            await interaction.followup.send(
                embed=theme.error(str(exc), config=self.bot.config),
                ephemeral=True,
            )
            return
        except Exception:
            log.exception("Could not store a Discord poll vote")
            await interaction.followup.send(
                embed=theme.error("Your vote could not be saved. Try again.", config=self.bot.config),
                ephemeral=True,
            )
            return

        label = "YES" if vote else "NO"
        if state.get("live_results"):
            text = (
                f"Your vote: **{label}**\n"
                f"✅ **{state['yes']}** ({state['yes_percent']}%) • "
                f"❌ **{state['no']}** ({state['no_percent']}%)"
            )
        else:
            text = f"Your vote: **{label}**. Results will be shown when the poll ends."
        await interaction.followup.send(
            embed=theme.success(text, config=self.bot.config),
            ephemeral=True,
        )

    @tasks.loop(seconds=2)
    async def _refresh(self) -> None:
        try:
            await self.bot.polls.end_expired()
        except Exception:
            log.exception("Could not finish expired polls")
        for poll_id in list(self.bot.polls.dirty):
            self.bot.polls.dirty.discard(poll_id)
            try:
                poll = await self.bot.polls.get(poll_id)
                if poll:
                    await self.bot.polls.refresh_message(poll)
            except Exception:
                log.exception("Could not refresh poll %s", poll_id)

    @_refresh.before_loop
    async def _before_refresh(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------- commands

    @poll_group.command(name="create", description="Start a new yes/no poll.")
    @app_commands.guild_only()
    @app_commands.describe(
        question="What should players vote on?",
        duration="How long the poll runs, e.g. 60s, 5m or 1h (max 1 hour).",
        live="Show the live vote count while the poll is running.",
    )
    async def create(
        self,
        interaction: discord.Interaction,
        question: str,
        duration: str = "60s",
        live: bool = True,
    ) -> None:
        if not self._is_staff(interaction):
            await self._staff_error(interaction)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            seconds = parse_duration(
                duration,
                default=self.bot.config.poll_default_seconds,
                maximum=self.bot.config.poll_max_seconds,
            )
            poll = await self.bot.polls.create(
                question=question,
                duration_seconds=seconds,
                created_by=interaction.user.display_name,
                created_by_discord_id=interaction.user.id,
                source="discord",
                live_results=live,
            )
        except PollError as exc:
            await interaction.edit_original_response(
                embed=theme.error(str(exc), config=self.bot.config)
            )
            return
        except Exception:
            log.exception("Could not create a poll from Discord")
            await interaction.edit_original_response(
                embed=theme.error("The poll could not be started.", config=self.bot.config)
            )
            return

        state = await self.bot.polls.state(poll)
        await interaction.edit_original_response(
            embed=ui.poll_embed(poll, state=state, config=self.bot.config)
        )

    @poll_group.command(name="stop", description="End the running poll and post the results.")
    @app_commands.guild_only()
    async def stop(self, interaction: discord.Interaction) -> None:
        if not self._is_staff(interaction):
            await self._staff_error(interaction)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        poll = await self.bot.polls.finish_active(status="ended")
        if not poll:
            await interaction.edit_original_response(
                embed=theme.info("No poll is running right now.", config=self.bot.config)
            )
            return
        state = await self.bot.polls.state(poll)
        await interaction.edit_original_response(
            embed=ui.poll_embed(poll, state=state, config=self.bot.config)
        )

    @poll_group.command(name="cancel", description="Cancel the running poll without results.")
    @app_commands.guild_only()
    async def cancel(self, interaction: discord.Interaction) -> None:
        if not self._is_staff(interaction):
            await self._staff_error(interaction)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        poll = await self.bot.polls.finish_active(status="cancelled")
        if not poll:
            await interaction.edit_original_response(
                embed=theme.info("No poll is running right now.", config=self.bot.config)
            )
            return
        state = await self.bot.polls.state(poll)
        await interaction.edit_original_response(
            embed=ui.poll_embed(poll, state=state, config=self.bot.config)
        )

    @poll_group.command(name="status", description="Show the running poll.")
    @app_commands.guild_only()
    async def status(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        poll = await self.bot.polls.get_active()
        if not poll:
            await interaction.edit_original_response(
                embed=theme.info("No poll is running right now.", config=self.bot.config)
            )
            return
        state = await self.bot.polls.state(poll)
        await interaction.edit_original_response(
            embed=ui.poll_embed(poll, state=state, config=self.bot.config)
        )

    @poll_group.command(name="history", description="Show the last polls and their results.")
    @app_commands.guild_only()
    async def history(self, interaction: discord.Interaction) -> None:
        if not self._is_staff(interaction):
            await self._staff_error(interaction)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        polls = await self.bot.polls.history()
        await interaction.edit_original_response(
            embed=ui.poll_history_embed(polls, config=self.bot.config)
        )


async def setup(bot) -> None:
    await bot.add_cog(PollCog(bot))
