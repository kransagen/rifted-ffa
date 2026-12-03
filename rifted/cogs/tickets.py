from __future__ import annotations

import logging
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from .. import theme, ui
from ..services.tickets import TicketError

log = logging.getLogger(__name__)


class TicketCreateModal(discord.ui.Modal):
    subject: discord.ui.TextInput = discord.ui.TextInput(
        label="Subject",
        placeholder="A short summary of your issue",
        max_length=100,
    )
    description: discord.ui.TextInput = discord.ui.TextInput(
        label="Description",
        placeholder="Explain what happened, include names and times if relevant.",
        style=discord.TextStyle.paragraph,
        max_length=1500,
    )

    def __init__(self, bot, category_key: str):
        label, _emoji, _description = ui.TICKET_CATEGORIES[category_key]
        super().__init__(
            title=f"{label} • New ticket",
            custom_id=f"ticket:create:{category_key}",
            timeout=600,
        )
        self.bot = bot
        self.category_key = category_key

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            await interaction.edit_original_response(
                embed=theme.error("Tickets can only be opened in a server.", config=self.bot.config)
            )
            return
        try:
            ticket, channel = await self.bot.tickets.create(
                guild=guild,
                user=interaction.user,
                category=self.category_key,
                subject=str(self.subject.value),
                description=str(self.description.value),
            )
        except TicketError as exc:
            await interaction.edit_original_response(
                embed=theme.error(str(exc), title="Could not open ticket", config=self.bot.config)
            )
            return
        except Exception:
            log.exception("Could not create a ticket")
            await interaction.edit_original_response(
                embed=theme.error(
                    "Something went wrong while creating your ticket. Please try again.",
                    config=self.bot.config,
                )
            )
            return

        await interaction.edit_original_response(
            embed=theme.success(
                f"Your ticket has been created: {channel.mention}\n"
                f"**Ticket number:** #{ticket.get('ticket_number')}",
                title="🎫 Ticket opened",
                config=self.bot.config,
            )
        )


class CloseTicketModal(discord.ui.Modal):
    reason: discord.ui.TextInput = discord.ui.TextInput(
        label="Close reason",
        placeholder="Why is this ticket being closed?",
        style=discord.TextStyle.paragraph,
        max_length=500,
        required=False,
    )

    def __init__(self, bot, ticket: dict[str, Any]):
        super().__init__(
            title=f"Close ticket #{ticket.get('ticket_number', '?')}",
            custom_id=f"ticket:close_modal:{ticket['id']}",
            timeout=300,
        )
        self.bot = bot
        self.ticket = ticket

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.edit_original_response(
                embed=theme.error("This is not a ticket channel.", config=self.bot.config)
            )
            return
        try:
            await self.bot.tickets.close(
                ticket=self.ticket,
                channel=channel,
                closed_by=interaction.user,
                reason=str(self.reason.value or ""),
            )
        except TicketError as exc:
            await interaction.edit_original_response(
                embed=theme.error(str(exc), config=self.bot.config)
            )
            return
        except Exception:
            log.exception("Could not close ticket %s", self.ticket.get("id"))
            await interaction.edit_original_response(
                embed=theme.error(
                    "Something went wrong while closing the ticket. Check my Manage Channels permission.",
                    config=self.bot.config,
                )
            )
            return
        await interaction.edit_original_response(
            embed=theme.success(
                "Ticket closed. A transcript has been saved and the channel will disappear shortly.",
                config=self.bot.config,
            )
        )


class AddMemberView(discord.ui.View):
    def __init__(self, bot, ticket: dict[str, Any], channel: discord.TextChannel):
        super().__init__(timeout=120)
        self.bot = bot
        self.ticket = ticket
        self.channel = channel

    @discord.ui.select(
        cls=discord.ui.UserSelect,
        placeholder="Pick a member to add to this ticket",
        min_values=1,
        max_values=1,
    )
    async def pick(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        member = select.values[0]
        if not isinstance(member, discord.Member):
            await interaction.response.send_message(
                embed=theme.error("That user is not a member of this server.", config=self.bot.config),
                ephemeral=True,
            )
            return
        try:
            await self.channel.set_permissions(
                member,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
            )
        except discord.HTTPException:
            log.exception("Could not add member to ticket channel")
            await interaction.response.send_message(
                embed=theme.error(
                    "Could not add that member. Check my Manage Channels permission.",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            embed=theme.success(f"{member.mention} was added to this ticket.", config=self.bot.config),
            ephemeral=True,
        )


class TicketCog(commands.Cog):
    ticket_group = app_commands.Group(name="ticket", description="Support ticket system")

    def __init__(self, bot):
        self.bot = bot

    def _is_staff(self, interaction: discord.Interaction) -> bool:
        return ui.is_staff(interaction.user, self.bot.config)

    @ticket_group.command(name="panel", description="Post the ticket panel in this channel.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def panel(self, interaction: discord.Interaction) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
            )
            return
        if not isinstance(interaction.channel, discord.abc.Messageable):
            await interaction.response.send_message(
                embed=theme.error("I cannot post here.", config=self.bot.config), ephemeral=True
            )
            return
        await interaction.channel.send(
            embed=ui.ticket_panel_embed(self.bot.config), view=ui.ticket_panel_view()
        )
        await interaction.response.send_message(
            embed=theme.success("Ticket panel posted.", config=self.bot.config), ephemeral=True
        )

    @ticket_group.command(
        name="requestclose",
        description="Ask the ticket owner to close the ticket if it is resolved.",
    )
    @app_commands.guild_only()
    async def requestclose(self, interaction: discord.Interaction) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
            )
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                embed=theme.error("Use this inside a ticket channel.", config=self.bot.config),
                ephemeral=True,
            )
            return
        ticket = await self.bot.tickets.get_by_channel(interaction.channel.id)
        if not ticket:
            await interaction.response.send_message(
                embed=theme.error("This channel is not a ticket.", config=self.bot.config),
                ephemeral=True,
            )
            return
        if str(ticket.get("status")) == "closed":
            await interaction.response.send_message(
                embed=theme.error("This ticket is already closed.", config=self.bot.config),
                ephemeral=True,
            )
            return
        await interaction.channel.send(
            embed=ui.ticket_close_request_embed(ticket, self.bot.config),
            view=ui.ticket_close_request_view(ticket),
        )
        await interaction.response.send_message(
            embed=theme.success(
                "The ticket owner has been asked to close the ticket.", config=self.bot.config
            ),
            ephemeral=True,
        )

    @ticket_group.command(name="close", description="Close the ticket in the current channel.")
    @app_commands.guild_only()
    async def close(self, interaction: discord.Interaction) -> None:
        if interaction.channel_id is None:
            return
        ticket = await self.bot.tickets.get_by_channel(interaction.channel_id)
        if not ticket:
            await interaction.response.send_message(
                embed=theme.error("This channel is not a ticket.", config=self.bot.config),
                ephemeral=True,
            )
            return
        if not self._is_staff(interaction) and str(interaction.user.id) != str(ticket.get("user_id")):
            await interaction.response.send_message(
                embed=theme.error("Only staff or the ticket owner can close this.", config=self.bot.config),
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(CloseTicketModal(self.bot, ticket))

    @ticket_group.command(name="add", description="Add a member to the current ticket.")
    @app_commands.guild_only()
    @app_commands.describe(member="Member to add")
    async def add(self, interaction: discord.Interaction, member: discord.Member) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
            )
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                embed=theme.error("Use this inside a ticket channel.", config=self.bot.config),
                ephemeral=True,
            )
            return
        ticket = await self.bot.tickets.get_by_channel(interaction.channel.id)
        if not ticket:
            await interaction.response.send_message(
                embed=theme.error("This channel is not a ticket.", config=self.bot.config),
                ephemeral=True,
            )
            return
        try:
            await interaction.channel.set_permissions(
                member,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
            )
        except discord.HTTPException:
            await interaction.response.send_message(
                embed=theme.error("Could not add that member.", config=self.bot.config),
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            embed=theme.success(f"{member.mention} was added to this ticket.", config=self.bot.config),
            ephemeral=True,
        )

    @ticket_group.command(name="info", description="Show information about the current ticket.")
    @app_commands.guild_only()
    async def info(self, interaction: discord.Interaction) -> None:
        if interaction.channel_id is None:
            return
        ticket = await self.bot.tickets.get_by_channel(interaction.channel_id)
        if not ticket:
            await interaction.response.send_message(
                embed=theme.error("This channel is not a ticket.", config=self.bot.config),
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            embed=ui.ticket_embed(ticket, self.bot.config), ephemeral=True
        )

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type is not discord.InteractionType.component:
            return
        custom_id = (interaction.data or {}).get("custom_id", "")
        if not isinstance(custom_id, str) or not custom_id.startswith("ticket:"):
            return

        try:
            if custom_id.startswith("ticket:open:"):
                key = custom_id.split(":", 2)[2]
                if key not in ui.TICKET_CATEGORIES:
                    await interaction.response.send_message(
                        embed=theme.error("Unknown ticket category.", config=self.bot.config),
                        ephemeral=True,
                    )
                    return
                await interaction.response.send_modal(TicketCreateModal(self.bot, key))
                return

            parts = custom_id.split(":")
            action = parts[1] if len(parts) > 1 else ""
            ticket_id = parts[2] if len(parts) > 2 else ""

            if action == "rate":
                raw_rating = parts[3] if len(parts) > 3 else ""
                await interaction.response.defer(ephemeral=True, thinking=True)
                try:
                    rating = int(raw_rating)
                    await self.bot.tickets.rate(ticket_id, interaction.user.id, rating)
                except (TypeError, ValueError):
                    await interaction.followup.send(
                        embed=theme.error("Invalid rating.", config=self.bot.config),
                        ephemeral=True,
                    )
                    return
                except TicketError as exc:
                    await interaction.followup.send(
                        embed=theme.error(str(exc), config=self.bot.config), ephemeral=True
                    )
                    return
                except Exception:
                    log.exception("Could not save ticket rating")
                    await interaction.followup.send(
                        embed=theme.error(
                            "Your rating could not be saved. Please try again.",
                            config=self.bot.config,
                        ),
                        ephemeral=True,
                    )
                    return
                await interaction.followup.send(
                    embed=ui.ticket_rating_thanks(self.bot.config, rating),
                    ephemeral=True,
                )
                try:
                    if interaction.message is not None:
                        await interaction.message.edit(view=None)
                except discord.HTTPException:
                    pass
                return

            if action == "claim":
                if not self._is_staff(interaction):
                    await interaction.response.send_message(
                        embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
                    )
                    return
                await interaction.response.defer(ephemeral=True, thinking=True)
                try:
                    updated = await self.bot.tickets.claim(ticket_id, interaction.user)
                except TicketError as exc:
                    await interaction.followup.send(embed=theme.error(str(exc), config=self.bot.config), ephemeral=True)
                    return
                await interaction.followup.send(
                    embed=theme.success(
                        f"You claimed ticket #{updated.get('ticket_number')}.", config=self.bot.config
                    ),
                    ephemeral=True,
                )
                return

            if action == "close":
                ticket = await self.bot.tickets.get(ticket_id)
                if not ticket:
                    await interaction.response.send_message(
                        embed=theme.error("That ticket does not exist.", config=self.bot.config),
                        ephemeral=True,
                    )
                    return
                if not self._is_staff(interaction) and str(interaction.user.id) != str(ticket.get("user_id")):
                    await interaction.response.send_message(
                        embed=theme.error("Only staff or the ticket owner can close this.", config=self.bot.config),
                        ephemeral=True,
                    )
                    return
                await interaction.response.send_modal(CloseTicketModal(self.bot, ticket))
                return

            if action == "add":
                if not self._is_staff(interaction):
                    await interaction.response.send_message(
                        embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
                    )
                    return
                ticket = await self.bot.tickets.get(ticket_id)
                if not ticket:
                    await interaction.response.send_message(
                        embed=theme.error("That ticket does not exist.", config=self.bot.config),
                        ephemeral=True,
                    )
                    return
                if not isinstance(interaction.channel, discord.TextChannel):
                    await interaction.response.send_message(
                        embed=theme.error("This is not a ticket channel.", config=self.bot.config),
                        ephemeral=True,
                    )
                    return
                await interaction.response.send_message(
                    embed=theme.info("Pick a member to add to this ticket.", config=self.bot.config),
                    view=AddMemberView(self.bot, ticket, interaction.channel),
                    ephemeral=True,
                )
                return
        except Exception:
            log.exception("Ticket interaction failed: %s", custom_id)
            try:
                if interaction.response.is_done():
                    await interaction.followup.send(
                        embed=theme.error("Something went wrong.", config=self.bot.config), ephemeral=True
                    )
                else:
                    await interaction.response.send_message(
                        embed=theme.error("Something went wrong.", config=self.bot.config), ephemeral=True
                    )
            except discord.HTTPException:
                pass


async def setup(bot) -> None:
    await bot.add_cog(TicketCog(bot))
