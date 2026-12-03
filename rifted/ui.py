from __future__ import annotations

from typing import Any

import discord

from . import theme
from .config import Config

TICKET_CATEGORIES: dict[str, tuple[str, str, str]] = {
    "general": ("General Support", "💬", "Questions, account help or anything else."),
    "player": ("Report a Player", "🚨", "Report a rule breaker with evidence."),
    "appeal": ("Appeal", "⚖️", "Appeal a punishment or a ban."),
    "vip": ("VIP", "💎", "VIP rank, perks and store questions."),
    "other": ("Other", "📩", "Anything that does not fit the categories above."),
    "partnerships": ("Partnerships", "🤝", "Partnership and collaboration offers."),
    "staff_application": ("Staff Application", "🛡️", "Apply to join the RIFTED FFA staff team."),
    # Legacy category kept so old tickets still render correctly.
    "bug": ("Bug Report", "🐛", "Something on the server or Discord is broken."),
}

# Categories shown on the public panel, in button order.
TICKET_PANEL_KEYS = (
    "general",
    "player",
    "appeal",
    "vip",
    "other",
    "partnerships",
    "staff_application",
)

STAFF_APPLICATION_QUESTIONS = (
    "What is your Minecraft username?",
    "How old are you?",
    "What is your Discord username?",
    "How active are you on Discord and on Rifted FFA?",
    "How many hours per week can you realistically be active?",
    "Why do you want to become a staff member on Rifted FFA?",
    "Why should we choose you over other applicants?",
    "Do you have any previous staff experience? If yes, please describe your previous roles.",
    "How would you handle an argument between two members?",
    "What would you do if a player was repeatedly breaking the rules?",
    "How would you handle a situation where your friend breaks the rules?",
    "What would you do if another staff member was abusing their permissions?",
    "How would you respond to a member who is being disrespectful towards you?",
    "How would you deal with private or confidential staff information?",
    "What do you think makes someone a good staff member?",
    "Is there anything else you would like us to know about you?",
)

# Per-category message posted right after a ticket channel is created.
TICKET_CATEGORY_MESSAGES: dict[str, str] = {
    "general": (
        "Thanks for opening a ticket! Describe your issue in as much detail as possible. "
        "Include your Minecraft username, what you were doing and any error messages. "
        "A staff member will reply as soon as possible."
    ),
    "player": (
        "Thanks for the report. Please send:\n"
        "• the **exact Minecraft username** of the player,\n"
        "• **what happened** and when,\n"
        "• **evidence** (clip, screenshot or chat log) if you have any.\n\n"
        "Do not open a report ticket for something that is not a rule violation."
    ),
    "appeal": (
        "Please include:\n"
        "• your **Minecraft username**,\n"
        "• what punishment you received and **when**,\n"
        "• why you think it should be removed.\n\n"
        "Appeals are reviewed by staff; the decision may take some time."
    ),
    "vip": (
        "Thanks for your interest in VIP. Tell us:\n"
        "• your **Minecraft username**,\n"
        "• which VIP rank or perk you are asking about,\n"
        "• what exactly you need help with (purchase, missing perk, etc.)."
    ),
    "other": (
        "Tell us what you need help with. Include your **Minecraft username** and any "
        "relevant details. If your issue fits another category, staff may move the ticket."
    ),
    "partnerships": (
        "Thanks for reaching out! Please include:\n"
        "• your **server, community or brand name**,\n"
        "• what you are proposing,\n"
        "• links to your Discord/website and current member counts.\n\n"
        "We review every partnership request individually."
    ),
}


def ticket_category_message(category: str) -> str:
    if category == "staff_application":
        questions = "\n".join(
            f"**`{index}.` {question}**"
            for index, question in enumerate(STAFF_APPLICATION_QUESTIONS, 1)
        )
        return (
            "## 🎫 Staff Application\n"
            f"{questions}\n\n"
            "**Please answer all questions** __honestly and with as much detail as possible.__\n"
            "**Applications are reviewed based on __maturity, activity, communication, "
            "judgement, and overall suitability__ for the staff team.**\n"
            "**__Lying or providing false information may result in your application "
            "being denied.__**"
        )
    return TICKET_CATEGORY_MESSAGES.get(
        category,
        TICKET_CATEGORY_MESSAGES["other"],
    )


TICKET_RATING_LABELS = {
    1: ("⭐", "Very bad"),
    2: ("⭐⭐", "Bad"),
    3: ("⭐⭐⭐", "Okay"),
    4: ("⭐⭐⭐⭐", "Good"),
    5: ("⭐⭐⭐⭐⭐", "Excellent"),
}


def is_staff(member: discord.abc.User | discord.Member | None, config: Config) -> bool:
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
        return True
    if config.staff_role_id and any(role.id == config.staff_role_id for role in member.roles):
        return True
    return False


REPORT_STATUS = {
    "new": ("New", 0x00F0FF, "🆕"),
    "in_progress": ("In Progress", 0xFFE03B, "🔧"),
    "unfinished": ("Unfinished", 0xFFA63B, "⏸️"),
    "resolved": ("Resolved", 0x4ADE80, "✅"),
    "rejected": ("Rejected", 0xFF3B3B, "❌"),
}

OPEN_REPORT_STATUSES = ("new", "in_progress", "unfinished")
ARCHIVED_REPORT_STATUSES = ("resolved",)


def report_label(report: dict[str, Any]) -> str:
    number = report.get("report_number")
    if number is not None:
        return f"#{number}"
    return f"#{str(report.get('id', ''))[:8]}"


def report_status(report: dict[str, Any]) -> tuple[str, int, str]:
    return REPORT_STATUS.get(str(report.get("status", "new")), ("Unknown", theme.MUTED, "⚪"))


def report_embed(report: dict[str, Any], config: Config | None = None) -> discord.Embed:
    label, color, emoji = report_status(report)
    reporter = str(report.get("reporter_mc_name") or "Unknown")
    if report.get("reporter_discord_id"):
        reporter = f"<@{report['reporter_discord_id']}> ({reporter})"

    handler = report.get("claimed_by")
    handler_name = str(report.get("handler_name") or "").strip()
    if handler:
        handled = f"<@{handler}>"
        if handler_name:
            handled += f" ({handler_name})"
    else:
        handled = handler_name or "—"

    e = theme.embed(
        title=f"🚨 Report {report_label(report)} • {report.get('target_name', '—')}",
        description=f"> {str(report.get('reason', '—'))[:1000]}",
        color=color,
        config=config,
    )
    e.add_field(name="Reported player", value=f"**{report.get('target_name', '—')}**", inline=True)
    e.add_field(name="Reported by", value=reporter, inline=True)
    e.add_field(name="Status", value=f"{emoji} **{label}**", inline=True)
    e.add_field(name="Handled by", value=handled, inline=True)
    e.add_field(
        name="Source",
        value="Minecraft" if report.get("source") == "minecraft" else "Discord",
        inline=True,
    )
    e.add_field(name="Server", value=str(report.get("server") or "—"), inline=True)
    e.add_field(
        name="Has clip",
        value="✅ Yes" if report.get("has_clip") else "❌ No",
        inline=True,
    )
    e.add_field(
        name="Wants voice chat",
        value="✅ Yes" if report.get("wants_voice") else "❌ No",
        inline=True,
    )
    e.add_field(name="Opened", value=theme.ts_relative(_dt(report.get("created_at"))), inline=True)
    if report.get("resolution"):
        e.add_field(name="Resolution", value=str(report["resolution"])[:1000], inline=False)
    e.set_footer(text=f"{theme.footer(config)} • ID {report.get('id', '')}")
    return e


def report_actions_view(report: dict[str, Any]) -> discord.ui.View:
    status = str(report.get("status", "new"))
    view = discord.ui.View(timeout=None)
    view.add_item(
        discord.ui.Button(
            label="In Progress",
            emoji="🔧",
            style=discord.ButtonStyle.primary,
            custom_id=f"report:set:{report['id']}:in_progress",
            disabled=status == "in_progress",
            row=0,
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Unfinished",
            emoji="⏸️",
            style=discord.ButtonStyle.secondary,
            custom_id=f"report:set:{report['id']}:unfinished",
            disabled=status == "unfinished",
            row=0,
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Resolved",
            emoji="✅",
            style=discord.ButtonStyle.success,
            custom_id=f"report:set:{report['id']}:resolved",
            disabled=status == "resolved",
            row=0,
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Rejected",
            emoji="❌",
            style=discord.ButtonStyle.danger,
            custom_id=f"report:set:{report['id']}:rejected",
            row=0,
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Chat",
            emoji="💬",
            style=discord.ButtonStyle.secondary,
            custom_id=f"report:chat:{report['id']}",
            disabled=status not in OPEN_REPORT_STATUSES or not report.get("reporter_discord_id"),
            row=1,
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Refresh",
            emoji="🔄",
            style=discord.ButtonStyle.secondary,
            custom_id=f"report:refresh:{report['id']}",
            row=1,
        )
    )
    return view


def report_panel_embed(config: Config) -> discord.Embed:
    return theme.embed(
        title="🚨 Report a player",
        description=(
            "Click **Create a report** below to report a player.\n\n"
            "• Pick an online player from the list, or type a name for an offline player\n"
            "• Describe what happened and answer two short questions\n"
            "• You can have **only one open report** at a time\n\n"
            "Reports are visible only to you and the **RIFTED FFA** staff team. "
            "Abusing the report system can lead to a punishment."
        ),
        color=theme.DANGER,
        config=config,
    )


def report_panel_view() -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(
        discord.ui.Button(
            label="Create a report",
            emoji="🚨",
            style=discord.ButtonStyle.danger,
            custom_id="report:panel:create",
        )
    )
    view.add_item(
        discord.ui.Button(
            label="My open report",
            emoji="📋",
            style=discord.ButtonStyle.secondary,
            custom_id="report:panel:mine",
        )
    )
    return view


def ticket_panel_embed(config: Config) -> discord.Embed:
    lines = [
        "Need help from the **RIFTED FFA** team?",
        "",
        "Pick a category below and fill in the short form. "
        "A private channel will be created where only you and the staff team can talk.",
        "",
    ]
    for _key in TICKET_PANEL_KEYS:
        label, emoji, description = TICKET_CATEGORIES[_key]
        lines.append(f"{emoji} **{label}** — {description}")
    lines.append("")
    lines.append("Please do not open a ticket for something that belongs in another category.")
    return theme.embed(
        title="🎫 Support Tickets",
        description="\n".join(lines),
        color=theme.PURPLE,
        config=config,
    )


def ticket_panel_view() -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    styles = {
        "general": discord.ButtonStyle.primary,
        "player": discord.ButtonStyle.danger,
        "staff_application": discord.ButtonStyle.success,
    }
    for index, key in enumerate(TICKET_PANEL_KEYS):
        label, emoji, _description = TICKET_CATEGORIES[key]
        view.add_item(
            discord.ui.Button(
                label=label,
                emoji=emoji,
                style=styles.get(key, discord.ButtonStyle.secondary),
                custom_id=f"ticket:open:{key}",
                row=index // 4,
            )
        )
    return view


def ticket_embed(ticket: dict[str, Any], config: Config) -> discord.Embed:
    category = TICKET_CATEGORIES.get(str(ticket.get("category")), ("Other", "📩", ""))
    status = str(ticket.get("status", "open"))
    color = theme.SUCCESS if status == "open" else theme.PURPLE_LIGHT
    e = theme.embed(
        title=f"🎫 Ticket #{ticket.get('ticket_number', '—')} • {category[0]}",
        description=str(ticket.get("description") or "—")[:4000],
        color=color,
        config=config,
    )
    e.add_field(name="Subject", value=str(ticket.get("subject") or "—"), inline=False)
    e.add_field(name="Opened by", value=f"<@{ticket.get('user_id')}>", inline=True)
    e.add_field(name="Claimed by", value=f"<@{ticket['claimed_by']}>" if ticket.get("claimed_by") else "—", inline=True)
    e.add_field(name="Created", value=theme.ts(_dt(ticket.get("created_at"))), inline=True)
    e.set_footer(text=f"{theme.footer(config)} • {status.title()}")
    return e


def ticket_actions_view(ticket: dict[str, Any]) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(
        discord.ui.Button(
            label="Claim",
            emoji="🛡️",
            style=discord.ButtonStyle.primary,
            custom_id=f"ticket:claim:{ticket['id']}",
            disabled=str(ticket.get("status")) != "open",
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Add Member",
            emoji="➕",
            style=discord.ButtonStyle.secondary,
            custom_id=f"ticket:add:{ticket['id']}",
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Close",
            emoji="🔒",
            style=discord.ButtonStyle.danger,
            custom_id=f"ticket:close:{ticket['id']}",
        )
    )
    return view


def ticket_close_request_embed(ticket: dict[str, Any], config: Config) -> discord.Embed:
    number = ticket.get("ticket_number", "—")
    return theme.info(
        f"<@{ticket.get('user_id')}>, the staff team believes ticket **#{number}** can be closed.\n\n"
        "If everything is resolved, please close it with `/ticket close` or the button below.",
        title="Close requested",
        config=config,
    )


def ticket_close_request_view(ticket: dict[str, Any]) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(
        discord.ui.Button(
            label="Close ticket",
            style=discord.ButtonStyle.danger,
            custom_id=f"ticket:close:{ticket['id']}",
        )
    )
    return view


def ticket_rating_embed(ticket: dict[str, Any], config: Config) -> discord.Embed:
    number = ticket.get("ticket_number", "—")
    return theme.embed(
        title="⭐ How was your ticket experience?",
        description=(
            f"Your ticket **#{number}** has been closed.\n\n"
            "Please rate how the staff team handled it. Your rating helps us improve.\n"
            "Click one of the buttons below — you can only rate each ticket once."
        ),
        color=theme.PURPLE,
        config=config,
    )


class TicketRatingView(discord.ui.View):
    def __init__(self, ticket_id: str):
        super().__init__(timeout=None)
        for value in range(1, 6):
            _stars, label = TICKET_RATING_LABELS[value]
            button = discord.ui.Button(
                label=f"{value} • {label}",
                emoji="⭐",
                style=discord.ButtonStyle.secondary,
                custom_id=f"ticket:rate:{ticket_id}:{value}",
                row=0,
            )
            self.add_item(button)


def ticket_rating_thanks(config: Config, rating: int) -> discord.Embed:
    stars, label = TICKET_RATING_LABELS[rating]
    return theme.success(
        f"You rated this ticket **{stars} ({label})**. Thank you for the feedback!",
        title="Thanks for your rating",
        config=config,
    )


def poll_bar(yes: int, no: int, size: int = 10) -> str:
    total = yes + no
    if total <= 0:
        return "⬜" * size
    green = round(size * yes / total)
    green = max(0, min(size, green))
    return "🟩" * green + "🟥" * (size - green)


def _poll_counts(poll: dict[str, Any], state: dict[str, Any] | None = None) -> tuple[int, int]:
    if state is not None:
        return int(state.get("yes") or 0), int(state.get("no") or 0)
    return int(poll.get("yes_count") or 0), int(poll.get("no_count") or 0)


def _poll_result(yes: int, no: int) -> tuple[str, int]:
    if yes + no == 0:
        return "Nobody voted.", theme.MUTED
    if yes > no:
        return "✅ YES won", theme.SUCCESS
    if no > yes:
        return "❌ NO won", theme.DANGER
    return "🤝 Tie", theme.WARNING


def poll_embed(
    poll: dict[str, Any],
    *,
    state: dict[str, Any] | None = None,
    config: Config | None = None,
) -> discord.Embed:
    number = poll.get("poll_number") or str(poll.get("id", ""))[:8]
    question = str(poll.get("question") or "—")
    status = str(poll.get("status") or "active")
    yes, no = _poll_counts(poll, state)
    total = yes + no
    yes_percent = round(100 * yes / total) if total else 0
    no_percent = round(100 * no / total) if total else 0

    if status == "cancelled":
        e = theme.embed(
            title=f"🚫 Poll #{number} cancelled",
            description=f"**{question}**",
            color=theme.MUTED,
            config=config,
        )
        e.add_field(name="Started by", value=str(poll.get("created_by") or "—"), inline=True)
        e.add_field(name="Cancelled", value=theme.ts_relative(_dt(poll.get("ended_at"))), inline=True)
        e.set_footer(text=f"{theme.footer(config)} • ID {poll.get('id', '')}")
        return e

    if status == "ended":
        result, color = _poll_result(yes, no)
        e = theme.embed(
            title=f"📊 Poll #{number} • Results",
            description=f"**{question}**\n\n{poll_bar(yes, no)}",
            color=color,
            config=config,
        )
        e.add_field(name="Result", value=result, inline=False)
        e.add_field(name="✅ Yes", value=f"**{yes}** ({yes_percent}%)", inline=True)
        e.add_field(name="❌ No", value=f"**{no}** ({no_percent}%)", inline=True)
        e.add_field(name="Voted", value=f"**{total}**", inline=True)
        e.add_field(name="Started by", value=str(poll.get("created_by") or "—"), inline=True)
        e.add_field(name="Ended", value=theme.ts_relative(_dt(poll.get("ended_at"))), inline=True)
        e.set_footer(text=f"{theme.footer(config)} • ID {poll.get('id', '')}")
        return e

    live = bool(poll.get("live_results", True))
    e = theme.embed(
        title=f"📊 Poll #{number}",
        description=f"**{question}**",
        color=theme.PURPLE,
        config=config,
    )
    e.add_field(name="Started by", value=str(poll.get("created_by") or "—"), inline=True)
    e.add_field(name="Duration", value=_duration_text(int(poll.get("duration_seconds") or 0)), inline=True)
    e.add_field(name="Ends", value=theme.ts_relative(_dt(poll.get("ends_at"))), inline=True)
    if live:
        e.add_field(name="Live results", value=poll_bar(yes, no), inline=False)
        e.add_field(name="✅ Yes", value=f"**{yes}** ({yes_percent}%)", inline=True)
        e.add_field(name="❌ No", value=f"**{no}** ({no_percent}%)", inline=True)
        e.add_field(name="Voted", value=f"**{total}**", inline=True)
    else:
        e.add_field(
            name="Live results",
            value="Results are hidden until the poll ends.",
            inline=False,
        )
    e.set_footer(text=f"{theme.footer(config)} • ID {poll.get('id', '')}")
    return e


class PollVoteView(discord.ui.View):
    def __init__(self, poll_id: str, *, on_vote=None, active: bool = True):
        super().__init__(timeout=None)
        self.poll_id = poll_id
        self.on_vote = on_vote
        self.yes.custom_id = f"poll:vote:{poll_id}:yes"
        self.no.custom_id = f"poll:vote:{poll_id}:no"
        self.yes.disabled = not active
        self.no.disabled = not active

    async def _vote(self, interaction: discord.Interaction, vote: bool) -> None:
        if self.on_vote is None:
            await interaction.response.send_message(
                embed=theme.error("Voting is not available right now.", config=None),
                ephemeral=True,
            )
            return
        await self.on_vote(interaction, self.poll_id, vote)

    @discord.ui.button(
        label="Yes",
        emoji="✅",
        style=discord.ButtonStyle.success,
        custom_id="poll:vote:placeholder:yes",
    )
    async def yes(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await self._vote(interaction, True)

    @discord.ui.button(
        label="No",
        emoji="❌",
        style=discord.ButtonStyle.danger,
        custom_id="poll:vote:placeholder:no",
    )
    async def no(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await self._vote(interaction, False)


def poll_view(poll: dict[str, Any], *, on_vote=None) -> PollVoteView:
    active = str(poll.get("status")) == "active" and bool(poll.get("active", True))
    return PollVoteView(poll["id"], on_vote=on_vote, active=active)


def poll_result_embed(
    poll: dict[str, Any],
    *,
    state: dict[str, Any] | None = None,
    config: Config | None = None,
) -> discord.Embed:
    number = poll.get("poll_number") or str(poll.get("id", ""))[:8]
    question = str(poll.get("question") or "—")
    yes, no = _poll_counts(poll, state)
    total = yes + no
    yes_percent = round(100 * yes / total) if total else 0
    no_percent = round(100 * no / total) if total else 0
    result, color = _poll_result(yes, no)

    e = theme.embed(
        title=f"📊 Poll results • #{number}",
        description=f"**{question}**\n\n{poll_bar(yes, no)}",
        color=color,
        config=config,
    )
    e.add_field(name="Result", value=result, inline=False)
    e.add_field(name="✅ Yes", value=f"**{yes}** ({yes_percent}%)", inline=True)
    e.add_field(name="❌ No", value=f"**{no}** ({no_percent}%)", inline=True)
    e.add_field(name="Voted", value=f"**{total}**", inline=True)
    e.add_field(name="Started by", value=str(poll.get("created_by") or "—"), inline=True)
    e.set_footer(text=f"{theme.footer(config)} • ID {poll.get('id', '')}")
    return e


def poll_history_embed(polls: list[dict[str, Any]], config: Config | None = None) -> discord.Embed:
    lines: list[str] = []
    for poll in polls:
        number = poll.get("poll_number") or str(poll.get("id", ""))[:8]
        question = str(poll.get("question") or "—").replace("\n", " ")
        if len(question) > 80:
            question = question[:79] + "…"
        yes = int(poll.get("yes_count") or 0)
        no = int(poll.get("no_count") or 0)
        total = yes + no
        if str(poll.get("status")) == "cancelled":
            result = "🚫 cancelled"
        else:
            result = _poll_result(yes, no)[0]
        percent = f"{round(100 * yes / total)}% / {round(100 * no / total)}%" if total else "0% / 0%"
        lines.append(
            f"**#{number}** {question}\n"
            f"✅ {yes} • ❌ {no} • {percent} • {result}"
        )
    if not lines:
        lines.append("No polls yet.")
    return theme.embed(
        title="📚 Poll history",
        description="\n\n".join(lines)[:4000],
        color=theme.PURPLE,
        config=config,
    )


def giveaway_embed(
    *,
    prize: str,
    host: str,
    finalists: list[str],
    winner: str,
    config: Config | None = None,
) -> discord.Embed:
    e = theme.embed(
        title=f"🎉 Giveaway • {prize}",
        description=f"🏆 **Winner: {winner}**",
        color=theme.WARNING,
        config=config,
    )
    if finalists:
        e.add_field(
            name="Finalists",
            value="\n".join(f"**{index}.** {name}" for index, name in enumerate(finalists, 1))[:1024],
            inline=False,
        )
    e.add_field(name="Started by", value=host or "—", inline=True)
    return e


def _duration_text(seconds: int) -> str:
    if seconds <= 0:
        return "—"
    minutes, secs = divmod(seconds, 60)
    if minutes and secs:
        return f"{minutes}m {secs}s"
    if minutes:
        return f"{minutes}m"
    return f"{secs}s"


def _dt(value: Any):
    if not value:
        return None
    if isinstance(value, str):
        from datetime import datetime

        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return value


class Paginator(discord.ui.View):
    def __init__(self, pages: list[discord.Embed], *, author_id: int, timeout: float = 180):
        super().__init__(timeout=timeout)
        self.pages = pages
        self.index = 0
        self.author_id = author_id
        self._sync()

    def _sync(self) -> None:
        self.previous.disabled = self.index <= 0
        self.next.disabled = self.index >= len(self.pages) - 1
        self.counter.label = f"{self.index + 1}/{len(self.pages)}"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=theme.warning("This paginator belongs to someone else.", config=None),
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Previous", emoji="◀️", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction: discord.Interaction, _button: discord.ui.Button):
        self.index = max(0, self.index - 1)
        self._sync()
        await interaction.response.edit_message(embed=self.pages[self.index], view=self)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.primary, disabled=True)
    async def counter(self, interaction: discord.Interaction, _button: discord.ui.Button):
        pass

    @discord.ui.button(label="Next", emoji="▶️", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, _button: discord.ui.Button):
        self.index = min(len(self.pages) - 1, self.index + 1)
        self._sync()
        await interaction.response.edit_message(embed=self.pages[self.index], view=self)
