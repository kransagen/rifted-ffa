from __future__ import annotations

import asyncio
import hmac
import logging
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import discord
from aiohttp import web

from . import ui
from .config import Config
from .minecraft import is_valid_username, normalize_uuid
from .services.linking import LinkError
from .services.polls import PollError, parse_duration
from .services.punishments import PunishmentError
from .services.punishments import parse_duration as parse_punishment_duration
from .services.reports import ReportError
from .services.stats import current_week_start

if TYPE_CHECKING:
    from .bot import RiftedBot

log = logging.getLogger(__name__)

AUTH_MAX_FAILURES = 10
AUTH_WINDOW_SECONDS = 60.0
AUTH_BLOCK_SECONDS = 60.0


def _json(data: dict[str, Any], status: int = 200) -> web.Response:
    return web.json_response(data, status=status)


def _error(message: str, status: int = 400) -> web.Response:
    return _json({"ok": False, "message": message}, status=status)


class ApiServer:
    """HTTP bridge used by the RIFTED FFA Paper plugin."""

    def __init__(self, bot: RiftedBot):
        self.bot = bot
        self.config: Config = bot.config
        self.runner: web.AppRunner | None = None
        self.site: web.TCPSite | None = None
        self.started_at = time.time()
        self._tasks: set[asyncio.Task] = set()
        self._auth_failures: dict[str, list[float]] = {}
        self._auth_blocked: dict[str, float] = {}

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def start(self) -> None:
        app = web.Application(middlewares=[self._auth_middleware])
        app.router.add_get("/health", self.health)
        app.router.add_post("/api/plugin/link", self.plugin_link)
        app.router.add_get("/api/plugin/link/{uuid}", self.plugin_link_status)
        app.router.add_post("/api/plugin/reports", self.plugin_report)
        app.router.add_get(
            "/api/plugin/reports/open/{uuid}", self.plugin_open_report
        )
        app.router.add_post("/api/plugin/staffchat", self.plugin_staffchat)
        app.router.add_post("/api/plugin/giveaway", self.plugin_giveaway)
        app.router.add_get("/api/plugin/polls/active", self.plugin_poll_active)
        app.router.add_get("/api/plugin/polls/history", self.plugin_poll_history)
        app.router.add_post("/api/plugin/polls", self.plugin_poll_create)
        app.router.add_get("/api/plugin/polls/{poll_id}", self.plugin_poll_get)
        app.router.add_post("/api/plugin/polls/{poll_id}/vote", self.plugin_poll_vote)
        app.router.add_post("/api/plugin/polls/{poll_id}/stop", self.plugin_poll_stop)
        app.router.add_post(
            "/api/plugin/polls/{poll_id}/cancel", self.plugin_poll_cancel
        )
        app.router.add_get(
            "/api/plugin/punishments/active", self.plugin_punishments_active
        )
        app.router.add_post("/api/plugin/punishments", self.plugin_punishment_create)
        app.router.add_post(
            "/api/plugin/punishments/lift", self.plugin_punishment_lift
        )
        app.router.add_post("/api/plugin/stats", self.plugin_stats_record)
        app.router.add_get("/api/plugin/stats", self.plugin_stats_get)
        app.router.add_get("/api/plugin/stats/top", self.plugin_stats_top)
        app.router.add_post("/api/plugin/playtime", self.plugin_playtime)
        app.router.add_post("/api/plugin/audit", self.plugin_audit)
        app.router.add_post("/api/plugin/commands", self.plugin_commands)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, self.config.api_host, self.config.api_port)
        await self.site.start()
        log.info("Plugin API listening on %s:%s", self.config.api_host, self.config.api_port)

    async def stop(self) -> None:
        if self.runner:
            await self.runner.cleanup()
            self.runner = None

    @web.middleware
    async def _auth_middleware(self, request: web.Request, handler):
        if not request.path.startswith("/api/plugin/"):
            return await handler(request)

        supplied = request.headers.get("X-API-Key", "")
        if not supplied:
            auth = request.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                supplied = auth[7:]

        remote = request.remote or "unknown"

        # A valid key always works and clears any earlier failures, so a client
        # that recovers its configuration is not locked out.
        if supplied and hmac.compare_digest(supplied, self.config.api_key):
            self._auth_failures.pop(remote, None)
            self._auth_blocked.pop(remote, None)
            return await handler(request)

        now = time.monotonic()
        blocked_until = self._auth_blocked.get(remote, 0.0)
        if blocked_until > now:
            return _error("Too many invalid API keys. Try again later.", 429)
        if blocked_until:
            self._auth_blocked.pop(remote, None)

        failures = self._auth_failures.setdefault(remote, [])
        failures[:] = [stamp for stamp in failures if now - stamp < AUTH_WINDOW_SECONDS]
        if len(failures) >= AUTH_MAX_FAILURES:
            self._auth_blocked[remote] = now + AUTH_BLOCK_SECONDS
            failures.clear()
            log.warning(
                "Blocking plugin API requests from %s for %ss after repeated bad keys",
                remote,
                int(AUTH_BLOCK_SECONDS),
            )
            return _error("Too many invalid API keys. Try again later.", 429)

        failures.append(now)
        log.warning("Rejected plugin API request from %s to %s", remote, request.path)
        return _error("Invalid API key.", 401)

    async def health(self, _request: web.Request) -> web.Response:
        bot = self.bot
        return _json(
            {
                "ok": True,
                "service": "rifted-ffa-bot",
                "version": bot.version,
                "uptime_seconds": int(time.time() - self.started_at),
                "discord_ready": bot.is_ready(),
                "latency_ms": round(bot.latency * 1000, 1) if bot.is_ready() else None,
                "guild": bot.guilds[0].name if bot.guilds else None,
            }
        )

    async def plugin_link(self, request: web.Request) -> web.Response:
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")

        code = str(data.get("code", "")).strip()
        name = str(data.get("name", "")).strip()
        raw_uuid = str(data.get("uuid", "")).strip()
        if not code or not name or not raw_uuid:
            return _error("code, name and uuid are required.")
        if not is_valid_username(name):
            return _error("Invalid Minecraft username.")
        try:
            player_uuid = normalize_uuid(raw_uuid)
        except ValueError:
            return _error("Invalid Minecraft UUID.")

        try:
            linked = await self.bot.linking.confirm(code, player_uuid, name)
        except LinkError as exc:
            return _error(str(exc), 400)
        except Exception:
            log.exception("Link confirmation failed")
            return _error("Internal error while linking. Ask staff to check the bot logs.", 500)

        discord_id = int(linked["discord_id"])
        try:
            await asyncio.wait_for(self.bot.wait_until_ready(), timeout=5)
        except TimeoutError:
            pass
        member = await self._get_member(discord_id)
        if member is not None:
            self._spawn(self._apply_link_roles(member, linked))
            message = (
                f"Linked! Your Minecraft account **{linked['minecraft_name']}** is now connected "
                "to Discord. You can close this window."
            )
        else:
            message = (
                f"Linked **{linked['minecraft_name']}** to Discord, but you are not in the "
                "Discord server right now. Join the server to receive your roles."
            )

        log.info("Linked %s (%s) to Discord %s", name, player_uuid, discord_id)
        return _json({"ok": True, "message": message, "minecraft_name": linked["minecraft_name"]})

    async def plugin_link_status(self, request: web.Request) -> web.Response:
        try:
            player_uuid = normalize_uuid(request.match_info["uuid"])
        except ValueError:
            return _error("Invalid Minecraft UUID.")
        linked = await self.bot.linking.get_link_by_uuid(player_uuid)
        if not linked:
            return _json({"ok": True, "linked": False})
        return _json(
            {
                "ok": True,
                "linked": True,
                "minecraft_name": linked["minecraft_name"],
                "linked_at": linked.get("created_at"),
            }
        )

    async def plugin_open_report(self, request: web.Request) -> web.Response:
        try:
            player_uuid = normalize_uuid(request.match_info["uuid"])
        except ValueError:
            return _error("Invalid Minecraft UUID.")

        linked = None
        try:
            linked = await self.bot.linking.get_link_by_uuid(player_uuid)
        except Exception:
            log.debug("Could not resolve reporter link", exc_info=True)

        discord_id = None
        if linked:
            try:
                discord_id = int(linked["discord_id"])
            except (KeyError, TypeError, ValueError):
                log.debug("Linked Discord id for %s is invalid", player_uuid)

        try:
            open_report = await self.bot.reports.get_open_for_reporter(
                discord_id=discord_id,
                uuid=player_uuid,
            )
        except Exception:
            log.exception("Could not check open reports for %s", player_uuid)
            return _error("Could not check open reports. Please try again later.", 500)
        if not open_report:
            return _json({"ok": True})

        status_label = ui.report_status(open_report)[0]
        return _json(
            {
                "ok": False,
                "report_number": open_report.get("report_number"),
                "message": (
                    f"You already have an open report {ui.report_label(open_report)} "
                    f"({status_label}). Wait for the staff team to resolve it first."
                ),
            }
        )

    async def plugin_report(self, request: web.Request) -> web.Response:
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")

        reporter = data.get("reporter") or {}
        if not isinstance(reporter, dict):
            return _error("reporter must be an object.")
        reporter_name = str(reporter.get("name", "")).strip()
        reporter_uuid_raw = str(reporter.get("uuid", "")).strip()
        target = str(data.get("target", "")).strip()
        reason = str(data.get("reason", "")).strip()
        server = str(data.get("server", "")).strip() or self.config.mc_address
        has_clip = data.get("has_clip") is True
        wants_voice = data.get("wants_voice") is True

        if not reporter_name or not is_valid_username(reporter_name):
            return _error("Invalid reporter name.")
        if not target or len(target) > 32:
            return _error("Invalid target name.")
        if target.lower() == reporter_name.lower():
            return _error("You cannot report yourself.")
        if len(reason) < 3:
            return _error("Reason is too short.")
        try:
            reporter_uuid = normalize_uuid(reporter_uuid_raw) if reporter_uuid_raw else None
        except ValueError:
            reporter_uuid = None

        reporter_discord_id = None
        if reporter_uuid:
            try:
                linked = await self.bot.linking.get_link_by_uuid(reporter_uuid)
                if linked:
                    reporter_discord_id = int(linked["discord_id"])
            except Exception:
                log.debug("Could not resolve reporter link", exc_info=True)

        try:
            report = await self.bot.reports.create(
                target_name=target,
                reason=reason,
                reporter_mc_name=reporter_name,
                reporter_mc_uuid=reporter_uuid,
                reporter_discord_id=reporter_discord_id,
                server=server,
                source="minecraft",
                has_clip=has_clip,
                wants_voice=wants_voice,
            )
        except ReportError as exc:
            return _error(str(exc), 429 if exc.retry_after else 400)
        except Exception:
            log.exception("Could not create report from plugin")
            return _error("The report could not be saved. Please try again later.", 500)

        label = ui.report_label(report)
        return _json(
            {
                "ok": True,
                "id": label,
                "uuid": report["id"],
                "message": f"Report {label} sent to the staff team. Thank you!",
            }
        )

    async def plugin_staffchat(self, request: web.Request) -> web.Response:
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")

        name = str(data.get("name", "")).strip()
        raw_uuid = str(data.get("uuid", "")).strip()
        message = str(data.get("message", "")).strip()
        server = str(data.get("server", "")).strip() or self.config.mc_address

        if not is_valid_username(name):
            return _error("Invalid player name.")
        if not message:
            return _error("Message is empty.")
        if len(message) > 1500:
            return _error("Message is too long (max 1500 characters).")
        player_uuid = None
        if raw_uuid:
            try:
                player_uuid = normalize_uuid(raw_uuid)
            except ValueError:
                return _error("Invalid Minecraft UUID.")

        try:
            posted = await self.bot.staffchat.send_from_game(
                name=name,
                uuid=player_uuid,
                message=message,
                server=server,
            )
        except Exception:
            log.exception("Could not post a staff chat message")
            return _error("The staff chat message could not be posted.", 500)
        return _json({"ok": True, "posted": posted})

    async def plugin_giveaway(self, request: web.Request) -> web.Response:
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")

        prize = str(data.get("prize", "")).strip()
        host = str(data.get("host", "")).strip()
        winner = str(data.get("winner", "")).strip()
        raw_finalists = data.get("finalists") or []
        if not prize or len(prize) > 200:
            return _error("Invalid prize.")
        if not host or len(host) > 32:
            return _error("Invalid host name.")
        if not winner or len(winner) > 32:
            return _error("Invalid winner name.")
        if not isinstance(raw_finalists, list):
            return _error("finalists must be a list of names.")
        finalists = [str(name).strip()[:32] for name in raw_finalists if str(name).strip()]
        if len(finalists) > 20:
            return _error("Too many finalists.")

        try:
            posted = await self.bot.events.post_giveaway(
                prize=prize,
                host=host,
                finalists=finalists,
                winner=winner,
            )
        except Exception:
            log.exception("Could not post a giveaway result")
            return _error("The giveaway result could not be posted.", 500)
        return _json({"ok": True, "posted": posted})

    async def _voter_key(
        self, player_uuid: str | None, discord_id: int | str | None = None
    ) -> str | None:
        if discord_id:
            return f"discord:{discord_id}"
        if not player_uuid:
            return None
        try:
            linked = await self.bot.linking.get_link_by_uuid(player_uuid)
        except Exception:
            linked = None
        if linked:
            return f"discord:{linked['discord_id']}"
        return f"mc:{player_uuid}"

    async def plugin_poll_active(self, request: web.Request) -> web.Response:
        voter_key = None
        raw_uuid = request.query.get("uuid")
        if raw_uuid:
            try:
                player_uuid = normalize_uuid(raw_uuid)
            except ValueError:
                return _error("Invalid Minecraft UUID.")
            voter_key = await self._voter_key(player_uuid)

        try:
            poll = await self.bot.polls.get_active()
            if not poll:
                return _json({"ok": True, "active": False})
            state = await self.bot.polls.state(poll, voter_key=voter_key)
        except Exception:
            log.exception("Could not read the active poll")
            return _error("Could not read the active poll.", 500)
        return _json({"ok": True, "active": True, "poll": state})

    async def plugin_poll_get(self, request: web.Request) -> web.Response:
        poll_id = str(request.match_info["poll_id"]).strip()
        try:
            poll = await self.bot.polls.get(poll_id)
            if not poll:
                return _error("Poll not found.", 404)
            if poll.get("active") and poll.get("status") == "active":
                state = await self.bot.polls.state(poll)
                if state["seconds_left"] <= 0:
                    finished = await self.bot.polls.finish(poll_id, status="ended")
                    if finished:
                        poll = finished
            state = await self.bot.polls.state(poll)
        except Exception:
            log.exception("Could not read poll %s", poll_id)
            return _error("Could not read the poll.", 500)
        return _json({"ok": True, "poll": state})

    async def plugin_poll_create(self, request: web.Request) -> web.Response:
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")

        question = str(data.get("question", "")).strip()
        creator = data.get("creator") or {}
        if not isinstance(creator, dict):
            return _error("creator must be an object.")
        creator_name = str(creator.get("name", "")).strip()
        creator_uuid_raw = str(creator.get("uuid", "")).strip()
        if not is_valid_username(creator_name):
            return _error("Invalid creator name.")
        creator_uuid = None
        if creator_uuid_raw:
            try:
                creator_uuid = normalize_uuid(creator_uuid_raw)
            except ValueError:
                return _error("Invalid creator UUID.")

        raw_duration = data.get("duration", self.config.poll_default_seconds)
        try:
            if isinstance(raw_duration, str):
                duration = parse_duration(
                    raw_duration,
                    default=self.config.poll_default_seconds,
                    maximum=self.config.poll_max_seconds,
                )
            else:
                duration = int(raw_duration)
        except (TypeError, ValueError) as exc:
            return _error(str(exc))
        except PollError as exc:
            return _error(str(exc))
        if duration < 5 or duration > self.config.poll_max_seconds:
            return _error("Invalid poll duration.")

        try:
            poll = await self.bot.polls.create(
                question=question,
                duration_seconds=duration,
                created_by=creator_name,
                created_by_uuid=creator_uuid,
                source="minecraft",
                live_results=bool(data.get("live_results", True)),
            )
            state = await self.bot.polls.state(poll)
        except PollError as exc:
            return _error(str(exc), 409)
        except Exception:
            log.exception("Could not create a poll from the plugin")
            return _error("The poll could not be started.", 500)
        return _json(
            {
                "ok": True,
                "poll": state,
                "id": str(state.get("id", "")),
                "message": f"Poll #{state.get('number')} started.",
            }
        )

    async def plugin_poll_vote(self, request: web.Request) -> web.Response:
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")

        poll_id = str(request.match_info["poll_id"]).strip()
        voter = data.get("voter") or {}
        if not isinstance(voter, dict):
            return _error("voter must be an object.")
        voter_name = str(voter.get("name", "")).strip()
        voter_uuid_raw = str(voter.get("uuid", "")).strip()
        vote = data.get("vote")
        if not is_valid_username(voter_name):
            return _error("Invalid voter name.")
        if not isinstance(vote, bool):
            return _error("vote must be true or false.")
        voter_uuid = None
        if voter_uuid_raw:
            try:
                voter_uuid = normalize_uuid(voter_uuid_raw)
            except ValueError:
                return _error("Invalid voter UUID.")
        voter_key = await self._voter_key(voter_uuid)
        if not voter_key:
            return _error("voter uuid is required.")

        try:
            state = await self.bot.polls.vote(
                poll_id,
                voter_key=voter_key,
                voter_name=voter_name,
                source="minecraft",
                vote=vote,
            )
        except PollError as exc:
            return _error(str(exc), 409)
        except Exception:
            log.exception("Could not store a Minecraft poll vote")
            return _error("The vote could not be saved.", 500)
        return _json({"ok": True, "poll": state, "my_vote": state.get("my_vote")})

    async def plugin_poll_stop(self, request: web.Request) -> web.Response:
        return await self._finish_poll(request, status="ended")

    async def plugin_poll_cancel(self, request: web.Request) -> web.Response:
        return await self._finish_poll(request, status="cancelled")

    async def _finish_poll(self, request: web.Request, *, status: str) -> web.Response:
        poll_id = str(request.match_info["poll_id"]).strip()
        try:
            poll = await self.bot.polls.finish(poll_id, status=status)
            if not poll:
                return _error("No running poll with that id.", 404)
            state = await self.bot.polls.state(poll)
        except Exception:
            log.exception("Could not finish poll %s", poll_id)
            return _error("The poll could not be finished.", 500)
        return _json({"ok": True, "poll": state})

    async def plugin_poll_history(self, request: web.Request) -> web.Response:
        raw_limit = request.query.get("limit", str(self.config.poll_history_size))
        try:
            limit = int(raw_limit)
        except ValueError:
            limit = self.config.poll_history_size
        try:
            polls = await self.bot.polls.history(limit)
            states = [await self.bot.polls.state(poll) for poll in polls]
        except Exception:
            log.exception("Could not read poll history")
            return _error("Could not read the poll history.", 500)
        return _json({"ok": True, "polls": states})

    async def plugin_punishments_active(self, request: web.Request) -> web.Response:
        try:
            mutes = await self.bot.punishments.active_mutes()
            bans = await self.bot.punishments.active(type="ban")
        except Exception:
            log.exception("Could not read active punishments")
            return _error("Could not read active punishments.", 500)
        return _json(
            {
                "ok": True,
                "mutes": mutes,
                "bans": [
                    {
                        "name": row.get("target_mc_name"),
                        "uuid": row.get("target_mc_uuid"),
                        "reason": row.get("reason"),
                        "expires_at": row.get("expires_at"),
                        "staff": row.get("issued_by"),
                    }
                    for row in bans
                ],
            }
        )

    async def plugin_punishment_create(self, request: web.Request) -> web.Response:
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")

        type_ = str(data.get("type", "")).strip().lower()
        target = str(data.get("target", "")).strip()
        reason = str(data.get("reason", "")).strip()
        staff = data.get("staff") or {}
        if not isinstance(staff, dict):
            staff = {}
        staff_name = str(staff.get("name", "")).strip() or "Minecraft staff"
        if type_ not in {"ban", "mute"}:
            return _error("type must be ban or mute.")
        if not target or len(target) > 32:
            return _error("Invalid target name.")
        try:
            seconds = parse_punishment_duration(
                str(data.get("duration", "")).strip() or None,
                default=(
                    self.config.default_ban_seconds
                    if type_ == "ban"
                    else self.config.default_mute_seconds
                )
                or None,
            )
        except PunishmentError as exc:
            return _error(str(exc))

        try:
            punishment = await self.bot.punishments.create(
                type=type_,
                target_name=target,
                reason=reason or "No reason provided.",
                duration_seconds=seconds,
                issued_by=staff_name,
                issued_by_discord_id=None,
                target_mc_uuid=None,
                source="minecraft",
            )
        except PunishmentError as exc:
            return _error(str(exc), 409)
        except Exception:
            log.exception("Could not create a punishment from the plugin")
            return _error("The punishment could not be saved.", 500)
        return _json(
            {
                "ok": True,
                "id": punishment.get("id"),
                "message": f"{type_.title()} applied to {punishment.get('target_mc_name')}.",
                "punishment": {
                    "type": punishment.get("type"),
                    "name": punishment.get("target_mc_name"),
                    "reason": punishment.get("reason"),
                    "expires_at": punishment.get("expires_at"),
                },
            }
        )

    async def plugin_punishment_lift(self, request: web.Request) -> web.Response:
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")
        type_ = str(data.get("type", "")).strip().lower()
        target = str(data.get("target", "")).strip()
        staff = data.get("staff") or {}
        if not isinstance(staff, dict):
            staff = {}
        staff_name = str(staff.get("name", "")).strip() or "Minecraft staff"
        if type_ not in {"ban", "mute"}:
            return _error("type must be ban or mute.")
        if not target:
            return _error("target is required.")
        try:
            lifted = await self.bot.punishments.lift(
                type=type_, target_name=target, lifted_by=staff_name
            )
        except Exception:
            log.exception("Could not lift a punishment from the plugin")
            return _error("The punishment could not be lifted.", 500)
        if not lifted:
            return _error(f"No active {type_} found for {target}.", 404)
        return _json(
            {
                "ok": True,
                "message": f"{type_.title()} lifted for {lifted.get('target_mc_name')}.",
            }
        )

    # ------------------------------------------------------------------ stats
    async def plugin_stats_record(self, request: web.Request) -> web.Response:
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")

        victim = data.get("victim") or {}
        if not isinstance(victim, dict):
            return _error("victim must be an object.")
        victim_name = str(victim.get("name", "")).strip()
        victim_uuid_raw = str(victim.get("uuid", "")).strip()
        if not is_valid_username(victim_name):
            return _error("Invalid victim name.")
        if not victim_uuid_raw:
            return _error("victim.uuid is required.")
        try:
            victim_uuid = normalize_uuid(victim_uuid_raw)
        except ValueError:
            return _error("Invalid victim UUID.")

        killer_uuid = None
        killer_name = None
        killer = data.get("killer")
        if isinstance(killer, dict) and killer:
            killer_name = str(killer.get("name", "")).strip() or None
            killer_uuid_raw = str(killer.get("uuid", "")).strip()
            if killer_name and killer_uuid_raw:
                if not is_valid_username(killer_name):
                    return _error("Invalid killer name.")
                try:
                    killer_uuid = normalize_uuid(killer_uuid_raw)
                except ValueError:
                    return _error("Invalid killer UUID.")
            else:
                killer_name = None

        try:
            await self.bot.stats.record(
                victim_uuid=victim_uuid,
                victim_name=victim_name,
                killer_uuid=killer_uuid,
                killer_name=killer_name,
            )
        except Exception:
            log.exception("Could not record Minecraft stats")
            return _error("The statistics could not be saved.", 500)
        return _json({"ok": True})

    async def plugin_stats_get(self, request: web.Request) -> web.Response:
        raw_uuid = request.query.get("uuid")
        name = (request.query.get("name") or "").strip() or None
        player_uuid = None
        if raw_uuid:
            try:
                player_uuid = normalize_uuid(raw_uuid)
            except ValueError:
                return _error("Invalid Minecraft UUID.")
        if not player_uuid and not name:
            return _error("uuid or name is required.")

        week = current_week_start()
        try:
            row = await self.bot.stats.get(uuid=player_uuid, name=name)
            weekly = await self.bot.stats.get(
                uuid=player_uuid, name=name, weekly=True, week_of=week
            )
            playtime = await self.bot.stats.get_playtime(
                uuid=player_uuid, name=name
            )
        except Exception:
            log.exception("Could not read player stats")
            return _error("Could not read the statistics.", 500)
        if not row and not weekly and not playtime:
            return _json({"ok": True, "found": False, "week_start": str(week)})
        return _json(
            {
                "ok": True,
                "found": True,
                "week_start": str(week),
                "stats": self._stats_payload(row) if row else None,
                "weekly": self._stats_payload(weekly) if weekly else None,
                "playtime": (
                    {
                        "minutes": self._playtime_minutes(playtime),
                        "total_minutes": self._playtime_minutes(playtime),
                    }
                    if playtime
                    else None
                ),
            }
        )

    async def plugin_stats_top(self, request: web.Request) -> web.Response:
        sort = (request.query.get("sort") or "kills").strip().lower()
        if sort not in {"kills", "deaths", "kd", "playtime"}:
            sort = "kills"
        period = (request.query.get("period") or "all").strip().lower()
        if period not in {"week", "all"}:
            period = "all"
        try:
            limit = int(request.query.get("limit", "10"))
        except ValueError:
            limit = 10
        week = current_week_start()
        try:
            if sort == "playtime" and period == "all":
                rows = await self.bot.stats.playtime_top(limit=limit)
            else:
                rows = await self.bot.stats.top(
                    sort=sort,
                    limit=limit,
                    weekly=period == "week",
                    week_of=week,
                )
        except Exception:
            log.exception("Could not read the stats leaderboard")
            return _error("Could not read the leaderboard.", 500)
        return _json(
            {
                "ok": True,
                "sort": sort,
                "period": period,
                "week_start": str(week),
                "players": [self._stats_payload(row) for row in rows],
            }
        )

    async def plugin_playtime(self, request: web.Request) -> web.Response:
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")

        name = str(data.get("name", "")).strip()
        raw_uuid = str(data.get("uuid", "")).strip()
        if not is_valid_username(name):
            return _error("Invalid player name.")
        if not raw_uuid:
            return _error("uuid is required.")
        try:
            player_uuid = normalize_uuid(raw_uuid)
        except ValueError:
            return _error("Invalid Minecraft UUID.")
        try:
            total_minutes = int(data.get("total_minutes", 0))
        except (TypeError, ValueError):
            return _error("total_minutes must be an integer.")
        total_minutes = max(0, total_minutes)

        try:
            delta = await self.bot.stats.record_playtime(
                uuid=player_uuid, name=name, total_minutes=total_minutes
            )
        except Exception:
            log.exception("Could not record Minecraft playtime")
            return _error("The playtime could not be saved.", 500)

        weekly = getattr(self.bot, "weekly", None)
        if weekly is not None:
            try:
                await weekly.deliver_for(player_uuid)
            except Exception:
                log.debug("Could not deliver pending rewards", exc_info=True)
        return _json({"ok": True, "delta": delta})

    @staticmethod
    def _playtime_minutes(row: dict[str, Any] | None) -> int:
        if not row:
            return 0
        try:
            return int(row.get("playtime_minutes") or row.get("total_minutes") or 0)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _stats_payload(row: dict[str, Any]) -> dict[str, Any]:
        kills = int(row.get("kills") or 0)
        deaths = int(row.get("deaths") or 0)
        raw_kd = row.get("kd")
        try:
            kd = float(raw_kd) if raw_kd is not None else None
        except (TypeError, ValueError):
            kd = None
        if kd is None:
            kd = round(kills / deaths, 2) if deaths else float(kills)
        return {
            "uuid": row.get("player_uuid"),
            "name": row.get("player_name"),
            "kills": kills,
            "deaths": deaths,
            "kd": round(kd, 2),
            "playtime_minutes": ApiServer._playtime_minutes(row),
        }

    # ------------------------------------------------------------------ audit
    async def plugin_audit(self, request: web.Request) -> web.Response:
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")

        type_ = str(data.get("type") or data.get("punishment_type") or "").strip().lower()
        action = str(data.get("action") or "").strip().lower()
        if not type_ or not action:
            return _error("type and action are required.")

        target = data.get("target")
        if isinstance(target, dict):
            target_name = str(target.get("name", "")).strip()
            target_uuid_raw = str(target.get("uuid", "")).strip()
        else:
            target_name = str(target or data.get("target_name") or "").strip()
            target_uuid_raw = str(data.get("target_uuid") or "").strip()
        if not target_name or len(target_name) > 32:
            return _error("Invalid target name.")
        target_uuid = None
        if target_uuid_raw:
            try:
                target_uuid = normalize_uuid(target_uuid_raw)
            except ValueError:
                target_uuid = None

        reason = str(data.get("reason") or "").strip()[:1000] or None
        actor = str(data.get("actor") or "").strip()[:100] or None
        source = str(data.get("source") or "minecraft").strip().lower()

        expires_raw = data.get("expires_at")
        expires_at = None
        if isinstance(expires_raw, (int, float)) and expires_raw > 0:
            expires_at = datetime.fromtimestamp(
                expires_raw / 1000, tz=UTC
            ).isoformat()
        elif isinstance(expires_raw, str) and expires_raw.strip():
            expires_at = expires_raw.strip()

        duration_seconds = data.get("duration_seconds")
        try:
            duration_seconds = (
                int(duration_seconds) if duration_seconds is not None else None
            )
        except (TypeError, ValueError):
            duration_seconds = None

        try:
            entry = await self.bot.audit.record(
                action=action,
                punishment_type=type_,
                target_name=target_name,
                target_mc_uuid=target_uuid,
                reason=reason,
                duration_seconds=duration_seconds,
                expires_at=expires_at,
                actor=actor,
                source=source,
            )
        except Exception:
            log.exception("Could not store a Minecraft audit entry")
            return _error("The audit entry could not be saved.", 500)
        return _json({"ok": True, "id": entry.get("id") if entry else None})

    # --------------------------------------------------------------- commands
    async def plugin_commands(self, request: web.Request) -> web.Response:
        """Receive the live Bukkit command catalog from the Paper plugin.

        The plugin publishes all commands it can see together with the plugin
        versions. The bot filters the catalog to staff-facing commands and
        renders the A-team reference channel.
        """
        data = await self._body(request)
        if data is None:
            return _error("Expected a JSON body.")

        commands = data.get("commands")
        plugins = data.get("plugins") or []
        if not isinstance(commands, list):
            return _error("commands must be a list.")
        if not isinstance(plugins, list):
            return _error("plugins must be a list.")
        if len(commands) > 5000:
            return _error("Too many commands (max 5000).")
        if len(plugins) > 300:
            return _error("Too many plugins (max 300).")

        try:
            command_count, plugin_count = await self.bot.command_catalog.save_snapshot(data)
        except Exception:
            log.exception("Could not store the Minecraft command catalog")
            return _error("The command catalog could not be stored.", 500)
        return _json(
            {
                "ok": True,
                "commands": command_count,
                "plugins": plugin_count,
            }
        )

    async def _apply_link_roles(self, member: discord.Member, linked: dict[str, Any]) -> None:
        if self.config.linked_role_id:
            role = member.guild.get_role(self.config.linked_role_id)
            if role and role not in member.roles:
                try:
                    await member.add_roles(role, reason="Minecraft account linked")
                except discord.HTTPException:
                    log.exception("Could not give linked role to %s", member.id)
        try:
            await self.bot.luckperms.reconcile(member, linked)
        except Exception:
            log.exception("Could not sync LuckPerms groups for %s", member.id)

    async def _get_member(self, discord_id: int) -> discord.Member | None:
        guild = self.bot.guild
        if guild is None:
            return None
        member = guild.get_member(discord_id)
        if member is not None:
            return member
        try:
            return await guild.fetch_member(discord_id)
        except discord.HTTPException:
            return None

    @staticmethod
    async def _body(request: web.Request) -> dict[str, Any] | None:
        try:
            data = await request.json()
        except Exception:
            return None
        return data if isinstance(data, dict) else None
