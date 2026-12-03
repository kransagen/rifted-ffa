-- RIFTED FFA Bot - Supabase schema
-- This file is applied automatically by the bot on startup when SUPABASE_DB_URL
-- is set. It is safe to run repeatedly and also upgrades databases created by
-- older versions of schema.sql.
--
-- The bot uses the service_role key, so RLS is enabled with no public policies.

create extension if not exists pgcrypto;

-- ---------------------------------------------------------------- links
create table if not exists public.discord_links (
    id uuid primary key default gen_random_uuid(),
    discord_id text not null unique,
    minecraft_uuid text not null unique,
    minecraft_name text not null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists public.link_codes (
    code text primary key,
    discord_id text not null,
    minecraft_uuid text not null,
    minecraft_name text not null,
    consumed boolean not null default false,
    created_at timestamptz not null default now(),
    expires_at timestamptz not null
);

create index if not exists link_codes_discord_idx on public.link_codes (discord_id);
create index if not exists link_codes_expires_idx on public.link_codes (expires_at);

-- ---------------------------------------------------------------- reports
create table if not exists public.reports (
    id uuid primary key default gen_random_uuid(),
    report_number bigint,
    reporter_discord_id text,
    reporter_mc_name text not null,
    reporter_mc_uuid text,
    target_name text not null,
    reason text not null,
    server text,
    source text not null default 'minecraft' check (source in ('minecraft', 'discord')),
    status text not null default 'new' check (
        status in ('new', 'in_progress', 'unfinished', 'resolved', 'rejected')
    ),
    claimed_by text,
    handler_name text,
    resolution text,
    has_clip boolean not null default false,
    wants_voice boolean not null default false,
    discord_channel_id text,
    discord_message_id text,
    chat_channel_id text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    closed_at timestamptz
);

-- Upgrade report tables created before report system v3.
alter table public.reports add column if not exists report_number bigint;
alter table public.reports add column if not exists handler_name text;
alter table public.reports add column if not exists has_clip boolean not null default false;
alter table public.reports add column if not exists wants_voice boolean not null default false;
alter table public.reports add column if not exists chat_channel_id text;

alter table public.reports drop constraint if exists reports_status_check;
update public.reports set status = 'new' where status = 'open';
update public.reports set status = 'in_progress' where status = 'claimed';
alter table public.reports
    add constraint reports_status_check
    check (status in ('new', 'in_progress', 'unfinished', 'resolved', 'rejected'))
    not valid;
alter table public.reports validate constraint reports_status_check;
alter table public.reports alter column status set default 'new';

-- Number old reports that do not have a report number yet. Start after the
-- highest existing number so reruns can never create duplicates.
with numbered as (
    select id,
           coalesce((select max(report_number) from public.reports), 0)
               + row_number() over (order by created_at, id) as rn
    from public.reports
    where report_number is null
)
update public.reports r
set report_number = n.rn
from numbered n
where r.id = n.id;

-- Fresh databases use a sequence-backed default; upgraded databases may
-- already have an identity column, which must be left untouched.
do $$
declare
    is_identity boolean;
begin
    select (attidentity <> '') into is_identity
    from pg_attribute
    where attrelid = 'public.reports'::regclass
      and attname = 'report_number';

    if is_identity is not true then
        create sequence if not exists public.reports_number_seq;
        perform setval(
            'public.reports_number_seq',
            coalesce((select max(report_number) from public.reports), 0) + 1,
            false
        );
        execute 'alter table public.reports alter column report_number '
                'set default nextval(''public.reports_number_seq'')';
    end if;
end
$$;

alter table public.reports alter column report_number set not null;

-- One open report per reporter, enforced for both identities.
-- Close duplicates left behind by older schemas before creating the indexes.
with ranked as (
    select id,
           row_number() over (
               partition by reporter_discord_id
               order by created_at desc, id desc
           ) as rn
    from public.reports
    where status in ('new', 'in_progress', 'unfinished')
      and reporter_discord_id is not null
      and reporter_discord_id <> ''
)
update public.reports r
set status = 'resolved',
    resolution = coalesce(r.resolution, 'Automatically closed during the report system upgrade.'),
    closed_at = coalesce(r.closed_at, now()),
    updated_at = now()
from ranked
where r.id = ranked.id
  and ranked.rn > 1;

with ranked as (
    select id,
           row_number() over (
               partition by reporter_mc_uuid
               order by created_at desc, id desc
           ) as rn
    from public.reports
    where status in ('new', 'in_progress', 'unfinished')
      and reporter_mc_uuid is not null
      and reporter_mc_uuid <> ''
)
update public.reports r
set status = 'resolved',
    resolution = coalesce(r.resolution, 'Automatically closed during the report system upgrade.'),
    closed_at = coalesce(r.closed_at, now()),
    updated_at = now()
from ranked
where r.id = ranked.id
  and ranked.rn > 1;

drop index if exists public.reports_one_open_per_reporter;

create unique index if not exists reports_number_idx on public.reports (report_number);
create index if not exists reports_status_idx on public.reports (status);
create index if not exists reports_reporter_discord_idx on public.reports (reporter_discord_id);
create index if not exists reports_reporter_uuid_idx on public.reports (reporter_mc_uuid);
create index if not exists reports_created_idx on public.reports (created_at desc);
create index if not exists reports_chat_channel_idx on public.reports (chat_channel_id);

create unique index if not exists reports_one_open_discord
    on public.reports (reporter_discord_id)
    where status in ('new', 'in_progress', 'unfinished')
      and reporter_discord_id is not null
      and reporter_discord_id <> '';

create unique index if not exists reports_one_open_uuid
    on public.reports (reporter_mc_uuid)
    where status in ('new', 'in_progress', 'unfinished')
      and reporter_mc_uuid is not null
      and reporter_mc_uuid <> '';

-- ---------------------------------------------------------------- tickets
create table if not exists public.tickets (
    id uuid primary key default gen_random_uuid(),
    ticket_number bigint generated by default as identity,
    channel_id text unique,
    user_id text not null,
    category text not null check (category in (
        'general', 'player', 'bug', 'appeal', 'vip', 'other',
        'partnerships', 'staff_application'
    )),
    subject text not null,
    description text not null,
    status text not null default 'open' check (status in ('open', 'claimed', 'closed')),
    claimed_by text,
    closed_by text,
    close_reason text,
    transcript_path text,
    created_at timestamptz not null default now(),
    closed_at timestamptz
);

-- Ticket categories added in ticket system v2 (VIP, partnerships, staff
-- applications). Older databases still have the original check constraint.
alter table public.tickets drop constraint if exists tickets_category_check;
alter table public.tickets
    add constraint tickets_category_check
    check (category in (
        'general', 'player', 'bug', 'appeal', 'vip', 'other',
        'partnerships', 'staff_application'
    ))
    not valid;
alter table public.tickets validate constraint tickets_category_check;

create unique index if not exists tickets_one_open_per_user
    on public.tickets (user_id)
    where status <> 'closed';

create index if not exists tickets_channel_idx on public.tickets (channel_id);
create index if not exists tickets_status_idx on public.tickets (status);
create index if not exists tickets_created_idx on public.tickets (created_at desc);

-- ---------------------------------------------------------------- polls
create table if not exists public.polls (
    id uuid primary key default gen_random_uuid(),
    poll_number bigint generated by default as identity,
    question text not null,
    created_by text not null,
    created_by_discord_id text,
    created_by_uuid text,
    source text not null default 'minecraft' check (source in ('minecraft', 'discord')),
    duration_seconds integer not null check (duration_seconds between 5 and 3600),
    live_results boolean not null default true,
    status text not null default 'active' check (status in ('active', 'ended', 'cancelled')),
    active boolean not null default true,
    yes_count integer not null default 0,
    no_count integer not null default 0,
    discord_channel_id text,
    discord_message_id text,
    started_at timestamptz not null default now(),
    ends_at timestamptz not null,
    ended_at timestamptz
);

create unique index if not exists polls_number_idx on public.polls (poll_number);
-- Only one poll may be active at a time.
create unique index if not exists polls_one_active
    on public.polls (active)
    where active;
create index if not exists polls_status_idx on public.polls (status);
create index if not exists polls_started_idx on public.polls (started_at desc);

create table if not exists public.poll_votes (
    id uuid primary key default gen_random_uuid(),
    poll_id uuid not null references public.polls (id) on delete cascade,
    voter_key text not null,
    voter_name text not null,
    source text not null check (source in ('minecraft', 'discord')),
    vote boolean not null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (poll_id, voter_key)
);

create index if not exists poll_votes_poll_idx on public.poll_votes (poll_id);
create index if not exists poll_votes_voter_idx on public.poll_votes (voter_key);

-- ---------------------------------------------------------------- ticket ratings
-- One rating per closed ticket, sent as buttons in the transcript DM.
create table if not exists public.ticket_ratings (
    id uuid primary key default gen_random_uuid(),
    ticket_id uuid not null unique references public.tickets (id) on delete cascade,
    user_id text not null,
    rating smallint not null check (rating between 1 and 5),
    comment text,
    created_at timestamptz not null default now()
);

create index if not exists ticket_ratings_user_idx on public.ticket_ratings (user_id);
create index if not exists ticket_ratings_created_idx on public.ticket_ratings (created_at desc);

-- ---------------------------------------------------------------- punishments
-- Bans and mutes issued from Discord or Minecraft. The bot expires them and
-- removes the Discord role; the Minecraft plugin reads active mutes to block chat.
create table if not exists public.punishments (
    id uuid primary key default gen_random_uuid(),
    type text not null check (type in ('ban', 'mute')),
    target_discord_id text,
    target_mc_uuid text,
    target_mc_name text not null,
    reason text not null default 'No reason provided.',
    issued_by text,
    issued_by_discord_id text,
    source text not null default 'discord' check (source in ('discord', 'minecraft', 'system')),
    discord_role_id text,
    active boolean not null default true,
    created_at timestamptz not null default now(),
    expires_at timestamptz,
    lifted_at timestamptz,
    lifted_by text,
    updated_at timestamptz not null default now()
);

create index if not exists punishments_active_idx on public.punishments (active, type);
create index if not exists punishments_target_uuid_idx on public.punishments (target_mc_uuid);
create index if not exists punishments_target_discord_idx on public.punishments (target_discord_id);
create index if not exists punishments_name_idx on public.punishments (lower(target_mc_name));
create index if not exists punishments_expires_idx on public.punishments (expires_at);
create index if not exists punishments_created_idx on public.punishments (created_at desc);


-- ---------------------------------------------------------------- player stats
-- Kill and death counters per Minecraft account. K/D is a generated column so
-- the leaderboard can be sorted by it directly through PostgREST.
create table if not exists public.player_stats (
    player_uuid text primary key,
    player_name text not null,
    kills bigint not null default 0,
    deaths bigint not null default 0,
    kd numeric generated always as (
        case
            when deaths = 0 then kills::numeric
            else round(kills::numeric / deaths, 2)
        end
    ) stored,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists player_stats_kills_idx on public.player_stats (kills desc);
create index if not exists player_stats_deaths_idx on public.player_stats (deaths desc);
create index if not exists player_stats_kd_idx on public.player_stats (kd desc);
create index if not exists player_stats_name_idx on public.player_stats (lower(player_name));

-- Records a kill and a death in one transaction. A null/blank killer (or a
-- suicide) only adds a death, so environment deaths are counted too. The same
-- counters are mirrored into the current ISO week for the weekly leaderboard.
create or replace function public.record_player_stats(
    p_killer_uuid text,
    p_killer_name text,
    p_victim_uuid text,
    p_victim_name text
) returns void
language plpgsql
as $$
declare
    victim text := nullif(p_victim_uuid, '');
    killer text := nullif(p_killer_uuid, '');
    current_week date := (date_trunc('week', now() at time zone 'utc'))::date;
begin
    if victim is null then
        return;
    end if;

    if killer is not null and killer <> victim then
        insert into public.player_stats (player_uuid, player_name, kills, deaths)
        values (killer, coalesce(nullif(p_killer_name, ''), '?'), 1, 0)
        on conflict (player_uuid) do update
            set kills = public.player_stats.kills + 1,
                player_name = excluded.player_name,
                updated_at = now();

        insert into public.player_stats_weekly
            (week_start, player_uuid, player_name, kills, deaths)
        values (current_week, killer, coalesce(nullif(p_killer_name, ''), '?'), 1, 0)
        on conflict (week_start, player_uuid) do update
            set kills = public.player_stats_weekly.kills + 1,
                player_name = excluded.player_name,
                updated_at = now();
    end if;

    insert into public.player_stats (player_uuid, player_name, kills, deaths)
    values (victim, coalesce(nullif(p_victim_name, ''), '?'), 0, 1)
    on conflict (player_uuid) do update
        set deaths = public.player_stats.deaths + 1,
            player_name = excluded.player_name,
            updated_at = now();

    insert into public.player_stats_weekly
        (week_start, player_uuid, player_name, kills, deaths)
    values (current_week, victim, coalesce(nullif(p_victim_name, ''), '?'), 0, 1)
    on conflict (week_start, player_uuid) do update
        set deaths = public.player_stats_weekly.deaths + 1,
            player_name = excluded.player_name,
            updated_at = now();
end;
$$;


-- Weekly counters. A new row is created automatically every Monday (ISO week)
-- by record_player_stats / record_player_playtime, so "resetting" the weekly
-- leaderboard never touches the all-time player_stats table.
create table if not exists public.player_stats_weekly (
    week_start date not null,
    player_uuid text not null,
    player_name text not null,
    kills bigint not null default 0,
    deaths bigint not null default 0,
    playtime_minutes bigint not null default 0,
    kd numeric generated always as (
        case
            when deaths = 0 then kills::numeric
            else round(kills::numeric / deaths, 2)
        end
    ) stored,
    updated_at timestamptz not null default now(),
    primary key (week_start, player_uuid)
);

create index if not exists player_stats_weekly_kills_idx
    on public.player_stats_weekly (week_start, kills desc);
create index if not exists player_stats_weekly_deaths_idx
    on public.player_stats_weekly (week_start, deaths desc);
create index if not exists player_stats_weekly_kd_idx
    on public.player_stats_weekly (week_start, kd desc);
create index if not exists player_stats_weekly_playtime_idx
    on public.player_stats_weekly (week_start, playtime_minutes desc);
create index if not exists player_stats_weekly_name_idx
    on public.player_stats_weekly (week_start, lower(player_name));

-- Last total playtime reported by the plugin. The difference between two
-- reports is added to the current week, so a server restart or a late report
-- cannot lose or duplicate playtime.
create table if not exists public.player_playtime (
    player_uuid text primary key,
    player_name text not null,
    total_minutes bigint not null default 0,
    updated_at timestamptz not null default now()
);

create or replace function public.record_player_playtime(
    p_uuid text,
    p_name text,
    p_total_minutes bigint
) returns bigint
language plpgsql
as $$
declare
    previous bigint;
    delta bigint;
    current_week date := (date_trunc('week', now() at time zone 'utc'))::date;
    safe_name text := coalesce(nullif(p_name, ''), '?');
begin
    if nullif(p_uuid, '') is null then
        return 0;
    end if;

    -- Lock the existing row so two quick reports cannot calculate the same
    -- delta twice. The first report only establishes a baseline (delta = 0).
    select total_minutes into previous
    from public.player_playtime
    where player_uuid = p_uuid
    for update;

    if previous is null then
        -- First report only establishes the baseline; otherwise a player with
        -- years of vanilla playtime would dump all of it into one week.
        delta := 0;
    else
        delta := greatest(0, coalesce(p_total_minutes, 0) - previous);
    end if;

    insert into public.player_playtime (player_uuid, player_name, total_minutes)
    values (p_uuid, safe_name, greatest(0, coalesce(p_total_minutes, 0)))
    on conflict (player_uuid) do update
        set player_name = excluded.player_name,
            total_minutes = greatest(public.player_playtime.total_minutes, excluded.total_minutes),
            updated_at = now();

    if delta > 0 then
        insert into public.player_stats_weekly
            (week_start, player_uuid, player_name, playtime_minutes)
        values (current_week, p_uuid, safe_name, delta)
        on conflict (week_start, player_uuid) do update
            set playtime_minutes = public.player_stats_weekly.playtime_minutes + delta,
                player_name = excluded.player_name,
                updated_at = now();
    end if;

    return delta;
end;
$$;

-- Small key/value store for bot state such as the leaderboard message id.
create table if not exists public.bot_state (
    key text primary key,
    value jsonb not null default '{}'::jsonb,
    updated_at timestamptz not null default now()
);

-- One row per finished week. The unique key makes weekly finalisation
-- idempotent even when the bot restarts in the middle of the job.
create table if not exists public.weekly_periods (
    week_start date primary key,
    finalized_at timestamptz not null default now(),
    summary jsonb not null default '{}'::jsonb
);

-- Reward queue. Rewards are inserted when a week is finalised and marked as
-- delivered once the player is online and the RCON command succeeds.
create table if not exists public.weekly_rewards (
    id bigint generated by default as identity primary key,
    week_start date not null,
    category text not null,
    rank int not null,
    player_uuid text not null,
    player_name text not null,
    command text not null,
    delivered boolean not null default false,
    delivered_at timestamptz,
    created_at timestamptz not null default now(),
    unique (week_start, category, rank)
);

create index if not exists weekly_rewards_pending_idx
    on public.weekly_rewards (delivered, created_at);
create index if not exists weekly_rewards_player_idx
    on public.weekly_rewards (player_uuid);


-- ---------------------------------------------------------------- punishment audit
-- Append-only trail of every punishment action from Discord, Minecraft and
-- automatic expiry. The punishments table keeps the current state; this table
-- keeps the full history (who, what, when and why).
create table if not exists public.punishment_audit_log (
    id bigint generated by default as identity primary key,
    punishment_id uuid,
    action text not null,
    punishment_type text not null,
    target_discord_id text,
    target_mc_uuid text,
    target_mc_name text not null default '?',
    reason text,
    duration_seconds bigint,
    expires_at timestamptz,
    actor text,
    actor_discord_id text,
    source text not null default 'discord',
    metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists punishment_audit_created_idx
    on public.punishment_audit_log (created_at desc);
create index if not exists punishment_audit_type_idx
    on public.punishment_audit_log (punishment_type, action);
create index if not exists punishment_audit_target_uuid_idx
    on public.punishment_audit_log (target_mc_uuid);
create index if not exists punishment_audit_target_name_idx
    on public.punishment_audit_log (lower(target_mc_name));


-- ---------------------------------------------------------------- role mappings
-- Managed with /rolesync add and /rolesync remove. Mappings from .env
-- (ROLE_MAPPINGS / MOD_ROLE_IDS) are still merged in as defaults.
create table if not exists public.role_mappings (
    id uuid primary key default gen_random_uuid(),
    discord_role_id text not null,
    group_name text not null,
    created_by text,
    created_at timestamptz not null default now(),
    unique (discord_role_id, group_name)
);

create index if not exists role_mappings_role_idx
    on public.role_mappings (discord_role_id);

-- ---------------------------------------------------------------- sync audit
create table if not exists public.role_sync_log (
    id bigint generated by default as identity primary key,
    discord_id text not null,
    minecraft_name text not null,
    minecraft_uuid text not null,
    group_name text not null,
    action text not null check (action in ('add', 'remove')),
    success boolean not null default false,
    error text,
    created_at timestamptz not null default now()
);

create index if not exists role_sync_log_discord_idx on public.role_sync_log (discord_id);
create index if not exists role_sync_log_created_idx on public.role_sync_log (created_at desc);

-- ---------------------------------------------------------------- updated_at
create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
    new.updated_at = now();
    return new;
end;
$$;

drop trigger if exists discord_links_updated_at on public.discord_links;
create trigger discord_links_updated_at
    before update on public.discord_links
    for each row execute function public.set_updated_at();

drop trigger if exists reports_updated_at on public.reports;
create trigger reports_updated_at
    before update on public.reports
    for each row execute function public.set_updated_at();

drop trigger if exists poll_votes_updated_at on public.poll_votes;
create trigger poll_votes_updated_at
    before update on public.poll_votes
    for each row execute function public.set_updated_at();

drop trigger if exists punishments_updated_at on public.punishments;
create trigger punishments_updated_at
    before update on public.punishments
    for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------- security
alter table public.discord_links enable row level security;
alter table public.link_codes enable row level security;
alter table public.reports enable row level security;
alter table public.tickets enable row level security;
alter table public.polls enable row level security;
alter table public.poll_votes enable row level security;
alter table public.ticket_ratings enable row level security;
alter table public.punishments enable row level security;
alter table public.role_mappings enable row level security;
alter table public.role_sync_log enable row level security;
alter table public.player_stats enable row level security;
alter table public.player_stats_weekly enable row level security;
alter table public.player_playtime enable row level security;
alter table public.bot_state enable row level security;
alter table public.weekly_periods enable row level security;
alter table public.weekly_rewards enable row level security;

-- No policies on purpose: only the service_role key (bot) can read/write.
-- Never ship the service_role key to the Minecraft plugin or a browser.
do $$
begin
    if exists (select 1 from pg_roles where rolname = 'service_role') then
        execute 'grant usage on schema public to service_role';
        execute 'grant all privileges on all tables in schema public to service_role';
        execute 'grant all privileges on all sequences in schema public to service_role';
    end if;
end
$$;
