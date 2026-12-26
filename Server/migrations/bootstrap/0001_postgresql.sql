-- Frozen PostgreSQL bootstrap contract (R1, 2026-10-11).
-- Provenance: R0 read-only 0034 schema, with ONLY 0029-owned objects removed
-- on an empty isolated copy. Forward revisions retain their original DDL.
-- No application rows, ownership/ACL statements or runtime ORM imports.
-- This is the legacy bootstrap floor, not a claim that 0001 historically
-- contained only objects from March 2026. See bootstrap/README.md.

CREATE TYPE public.alliancerole AS ENUM (
    'founder',
    'leader',
    'officer',
    'member'
);

CREATE TYPE public.alliancestatus AS ENUM (
    'active',
    'disbanded'
);

CREATE TYPE public.application_status AS ENUM (
    'new',
    'in_review',
    'interview',
    'trial',
    'accepted',
    'rejected'
);

CREATE TYPE public.armor_set_type AS ENUM (
    'bastion',
    'pulse',
    'rift',
    'siphon',
    'predator',
    'astral',
    'null_set',
    'bioform'
);

CREATE TYPE public.armor_slot AS ENUM (
    'helmet',
    'chest',
    'legs',
    'gloves',
    'boots',
    'shoulders'
);

CREATE TYPE public.battle_outcome_enum AS ENUM (
    'team_a_win',
    'team_b_win',
    'draw',
    'cancelled'
);

CREATE TYPE public.battle_room_lifecycle AS ENUM (
    'waiting',
    'ready',
    'in_progress',
    'finished'
);

CREATE TYPE public.battle_room_mode AS ENUM (
    'one_v_one',
    'five_v_five',
    'raid'
);

CREATE TYPE public.battle_room_status AS ENUM (
    'waiting',
    'planning',
    'simulating',
    'completed',
    'cancelled'
);

CREATE TYPE public.battle_team AS ENUM (
    'A',
    'B'
);

CREATE TYPE public.betstatus AS ENUM (
    'open',
    'locked',
    'settled',
    'cancelled'
);

CREATE TYPE public.body_part_status AS ENUM (
    'HEALTHY',
    'INJURED',
    'CRIPPLED',
    'BROKEN',
    'DESTROYED'
);

CREATE TYPE public.bossarchetype AS ENUM (
    'tank',
    'hunter',
    'mage',
    'parasite',
    'swarm',
    'judge',
    'apex'
);

CREATE TYPE public.bosscategory AS ENUM (
    'hourly',
    'half_day',
    'weekly',
    'monthly'
);

CREATE TYPE public.cast_type AS ENUM (
    'INSTANT',
    'CAST',
    'CHANNEL',
    'AURA',
    'TRIGGER',
    'LINK'
);

CREATE TYPE public.clan_mode AS ENUM (
    'casual',
    'competitive',
    'pve',
    'pvp',
    'mixed'
);

CREATE TYPE public.clan_role AS ENUM (
    'leader',
    'co_leader',
    'officer',
    'quartermaster',
    'crafter',
    'recruiter',
    'raid_captain',
    'member',
    'trial'
);

CREATE TYPE public.clan_type AS ENUM (
    'local',
    'regional',
    'international'
);

CREATE TYPE public.coalitionstatus AS ENUM (
    'forming',
    'ready',
    'disbanded'
);

CREATE TYPE public.dropownership AS ENUM (
    'personal',
    'clan',
    'coalition',
    'weighted'
);

CREATE TYPE public.droprarity AS ENUM (
    'common',
    'uncommon',
    'rare',
    'epic',
    'legendary',
    'mythic'
);

CREATE TYPE public.healstatus AS ENUM (
    'queued',
    'in_progress',
    'completed',
    'cancelled'
);

CREATE TYPE public.hero_condition AS ENUM (
    'HEALTHY',
    'WOUNDED',
    'SEVERELY_INJURED',
    'CRIPPLED',
    'DEAD'
);

CREATE TYPE public.hero_role AS ENUM (
    'VANGUARD',
    'STRIKER',
    'CONTROLLER',
    'SUPPORT',
    'TRANSFER'
);

CREATE TYPE public.hero_stance AS ENUM (
    'attack',
    'defense',
    'control',
    'support',
    'intercept',
    'reserve'
);

CREATE TYPE public.itemtype AS ENUM (
    'equipment',
    'artifact',
    'resource',
    'material',
    'consumable',
    'weapon',
    'armor',
    'helmet'
);

CREATE TYPE public.match_status AS ENUM (
    'pending',
    'active',
    'completed'
);

CREATE TYPE public.meetup_status AS ENUM (
    'scheduled',
    'active',
    'closed',
    'cancelled'
);

CREATE TYPE public.mutationtrigger AS ENUM (
    'level_up',
    'win_streak',
    'rank_up',
    'manual'
);

CREATE TYPE public.purchasestatus AS ENUM (
    'pending',
    'completed',
    'failed',
    'refunded'
);

CREATE TYPE public.questcategory AS ENUM (
    'combat',
    'social',
    'economy',
    'raiding',
    'special'
);

CREATE TYPE public.questfrequency AS ENUM (
    'daily',
    'weekly',
    'seasonal'
);

CREATE TYPE public.recruitment_mode AS ENUM (
    'open',
    'by_application',
    'invite_only'
);

CREATE TYPE public.resource_category AS ENUM (
    'basic',
    'structural',
    'energetic',
    'bio',
    'raid_rare',
    'intermediate'
);

CREATE TYPE public.roomstatus AS ENUM (
    'preparing',
    'locked',
    'fighting',
    'completed',
    'cancelled'
);

CREATE TYPE public.skill_family AS ENUM (
    'COMBAT',
    'BUFF',
    'DEBUFF',
    'TRANSFER',
    'CONTROL'
);

CREATE TYPE public.skill_source_type AS ENUM (
    'GENERATION',
    'ABSORPTION',
    'EVENT',
    'ARTIFACT'
);

CREATE TYPE public.spawnstatus AS ENUM (
    'pending',
    'open',
    'locked',
    'defeated',
    'expired'
);

CREATE TYPE public.storage_action AS ENUM (
    'deposit',
    'withdraw',
    'reserve',
    'release',
    'craft',
    'transfer'
);

CREATE TYPE public.tactical_battle_room_mode AS ENUM (
    'one_v_one',
    'five_v_five'
);

CREATE TYPE public.target_team AS ENUM (
    'ALLY',
    'ENEMY',
    'ANY'
);

CREATE TYPE public.target_type AS ENUM (
    'SELF',
    'SINGLE',
    'AOE',
    'TEAM',
    'ALL'
);

CREATE TYPE public.ticket_owner_type AS ENUM (
    'user',
    'clan'
);

CREATE TYPE public.tournament_status AS ENUM (
    'pending',
    'active',
    'completed',
    'cancelled'
);

CREATE TABLE public.alliance_members (
    id integer NOT NULL,
    alliance_id integer NOT NULL,
    clan_id integer NOT NULL,
    role public.alliancerole NOT NULL,
    joined_at timestamp without time zone NOT NULL,
    contribution integer NOT NULL
);

CREATE SEQUENCE public.alliance_members_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.alliance_members_id_seq OWNED BY public.alliance_members.id;

CREATE TABLE public.alliance_war_chests (
    id integer NOT NULL,
    alliance_id integer NOT NULL,
    currency integer NOT NULL,
    resources json NOT NULL,
    pending_income integer NOT NULL,
    last_upkeep_at timestamp without time zone,
    updated_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.alliance_war_chests_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.alliance_war_chests_id_seq OWNED BY public.alliance_war_chests.id;

CREATE TABLE public.alliances (
    id integer NOT NULL,
    name character varying(128) NOT NULL,
    tag character varying(8) NOT NULL,
    description text,
    status public.alliancestatus NOT NULL,
    founder_clan_id integer NOT NULL,
    leader_clan_id integer NOT NULL,
    max_clans integer NOT NULL,
    max_members integer NOT NULL,
    weekly_upkeep integer NOT NULL,
    size_penalty_pct double precision NOT NULL,
    xp integer NOT NULL,
    rank integer NOT NULL,
    created_at timestamp without time zone NOT NULL,
    disbanded_at timestamp without time zone
);

CREATE SEQUENCE public.alliances_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.alliances_id_seq OWNED BY public.alliances.id;

CREATE TABLE public.announcements (
    id integer NOT NULL,
    message text NOT NULL,
    author_id integer,
    created_at timestamp without time zone
);

CREATE SEQUENCE public.announcements_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.announcements_id_seq OWNED BY public.announcements.id;

CREATE TABLE public.armor_items (
    id integer NOT NULL,
    name character varying(128) NOT NULL,
    description text,
    slot public.armor_slot NOT NULL,
    tier integer NOT NULL,
    set_type public.armor_set_type NOT NULL,
    is_starter boolean,
    bonuses json NOT NULL,
    recipe_id integer
);

CREATE SEQUENCE public.armor_items_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.armor_items_id_seq OWNED BY public.armor_items.id;

CREATE TABLE public.armor_set_bonuses (
    id integer NOT NULL,
    set_type public.armor_set_type NOT NULL,
    pieces_required integer NOT NULL,
    bonuses json NOT NULL,
    description character varying(256)
);

CREATE SEQUENCE public.armor_set_bonuses_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.armor_set_bonuses_id_seq OWNED BY public.armor_set_bonuses.id;

CREATE TABLE public.auction_lots (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    seller_id integer NOT NULL,
    starting_price numeric(12,2) NOT NULL,
    current_price numeric(12,2) NOT NULL,
    buyout_price numeric(12,2),
    end_time timestamp without time zone NOT NULL,
    winner_id integer,
    status character varying(32) NOT NULL,
    created_at timestamp without time zone,
    CONSTRAINT ck_lot_buyout_price_positive CHECK (((buyout_price IS NULL) OR (buyout_price > (0)::numeric))),
    CONSTRAINT ck_lot_current_price_positive CHECK ((current_price > (0)::numeric)),
    CONSTRAINT ck_lot_starting_price_positive CHECK ((starting_price > (0)::numeric))
);

CREATE SEQUENCE public.auction_lots_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.auction_lots_id_seq OWNED BY public.auction_lots.id;

CREATE TABLE public.auctions (
    id integer NOT NULL,
    item_id integer NOT NULL,
    item_instance_id integer,
    seller_id integer NOT NULL,
    start_price numeric(12,2) NOT NULL,
    current_price numeric(12,2) NOT NULL,
    buyout_price numeric(12,2),
    end_time timestamp without time zone NOT NULL,
    winner_id integer,
    quantity integer,
    status character varying(32) NOT NULL,
    created_at timestamp without time zone,
    CONSTRAINT ck_auction_buyout_vs_start CHECK (((buyout_price IS NULL) OR (buyout_price >= start_price))),
    CONSTRAINT ck_auction_current_price_positive CHECK ((current_price > (0)::numeric)),
    CONSTRAINT ck_auction_instance_qty_one CHECK (((item_instance_id IS NULL) OR (quantity = 1))),
    CONSTRAINT ck_auction_start_price_positive CHECK ((start_price > (0)::numeric))
);

CREATE SEQUENCE public.auctions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.auctions_id_seq OWNED BY public.auctions.id;

CREATE TABLE public.auto_bids (
    id integer NOT NULL,
    auction_id integer,
    lot_id integer,
    user_id integer NOT NULL,
    max_amount numeric(12,2) NOT NULL,
    created_at timestamp without time zone,
    CONSTRAINT ck_autobid_max_amount_positive CHECK ((max_amount > (0)::numeric))
);

CREATE SEQUENCE public.auto_bids_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.auto_bids_id_seq OWNED BY public.auto_bids.id;

CREATE TABLE public.battle_bets (
    id integer NOT NULL,
    bettor_id integer NOT NULL,
    hero_id integer NOT NULL,
    amount numeric(12,2) NOT NULL,
    created_at timestamp without time zone NOT NULL,
    CONSTRAINT ck_battle_bet_amount_positive CHECK ((amount > (0)::numeric))
);

CREATE SEQUENCE public.battle_bets_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.battle_bets_id_seq OWNED BY public.battle_bets.id;

CREATE TABLE public.battle_queue (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    player_id integer NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.battle_queue_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.battle_queue_id_seq OWNED BY public.battle_queue.id;

CREATE TABLE public.battle_results (
    id integer NOT NULL,
    room_id integer NOT NULL,
    winner_team character varying(8),
    battle_log json NOT NULL,
    tactical_recap json,
    rewards json NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.battle_results_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.battle_results_id_seq OWNED BY public.battle_results.id;

CREATE TABLE public.battle_room_chat_messages (
    id integer NOT NULL,
    room_id integer NOT NULL,
    sender_id integer NOT NULL,
    text character varying(500) NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.battle_room_chat_messages_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.battle_room_chat_messages_id_seq OWNED BY public.battle_room_chat_messages.id;

CREATE TABLE public.battle_room_participants (
    id integer NOT NULL,
    room_id integer NOT NULL,
    user_id integer NOT NULL,
    hero_id integer NOT NULL,
    team public.battle_team NOT NULL,
    slot_index integer NOT NULL,
    ready_status integer NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.battle_room_participants_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.battle_room_participants_id_seq OWNED BY public.battle_room_participants.id;

CREATE TABLE public.battle_rooms (
    id integer NOT NULL,
    creator_id integer NOT NULL,
    mode public.tactical_battle_room_mode NOT NULL,
    status public.battle_room_status NOT NULL,
    team_a_ids json NOT NULL,
    team_b_ids json NOT NULL,
    team_a_hero_ids json NOT NULL,
    team_b_hero_ids json NOT NULL,
    planning_ends_at timestamp without time zone,
    team_a_directives json NOT NULL,
    team_b_directives json NOT NULL,
    team_a_captain_user_id integer,
    team_b_captain_user_id integer,
    team_a_plan_version integer NOT NULL,
    team_b_plan_version integer NOT NULL,
    team_a_directive_proposal json,
    team_b_directive_proposal json,
    ready_a json NOT NULL,
    ready_b json NOT NULL,
    created_at timestamp without time zone NOT NULL,
    started_at timestamp without time zone,
    finished_at timestamp without time zone
);

CREATE SEQUENCE public.battle_rooms_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.battle_rooms_id_seq OWNED BY public.battle_rooms.id;

CREATE TABLE public.battle_rooms_lobby (
    id integer NOT NULL,
    mode public.battle_room_mode NOT NULL,
    status public.battle_room_lifecycle NOT NULL,
    owner_user_id integer NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.battle_rooms_lobby_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.battle_rooms_lobby_id_seq OWNED BY public.battle_rooms_lobby.id;

CREATE TABLE public.betting_markets (
    id integer NOT NULL,
    match_type character varying(32) NOT NULL,
    match_id character varying(64) NOT NULL,
    status public.betstatus NOT NULL,
    winner_ref character varying(64),
    opens_at timestamp without time zone NOT NULL,
    locks_at timestamp without time zone,
    settled_at timestamp without time zone,
    house_edge_pct double precision NOT NULL,
    total_pool numeric(14,2) NOT NULL,
    side_a_pool numeric(14,2) NOT NULL,
    side_b_pool numeric(14,2) NOT NULL
);

CREATE SEQUENCE public.betting_markets_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.betting_markets_id_seq OWNED BY public.betting_markets.id;

CREATE TABLE public.bids (
    id integer NOT NULL,
    request_id character varying,
    auction_id integer,
    lot_id integer,
    bidder_id integer NOT NULL,
    amount numeric(12,2) NOT NULL,
    created_at timestamp without time zone,
    CONSTRAINT ck_bid_amount_positive CHECK ((amount > (0)::numeric))
);

CREATE SEQUENCE public.bids_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.bids_id_seq OWNED BY public.bids.id;

CREATE TABLE public.chat_messages (
    id integer NOT NULL,
    sender_id integer NOT NULL,
    recipient_id integer,
    text character varying NOT NULL,
    channel character varying(20) NOT NULL,
    created_at timestamp without time zone
);

CREATE SEQUENCE public.chat_messages_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.chat_messages_id_seq OWNED BY public.chat_messages.id;

CREATE TABLE public.clan_activity_log (
    id integer NOT NULL,
    clan_id integer NOT NULL,
    actor_user_id integer,
    action_type character varying(64) NOT NULL,
    payload_json json NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.clan_activity_log_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.clan_activity_log_id_seq OWNED BY public.clan_activity_log.id;

CREATE TABLE public.clan_applications (
    id integer NOT NULL,
    clan_id integer NOT NULL,
    user_id integer NOT NULL,
    message text,
    city_name character varying(128),
    playstyle character varying(64),
    availability_text character varying(256),
    status public.application_status NOT NULL,
    reviewed_by integer,
    reviewed_at timestamp without time zone,
    decision_note text,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.clan_applications_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.clan_applications_id_seq OWNED BY public.clan_applications.id;

CREATE TABLE public.clan_chat_messages (
    id integer NOT NULL,
    clan_id integer NOT NULL,
    sender_user_id integer,
    message_type character varying(16) NOT NULL,
    content text NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.clan_chat_messages_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.clan_chat_messages_id_seq OWNED BY public.clan_chat_messages.id;

CREATE TABLE public.clan_meetup_participants (
    id integer NOT NULL,
    meetup_id integer NOT NULL,
    user_id integer NOT NULL,
    verified_at timestamp without time zone NOT NULL,
    verification_method character varying(32)
);

CREATE SEQUENCE public.clan_meetup_participants_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.clan_meetup_participants_id_seq OWNED BY public.clan_meetup_participants.id;

CREATE TABLE public.clan_meetups (
    id integer NOT NULL,
    clan_id integer NOT NULL,
    title character varying(128) NOT NULL,
    description text,
    city_name character varying(128),
    scheduled_at timestamp without time zone,
    created_by integer NOT NULL,
    status public.meetup_status NOT NULL,
    qr_secret character varying(64),
    qr_expires_at timestamp without time zone,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.clan_meetups_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.clan_meetups_id_seq OWNED BY public.clan_meetups.id;

CREATE TABLE public.clan_members (
    id integer NOT NULL,
    clan_id integer NOT NULL,
    user_id integer NOT NULL,
    role public.clan_role NOT NULL,
    nickname character varying(64),
    trust_level integer NOT NULL,
    trust_points integer NOT NULL,
    contribution_score integer NOT NULL,
    can_manage_members boolean,
    can_manage_storage boolean,
    can_withdraw_storage boolean,
    can_craft_storage boolean,
    can_manage_chat boolean,
    can_manage_events boolean,
    can_manage_recruitment boolean,
    joined_at timestamp without time zone NOT NULL,
    last_active_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.clan_members_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.clan_members_id_seq OWNED BY public.clan_members.id;

CREATE TABLE public.clan_storage_items (
    id integer NOT NULL,
    clan_id integer NOT NULL,
    item_type character varying(32) NOT NULL,
    item_id integer NOT NULL,
    quantity integer NOT NULL,
    reserved_quantity integer NOT NULL,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    CONSTRAINT ck_storage_qty_positive CHECK ((quantity >= 0)),
    CONSTRAINT ck_storage_reserve_positive CHECK ((reserved_quantity >= 0))
);

CREATE SEQUENCE public.clan_storage_items_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.clan_storage_items_id_seq OWNED BY public.clan_storage_items.id;

CREATE TABLE public.clan_storage_transactions (
    id integer NOT NULL,
    clan_id integer NOT NULL,
    actor_user_id integer,
    action_type public.storage_action NOT NULL,
    item_type character varying(32) NOT NULL,
    item_id integer NOT NULL,
    quantity integer NOT NULL,
    note character varying(256),
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.clan_storage_transactions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.clan_storage_transactions_id_seq OWNED BY public.clan_storage_transactions.id;

CREATE TABLE public.clans (
    id integer NOT NULL,
    name character varying(64) NOT NULL,
    slug character varying(80) NOT NULL,
    description text,
    emblem_path character varying(256),
    country_code character varying(4) NOT NULL,
    region_name character varying(128),
    city_name character varying(128),
    district_name character varying(128),
    language character varying(8),
    clan_type public.clan_type NOT NULL,
    clan_mode public.clan_mode NOT NULL,
    offline_friendly boolean,
    recruitment_mode public.recruitment_mode NOT NULL,
    level integer NOT NULL,
    experience integer NOT NULL,
    reputation integer NOT NULL,
    treasury_currency numeric(14,2) NOT NULL,
    member_limit integer NOT NULL,
    owner_id integer,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    disbanded_at timestamp without time zone
);

CREATE SEQUENCE public.clans_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.clans_id_seq OWNED BY public.clans.id;

CREATE TABLE public.combat_v2_battle_checkpoints (
    id bigint NOT NULL,
    battle_id bigint NOT NULL,
    tick integer NOT NULL,
    seq_after bigint NOT NULL,
    created_at timestamp without time zone NOT NULL,
    combatant_states_json jsonb NOT NULL,
    arena_state_json jsonb NOT NULL,
    metadata_json jsonb NOT NULL,
    checkpoint_schema_version integer DEFAULT 0 NOT NULL
);

CREATE SEQUENCE public.combat_v2_battle_checkpoints_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.combat_v2_battle_checkpoints_id_seq OWNED BY public.combat_v2_battle_checkpoints.id;

CREATE TABLE public.combat_v2_battle_events (
    id bigint NOT NULL,
    battle_id bigint NOT NULL,
    seq bigint NOT NULL,
    tick integer NOT NULL,
    time_ms integer NOT NULL,
    phase character varying(24) NOT NULL,
    event_type character varying(40) NOT NULL,
    actor_combatant_id character varying(64),
    primary_target_combatant_id character varying(64),
    position_x_cm integer,
    position_z_cm integer,
    facing_deg integer,
    importance integer NOT NULL,
    created_at timestamp without time zone NOT NULL,
    target_ids_json jsonb NOT NULL,
    cinematic_tags_json jsonb NOT NULL,
    presentation_hints_json jsonb NOT NULL,
    payload_json jsonb NOT NULL,
    event_schema_version integer DEFAULT 0 NOT NULL
);

CREATE SEQUENCE public.combat_v2_battle_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.combat_v2_battle_events_id_seq OWNED BY public.combat_v2_battle_events.id;

CREATE TABLE public.combat_v2_battle_participants (
    id bigint NOT NULL,
    battle_id bigint NOT NULL,
    combatant_id character varying(64) NOT NULL,
    hero_id integer NOT NULL,
    user_id integer NOT NULL,
    team_id character varying(1) NOT NULL,
    slot_index integer NOT NULL,
    display_name character varying(120) NOT NULL,
    primary_role character varying(32) NOT NULL,
    secondary_role character varying(32),
    spawn_x_cm integer NOT NULL,
    spawn_z_cm integer NOT NULL,
    spawn_facing_deg integer NOT NULL,
    created_at timestamp without time zone NOT NULL,
    snapshot_json jsonb NOT NULL
);

CREATE SEQUENCE public.combat_v2_battle_participants_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.combat_v2_battle_participants_id_seq OWNED BY public.combat_v2_battle_participants.id;

CREATE TABLE public.combat_v2_battles (
    id bigint NOT NULL,
    battle_uuid character varying(36) NOT NULL,
    room_id integer,
    mode character varying(32) NOT NULL,
    arena_id character varying(64) NOT NULL,
    status character varying(16) NOT NULL,
    sim_version character varying(32) NOT NULL,
    event_schema_version integer NOT NULL,
    replay_schema_version integer NOT NULL,
    tick_rate integer NOT NULL,
    seed_fingerprint character varying(64) NOT NULL,
    snapshot_checksum character varying(64) NOT NULL,
    winner_team character varying(8),
    total_ticks integer NOT NULL,
    total_events integer NOT NULL,
    created_at timestamp without time zone NOT NULL,
    started_at timestamp without time zone,
    finished_at timestamp without time zone,
    summary_json jsonb NOT NULL,
    engine_version character varying(64) DEFAULT 'legacy-unversioned'::character varying NOT NULL,
    checkpoint_schema_version integer DEFAULT 0 NOT NULL,
    arena_schema_version integer DEFAULT 0 NOT NULL,
    arena_checksum character varying(80) DEFAULT ''::character varying NOT NULL
);

CREATE SEQUENCE public.combat_v2_battles_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.combat_v2_battles_id_seq OWNED BY public.combat_v2_battles.id;

CREATE TABLE public.combat_v2_replay_manifests (
    id bigint NOT NULL,
    battle_id bigint NOT NULL,
    battle_uuid character varying(36) NOT NULL,
    room_id integer,
    schema_version integer NOT NULL,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    initial_state_json jsonb NOT NULL,
    manifest_json jsonb NOT NULL,
    presentation_defaults_json jsonb NOT NULL,
    replay_schema_version integer DEFAULT 0 NOT NULL,
    event_schema_version integer DEFAULT 0 NOT NULL,
    checkpoint_schema_version integer DEFAULT 0 NOT NULL,
    engine_version character varying(64) DEFAULT 'legacy-unversioned'::character varying NOT NULL,
    arena_schema_version integer DEFAULT 0 NOT NULL,
    arena_checksum character varying(80) DEFAULT ''::character varying NOT NULL
);

CREATE SEQUENCE public.combat_v2_replay_manifests_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.combat_v2_replay_manifests_id_seq OWNED BY public.combat_v2_replay_manifests.id;

CREATE TABLE public.craft_admin_actions (
    id integer NOT NULL,
    action_key character varying(160) NOT NULL,
    action_type character varying(32) NOT NULL,
    target_id integer NOT NULL,
    actor_user_id integer NOT NULL,
    status character varying(16) DEFAULT 'COMPLETED'::character varying NOT NULL,
    result_snapshot json DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE SEQUENCE public.craft_admin_actions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.craft_admin_actions_id_seq OWNED BY public.craft_admin_actions.id;

CREATE TABLE public.craft_completion_journal (
    id integer NOT NULL,
    craft_job_id integer NOT NULL,
    operation_key character varying(128) NOT NULL,
    status character varying(16) DEFAULT 'COMPLETED'::character varying NOT NULL,
    output_count integer DEFAULT 0 NOT NULL,
    attempt_count integer DEFAULT 1 NOT NULL,
    completed_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    failure_code character varying(64),
    failure_detail character varying(512)
);

CREATE SEQUENCE public.craft_completion_journal_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.craft_completion_journal_id_seq OWNED BY public.craft_completion_journal.id;

CREATE TABLE public.craft_disenchant_journal (
    id integer NOT NULL,
    user_id integer NOT NULL,
    source_item_instance_id integer NOT NULL,
    operation_key character varying(128) NOT NULL,
    policy_code character varying(64) DEFAULT 'recipe_inputs_half_v1'::character varying NOT NULL,
    output_snapshot json DEFAULT '{}'::jsonb NOT NULL,
    status character varying(16) DEFAULT 'COMPLETED'::character varying NOT NULL,
    completed_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE SEQUENCE public.craft_disenchant_journal_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.craft_disenchant_journal_id_seq OWNED BY public.craft_disenchant_journal.id;

CREATE TABLE public.craft_input_reservations (
    id integer NOT NULL,
    craft_job_id integer NOT NULL,
    requested_item_instance_id integer NOT NULL,
    reserved_item_instance_id integer NOT NULL,
    owner_user_id integer NOT NULL,
    quantity integer NOT NULL,
    expected_version integer NOT NULL,
    state character varying(16) DEFAULT 'RESERVED'::character varying NOT NULL,
    source_stack_split boolean DEFAULT false NOT NULL,
    consumed_at timestamp without time zone,
    released_at timestamp without time zone,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT ck_craft_input_quantity_positive CHECK ((quantity > 0)),
    CONSTRAINT ck_craft_input_state CHECK (((state)::text = ANY (ARRAY[('RESERVED'::character varying)::text, ('CONSUMED'::character varying)::text, ('RELEASED'::character varying)::text])))
);

CREATE SEQUENCE public.craft_input_reservations_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.craft_input_reservations_id_seq OWNED BY public.craft_input_reservations.id;

CREATE TABLE public.craft_outbox (
    id integer NOT NULL,
    craft_job_id integer,
    user_id integer NOT NULL,
    event_type character varying(48) NOT NULL,
    business_key character varying(160) NOT NULL,
    payload json DEFAULT '{}'::jsonb NOT NULL,
    delivered_at timestamp without time zone,
    attempts integer DEFAULT 0 NOT NULL,
    last_error character varying(512),
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    state character varying(16) DEFAULT 'PENDING'::character varying NOT NULL,
    lease_owner character varying(128),
    lease_acquired_at timestamp without time zone,
    lease_expires_at timestamp without time zone,
    next_attempt_at timestamp without time zone,
    max_attempts integer DEFAULT 10 NOT NULL,
    dead_letter_reason character varying(512),
    publish_timeout_ms integer DEFAULT 5000 NOT NULL,
    CONSTRAINT ck_craft_outbox_max_attempts_positive CHECK ((max_attempts >= 1)),
    CONSTRAINT ck_craft_outbox_state CHECK (((state)::text = ANY (ARRAY[('PENDING'::character varying)::text, ('IN_FLIGHT'::character varying)::text, ('DELIVERED'::character varying)::text, ('DEAD_LETTER'::character varying)::text])))
);

CREATE SEQUENCE public.craft_outbox_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.craft_outbox_id_seq OWNED BY public.craft_outbox.id;

CREATE TABLE public.craft_outputs (
    id integer NOT NULL,
    craft_job_id integer NOT NULL,
    output_index integer NOT NULL,
    item_instance_id integer NOT NULL,
    template_item_id integer NOT NULL,
    quantity integer DEFAULT 1 NOT NULL,
    location_type character varying(16) DEFAULT 'WAREHOUSE'::character varying NOT NULL,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT ck_craft_output_location CHECK (((location_type)::text = ANY (ARRAY[('WAREHOUSE'::character varying)::text, ('OVERFLOW'::character varying)::text]))),
    CONSTRAINT ck_craft_output_quantity_positive CHECK ((quantity > 0))
);

CREATE SEQUENCE public.craft_outputs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.craft_outputs_id_seq OWNED BY public.craft_outputs.id;

CREATE TABLE public.craft_queue (
    id integer NOT NULL,
    user_id integer,
    recipe_id integer,
    ready_at timestamp without time zone,
    operation_key character varying(128),
    request_fingerprint character varying(128),
    queue_version integer DEFAULT 1 NOT NULL,
    status character varying(32) DEFAULT 'PENDING'::character varying NOT NULL,
    recipe_version character varying(64) DEFAULT 'catalog_v1'::character varying NOT NULL,
    recipe_policy_code character varying(64) DEFAULT 'canonical_craft_v1'::character varying NOT NULL,
    recipe_snapshot json DEFAULT '{}'::jsonb NOT NULL,
    input_snapshot json DEFAULT '[]'::jsonb NOT NULL,
    output_snapshot json DEFAULT '[]'::jsonb NOT NULL,
    resource_cost_snapshot json DEFAULT '[]'::jsonb NOT NULL,
    started_at timestamp without time zone,
    completes_at timestamp without time zone,
    completed_at timestamp without time zone,
    cancelled_at timestamp without time zone,
    attempt_count integer DEFAULT 0 NOT NULL,
    failure_code character varying(64),
    failure_detail character varying(512),
    max_attempts integer DEFAULT 5 NOT NULL,
    next_attempt_at timestamp without time zone,
    retry_exhausted_at timestamp without time zone,
    failure_classification character varying(32),
    last_failure_at timestamp without time zone,
    failure_history json DEFAULT '[]'::jsonb NOT NULL,
    claim_owner character varying(128),
    claim_acquired_at timestamp without time zone,
    claim_expires_at timestamp without time zone,
    CONSTRAINT ck_craft_queue_max_attempts_positive CHECK ((max_attempts >= 1)),
    CONSTRAINT ck_craft_queue_status CHECK (((status)::text = ANY (ARRAY[('PENDING'::character varying)::text, ('IN_PROGRESS'::character varying)::text, ('COMPLETION_PENDING'::character varying)::text, ('COMPLETED'::character varying)::text, ('CANCELLED'::character varying)::text, ('FAILED_RETRYABLE'::character varying)::text, ('FAILED_TERMINAL'::character varying)::text, ('QUARANTINED'::character varying)::text])))
);

CREATE SEQUENCE public.craft_queue_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.craft_queue_id_seq OWNED BY public.craft_queue.id;

CREATE TABLE public.craft_recipe_resources (
    id integer NOT NULL,
    recipe_id integer NOT NULL,
    resource_id integer NOT NULL,
    item_template_id integer,
    quantity integer NOT NULL,
    type character varying(8) NOT NULL
);

CREATE SEQUENCE public.craft_recipe_resources_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.craft_recipe_resources_id_seq OWNED BY public.craft_recipe_resources.id;

CREATE TABLE public.craft_recipes (
    id integer NOT NULL,
    name character varying,
    item_type character varying NOT NULL,
    grade integer,
    boss_id integer,
    drop_chance double precision,
    craft_time_sec integer,
    result_item_id integer
);

CREATE SEQUENCE public.craft_recipes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.craft_recipes_id_seq OWNED BY public.craft_recipes.id;

CREATE TABLE public.craft_resource_effects (
    id integer NOT NULL,
    craft_job_id integer NOT NULL,
    user_id integer NOT NULL,
    resource_id integer NOT NULL,
    amount numeric(12,2) NOT NULL,
    effect_type character varying(16) NOT NULL,
    effect_key character varying(160) NOT NULL,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE SEQUENCE public.craft_resource_effects_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.craft_resource_effects_id_seq OWNED BY public.craft_resource_effects.id;

CREATE TABLE public.crafted_items (
    id integer NOT NULL,
    user_id integer,
    result_item_id integer,
    item_type character varying,
    grade integer,
    is_mutated boolean,
    recipe_id integer NOT NULL,
    created_at timestamp without time zone NOT NULL,
    output_item_instance_id integer,
    source_craft_job_id integer,
    disenchant_at timestamp without time zone
);

CREATE SEQUENCE public.crafted_items_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.crafted_items_id_seq OWNED BY public.crafted_items.id;

CREATE TABLE public.currency_purchases (
    id integer NOT NULL,
    user_id integer NOT NULL,
    package_id character varying(32) NOT NULL,
    stripe_payment_intent character varying(128),
    stripe_charge_id character varying(128),
    amount_usd numeric(8,2) NOT NULL,
    gold_granted integer NOT NULL,
    bonus_gold integer NOT NULL,
    status public.purchasestatus NOT NULL,
    created_at timestamp without time zone NOT NULL,
    completed_at timestamp without time zone
);

CREATE SEQUENCE public.currency_purchases_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.currency_purchases_id_seq OWNED BY public.currency_purchases.id;

CREATE TABLE public.currency_transactions (
    id integer NOT NULL,
    user_id integer NOT NULL,
    amount numeric(12,2) NOT NULL,
    type character varying(64) NOT NULL,
    reference_id integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE SEQUENCE public.currency_transactions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.currency_transactions_id_seq OWNED BY public.currency_transactions.id;

CREATE TABLE public.daily_quest_templates (
    id integer NOT NULL,
    code character varying(64) NOT NULL,
    title character varying(128) NOT NULL,
    description text NOT NULL,
    category public.questcategory NOT NULL,
    frequency public.questfrequency NOT NULL,
    task json NOT NULL,
    rewards json NOT NULL,
    xp_reward integer NOT NULL,
    is_active boolean NOT NULL
);

CREATE SEQUENCE public.daily_quest_templates_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.daily_quest_templates_id_seq OWNED BY public.daily_quest_templates.id;

CREATE TABLE public.equipment (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    item_id integer NOT NULL,
    item_instance_id integer,
    slot character varying NOT NULL
);

CREATE SEQUENCE public.equipment_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.equipment_id_seq OWNED BY public.equipment.id;

CREATE TABLE public.event_definitions (
    id integer NOT NULL,
    name character varying NOT NULL,
    schedule_cron character varying NOT NULL,
    duration_sec integer NOT NULL,
    rewards json
);

CREATE SEQUENCE public.event_definitions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.event_definitions_id_seq OWNED BY public.event_definitions.id;

CREATE TABLE public.event_instances (
    id integer NOT NULL,
    definition_id integer NOT NULL,
    start_time timestamp without time zone NOT NULL,
    end_time timestamp without time zone NOT NULL,
    status character varying,
    participants json,
    completed_at timestamp without time zone
);

CREATE SEQUENCE public.event_instances_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.event_instances_id_seq OWNED BY public.event_instances.id;

CREATE TABLE public.hero_body_parts (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    part_name character varying(20) NOT NULL,
    max_hp integer NOT NULL,
    current_hp integer NOT NULL,
    armor integer NOT NULL,
    status public.body_part_status NOT NULL,
    updated_at timestamp without time zone NOT NULL
);

COMMENT ON COLUMN public.hero_body_parts.part_name IS 'head, torso, left_arm, right_arm, left_leg, right_leg';

CREATE SEQUENCE public.hero_body_parts_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_body_parts_id_seq OWNED BY public.hero_body_parts.id;

CREATE TABLE public.hero_combat_stats (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    total_kills integer NOT NULL,
    boss_kills integer NOT NULL,
    arena_wins integer NOT NULL,
    battles integer NOT NULL,
    damage_dealt integer NOT NULL,
    damage_taken integer NOT NULL,
    last_battle_at timestamp without time zone
);

CREATE SEQUENCE public.hero_combat_stats_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_combat_stats_id_seq OWNED BY public.hero_combat_stats.id;

CREATE TABLE public.hero_generation_layers (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    layer_index integer NOT NULL,
    success boolean NOT NULL,
    success_rate_used double precision NOT NULL,
    roll_value double precision NOT NULL,
    payload_json text
);

COMMENT ON COLUMN public.hero_generation_layers.layer_index IS '1-based generation layer (1..10)';

COMMENT ON COLUMN public.hero_generation_layers.success_rate_used IS 'The success probability applied at this layer';

COMMENT ON COLUMN public.hero_generation_layers.roll_value IS 'Raw RNG roll result (0.0..1.0)';

COMMENT ON COLUMN public.hero_generation_layers.payload_json IS 'JSON blob with layer-specific generation data';

CREATE SEQUENCE public.hero_generation_layers_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_generation_layers_id_seq OWNED BY public.hero_generation_layers.id;

CREATE TABLE public.hero_heal_orders (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    user_id integer NOT NULL,
    part_name character varying(32) NOT NULL,
    severity character varying(32) NOT NULL,
    heal_duration_sec integer NOT NULL,
    started_at timestamp without time zone NOT NULL,
    completes_at timestamp without time zone NOT NULL,
    gold_spent numeric(10,2) NOT NULL,
    status public.healstatus NOT NULL,
    completed_at timestamp without time zone
);

CREATE SEQUENCE public.hero_heal_orders_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_heal_orders_id_seq OWNED BY public.hero_heal_orders.id;

CREATE TABLE public.hero_hidden_traits (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    trait_code character varying(60) NOT NULL,
    trait_value double precision NOT NULL
);

COMMENT ON COLUMN public.hero_hidden_traits.trait_code IS 'Machine key, e.g. ''crit_affinity'', ''pain_threshold''';

CREATE SEQUENCE public.hero_hidden_traits_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_hidden_traits_id_seq OWNED BY public.hero_hidden_traits.id;

CREATE TABLE public.hero_history (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    event_type character varying(50) NOT NULL,
    event_data text,
    created_at timestamp without time zone NOT NULL
);

COMMENT ON COLUMN public.hero_history.event_type IS 'e.g. ''created'',''skill_gained'',''killed'',''absorbed''';

COMMENT ON COLUMN public.hero_history.event_data IS 'JSON payload with event details';

CREATE SEQUENCE public.hero_history_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_history_id_seq OWNED BY public.hero_history.id;

CREATE TABLE public.hero_orders (
    id integer NOT NULL,
    room_id integer NOT NULL,
    user_id integer NOT NULL,
    hero_id integer NOT NULL,
    stance public.hero_stance NOT NULL,
    primary_action character varying(64) NOT NULL,
    primary_target character varying(128),
    fallback_rule character varying(256),
    reactive_trigger character varying(256)
);

CREATE SEQUENCE public.hero_orders_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_orders_id_seq OWNED BY public.hero_orders.id;

CREATE TABLE public.hero_pair_trust (
    id integer NOT NULL,
    hero_a_id integer NOT NULL,
    hero_b_id integer NOT NULL,
    trust_points integer NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    CONSTRAINT ck_hero_pair_trust_order CHECK ((hero_a_id < hero_b_id))
);

CREATE SEQUENCE public.hero_pair_trust_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_pair_trust_id_seq OWNED BY public.hero_pair_trust.id;

CREATE TABLE public.hero_perks (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    perk_id integer NOT NULL,
    level integer NOT NULL,
    is_active boolean NOT NULL,
    payload_json text
);

CREATE SEQUENCE public.hero_perks_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_perks_id_seq OWNED BY public.hero_perks.id;

CREATE TABLE public.hero_resurrection_events (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    artifact_used character varying(120) NOT NULL,
    revived_at timestamp without time zone NOT NULL,
    side_effects_json text,
    condition_before public.hero_condition NOT NULL,
    condition_after public.hero_condition NOT NULL,
    hp_restored_to integer NOT NULL
);

COMMENT ON COLUMN public.hero_resurrection_events.artifact_used IS 'e.g. ''phoenix_core'', ''heart_of_reversal''';

COMMENT ON COLUMN public.hero_resurrection_events.side_effects_json IS 'JSON array of side effects applied';

CREATE SEQUENCE public.hero_resurrection_events_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_resurrection_events_id_seq OWNED BY public.hero_resurrection_events.id;

CREATE TABLE public.hero_skill_effects (
    id integer NOT NULL,
    hero_skill_id integer NOT NULL,
    effect_type character varying(60) NOT NULL,
    effect_target character varying(60) NOT NULL,
    effect_value double precision NOT NULL,
    effect_scaling_json text
);

COMMENT ON COLUMN public.hero_skill_effects.effect_type IS 'e.g. ''damage'', ''heal'', ''stun'', ''dot'', ''buff'', ''drain''';

COMMENT ON COLUMN public.hero_skill_effects.effect_target IS 'e.g. ''health'', ''stamina'', ''defense'', ''speed''';

COMMENT ON COLUMN public.hero_skill_effects.effect_scaling_json IS 'JSON: scaling rules, stat weights, etc.';

CREATE SEQUENCE public.hero_skill_effects_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_skill_effects_id_seq OWNED BY public.hero_skill_effects.id;

CREATE TABLE public.hero_skills (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    skill_code character varying(80) NOT NULL,
    generation_level integer NOT NULL,
    cost_generation_level integer NOT NULL,
    power_value integer NOT NULL,
    duration_value double precision NOT NULL,
    cooldown_value double precision NOT NULL,
    stamina_cost_value integer NOT NULL,
    radius_value double precision NOT NULL,
    upgrade_count integer NOT NULL,
    source_type public.skill_source_type NOT NULL,
    slot_index integer NOT NULL,
    is_signature boolean NOT NULL,
    payload_json text
);

COMMENT ON COLUMN public.hero_skills.generation_level IS 'Gen layer that granted this skill';

COMMENT ON COLUMN public.hero_skills.cost_generation_level IS 'Gen layer that set cost params';

COMMENT ON COLUMN public.hero_skills.slot_index IS 'Skill bar slot (0-based)';

COMMENT ON COLUMN public.hero_skills.is_signature IS 'True → hero''s defining skill';

COMMENT ON COLUMN public.hero_skills.payload_json IS 'JSON blob for instance-specific overrides';

CREATE SEQUENCE public.hero_skills_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_skills_id_seq OWNED BY public.hero_skills.id;

CREATE TABLE public.hero_stats (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    health integer NOT NULL,
    stamina integer NOT NULL,
    defense integer NOT NULL,
    vision integer NOT NULL,
    speed integer NOT NULL,
    agility integer NOT NULL,
    luck integer NOT NULL,
    willpower integer NOT NULL
);

CREATE SEQUENCE public.hero_stats_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_stats_id_seq OWNED BY public.hero_stats.id;

CREATE TABLE public.hero_tags (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    tag_code character varying(60) NOT NULL,
    tag_group character varying(40) NOT NULL,
    tag_value double precision
);

COMMENT ON COLUMN public.hero_tags.tag_code IS 'Machine code, e.g. ''aggressive'', ''tactical''';

COMMENT ON COLUMN public.hero_tags.tag_group IS 'Category: ''personality'', ''combat_style'', ''affinity''';

COMMENT ON COLUMN public.hero_tags.tag_value IS 'Optional numeric weight / magnitude';

CREATE SEQUENCE public.hero_tags_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_tags_id_seq OWNED BY public.hero_tags.id;

CREATE TABLE public.hero_titles (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    title_code character varying(60) NOT NULL,
    title_name character varying(120) NOT NULL,
    awarded_at timestamp without time zone NOT NULL,
    source character varying(120)
);

COMMENT ON COLUMN public.hero_titles.title_code IS 'Machine key, e.g. ''the_slayer''';

COMMENT ON COLUMN public.hero_titles.title_name IS 'Display name, e.g. ''The Slayer''';

COMMENT ON COLUMN public.hero_titles.source IS 'How earned: ''kills:100'', ''arena_wins:50'', etc.';

CREATE SEQUENCE public.hero_titles_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hero_titles_id_seq OWNED BY public.hero_titles.id;

CREATE TABLE public.heroes (
    id integer NOT NULL,
    owner_id integer NOT NULL,
    name character varying(100) NOT NULL,
    generation_seed character varying(64),
    generation_version integer NOT NULL,
    hero_generation_level integer NOT NULL,
    primary_role public.hero_role NOT NULL,
    secondary_role public.hero_role,
    hero_coherence double precision NOT NULL,
    stability double precision NOT NULL,
    control_susceptibility double precision NOT NULL,
    transfer_conductivity double precision NOT NULL,
    execution_resonance double precision NOT NULL,
    affinity_bias double precision NOT NULL,
    current_hp integer NOT NULL,
    max_hp_override integer,
    condition public.hero_condition NOT NULL,
    resurrection_count integer NOT NULL,
    is_dead boolean,
    dead_at timestamp without time zone,
    death_cause character varying(200),
    is_permadead boolean,
    total_kills integer NOT NULL,
    total_deaths integer NOT NULL,
    total_absorbed integer NOT NULL,
    is_on_auction boolean,
    locale character varying(5) NOT NULL,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    is_deleted boolean,
    deleted_at timestamp without time zone,
    resurrect_before timestamp without time zone
);

COMMENT ON COLUMN public.heroes.generation_seed IS 'Hex seed used during hero generation';

COMMENT ON COLUMN public.heroes.generation_version IS 'Algorithm version that created this hero';

COMMENT ON COLUMN public.heroes.hero_generation_level IS 'Highest completed generation layer (1-10)';

COMMENT ON COLUMN public.heroes.primary_role IS 'Determines base skill pool and stat curves';

COMMENT ON COLUMN public.heroes.secondary_role IS 'Optional hybrid role unlocked at higher gen layers';

COMMENT ON COLUMN public.heroes.hero_coherence IS 'Internal consistency; affects skill synergy scaling';

COMMENT ON COLUMN public.heroes.stability IS 'Resistance to condition decay over time';

COMMENT ON COLUMN public.heroes.control_susceptibility IS 'Vulnerability to crowd-control effects (lower = more resistant)';

COMMENT ON COLUMN public.heroes.transfer_conductivity IS 'Efficiency of drain/transfer effects applied to this hero';

COMMENT ON COLUMN public.heroes.execution_resonance IS 'Bonus multiplier on kill-trigger effects';

COMMENT ON COLUMN public.heroes.affinity_bias IS 'Temperament axis -1.0 … +1.0';

COMMENT ON COLUMN public.heroes.max_hp_override IS 'Manual cap; NULL → use derived from stats';

COMMENT ON COLUMN public.heroes.condition IS 'Overall hero health state';

COMMENT ON COLUMN public.heroes.resurrection_count IS 'Times this hero has been revived';

COMMENT ON COLUMN public.heroes.death_cause IS 'e.g. ''killed_by:hero:42'', ''permadeath:arena''';

COMMENT ON COLUMN public.heroes.is_permadead IS 'True → hero cannot be revived';

COMMENT ON COLUMN public.heroes.total_absorbed IS 'Times kill-absorb triggered';

CREATE SEQUENCE public.heroes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.heroes_id_seq OWNED BY public.heroes.id;

CREATE TABLE public.inventory_slots (
    id integer NOT NULL,
    user_id integer NOT NULL,
    slot_index integer NOT NULL,
    item_instance_id integer,
    updated_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.inventory_slots_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.inventory_slots_id_seq OWNED BY public.inventory_slots.id;

CREATE TABLE public.item_instances (
    id integer NOT NULL,
    owner_user_id integer NOT NULL,
    template_item_id integer NOT NULL,
    stack_qty integer NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.item_instances_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.item_instances_id_seq OWNED BY public.item_instances.id;

CREATE TABLE public.item_ownership (
    id integer NOT NULL,
    item_instance_id integer NOT NULL,
    owner_user_id integer NOT NULL,
    location_type character varying(32) DEFAULT 'WAREHOUSE'::character varying NOT NULL,
    hero_id integer,
    equipment_slot character varying(64),
    warehouse_x integer,
    warehouse_y integer,
    auction_id integer,
    auction_lot_id integer,
    craft_job_id integer,
    version integer DEFAULT 1 NOT NULL,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    provenance_snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT ck_item_ownership_auction_exclusive CHECK ((((location_type)::text <> 'AUCTION_ESCROW'::text) OR ((hero_id IS NULL) AND (equipment_slot IS NULL) AND (warehouse_x IS NULL) AND (warehouse_y IS NULL) AND (craft_job_id IS NULL) AND ((auction_id IS NOT NULL) <> (auction_lot_id IS NOT NULL))))),
    CONSTRAINT ck_item_ownership_craft_exclusive CHECK ((((location_type)::text <> 'CRAFT_RESERVED'::text) OR ((hero_id IS NULL) AND (equipment_slot IS NULL) AND (warehouse_x IS NULL) AND (warehouse_y IS NULL) AND (auction_id IS NULL) AND (auction_lot_id IS NULL) AND (craft_job_id IS NOT NULL)))),
    CONSTRAINT ck_item_ownership_equipped_exclusive CHECK ((((location_type)::text <> 'EQUIPPED'::text) OR ((hero_id IS NOT NULL) AND (equipment_slot IS NOT NULL) AND (warehouse_x IS NULL) AND (warehouse_y IS NULL) AND (auction_id IS NULL) AND (auction_lot_id IS NULL) AND (craft_job_id IS NULL)))),
    CONSTRAINT ck_item_ownership_grid_nonnegative CHECK ((((warehouse_x IS NULL) AND (warehouse_y IS NULL)) OR ((warehouse_x >= 0) AND (warehouse_y >= 0)))),
    CONSTRAINT ck_item_ownership_location_type CHECK (((location_type)::text = ANY (ARRAY[('WAREHOUSE'::character varying)::text, ('EQUIPPED'::character varying)::text, ('AUCTION_ESCROW'::character varying)::text, ('CRAFT_RESERVED'::character varying)::text, ('CONSUMED'::character varying)::text, ('DELETED'::character varying)::text, ('QUARANTINED'::character varying)::text]))),
    CONSTRAINT ck_item_ownership_terminal_exclusive CHECK ((((location_type)::text <> ALL (ARRAY[('CONSUMED'::character varying)::text, ('DELETED'::character varying)::text, ('QUARANTINED'::character varying)::text])) OR ((hero_id IS NULL) AND (equipment_slot IS NULL) AND (warehouse_x IS NULL) AND (warehouse_y IS NULL) AND (auction_id IS NULL) AND (auction_lot_id IS NULL) AND (craft_job_id IS NULL)))),
    CONSTRAINT ck_item_ownership_version_positive CHECK ((version >= 1)),
    CONSTRAINT ck_item_ownership_warehouse_exclusive CHECK ((((location_type)::text <> 'WAREHOUSE'::text) OR ((hero_id IS NULL) AND (equipment_slot IS NULL) AND (auction_id IS NULL) AND (auction_lot_id IS NULL) AND (craft_job_id IS NULL))))
);

CREATE SEQUENCE public.item_ownership_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.item_ownership_id_seq OWNED BY public.item_ownership.id;

CREATE TABLE public.item_ownership_migration_conflicts (
    id integer NOT NULL,
    item_instance_id integer,
    user_id integer,
    conflict_type character varying(64) NOT NULL,
    details json NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.item_ownership_migration_conflicts_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.item_ownership_migration_conflicts_id_seq OWNED BY public.item_ownership_migration_conflicts.id;

CREATE TABLE public.items (
    id integer NOT NULL,
    name character varying NOT NULL,
    description text,
    type public.itemtype NOT NULL,
    bonus_strength integer,
    bonus_agility integer,
    bonus_intelligence integer,
    bonus_endurance integer,
    bonus_speed integer,
    bonus_health integer,
    bonus_defense integer,
    bonus_luck integer,
    slot_type character varying NOT NULL
);

CREATE SEQUENCE public.items_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.items_id_seq OWNED BY public.items.id;

CREATE TABLE public.leaderboard (
    user_id integer NOT NULL,
    rating numeric(8,2),
    wins integer,
    losses integer
);

CREATE TABLE public.live_battle_event_logs (
    id bigint NOT NULL,
    session_id bigint NOT NULL,
    tick integer NOT NULL,
    event_type character varying(32) NOT NULL,
    source_hero_id integer,
    target_hero_id integer,
    position_x double precision,
    position_z double precision,
    payload json DEFAULT '{}'::json NOT NULL,
    created_at timestamp with time zone DEFAULT now()
);

CREATE SEQUENCE public.live_battle_event_logs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.live_battle_event_logs_id_seq OWNED BY public.live_battle_event_logs.id;

CREATE TABLE public.live_battle_hero_results (
    id bigint NOT NULL,
    session_id bigint NOT NULL,
    hero_id integer NOT NULL,
    user_id integer NOT NULL,
    team_id character varying(4) NOT NULL,
    primary_role character varying(16) NOT NULL,
    damage_dealt double precision DEFAULT '0'::double precision NOT NULL,
    damage_taken double precision DEFAULT '0'::double precision NOT NULL,
    kills integer DEFAULT 0 NOT NULL,
    control_seconds double precision DEFAULT '0'::double precision NOT NULL,
    survived boolean DEFAULT false NOT NULL,
    final_hp_pct double precision DEFAULT '0'::double precision NOT NULL,
    final_stamina_pct double precision DEFAULT '0'::double precision NOT NULL
);

CREATE SEQUENCE public.live_battle_hero_results_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.live_battle_hero_results_id_seq OWNED BY public.live_battle_hero_results.id;

CREATE TABLE public.live_battle_sessions (
    id bigint NOT NULL,
    battle_uuid character varying(36) NOT NULL,
    map_id character varying(64) DEFAULT 'arena_skirmish'::character varying NOT NULL,
    mode character varying(16) DEFAULT '5v5'::character varying NOT NULL,
    status character varying(16) DEFAULT 'pending'::character varying NOT NULL,
    outcome public.battle_outcome_enum,
    winner_team character varying(4),
    team_a_user_ids json DEFAULT '[]'::json NOT NULL,
    team_b_user_ids json DEFAULT '[]'::json NOT NULL,
    total_ticks integer DEFAULT 0 NOT NULL,
    elapsed_seconds double precision DEFAULT '0'::double precision NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    started_at timestamp with time zone,
    finished_at timestamp with time zone
);

CREATE SEQUENCE public.live_battle_sessions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.live_battle_sessions_id_seq OWNED BY public.live_battle_sessions.id;

CREATE TABLE public.match_bets (
    id integer NOT NULL,
    market_id integer NOT NULL,
    bettor_id integer NOT NULL,
    side character varying(4) NOT NULL,
    amount numeric(12,2) NOT NULL,
    payout numeric(12,2),
    is_winner boolean,
    settled_at timestamp without time zone,
    placed_at timestamp without time zone NOT NULL,
    CONSTRAINT ck_bet_amount_positive CHECK ((amount > (0)::numeric))
);

CREATE SEQUENCE public.match_bets_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.match_bets_id_seq OWNED BY public.match_bets.id;

CREATE TABLE public.mob_templates (
    id integer NOT NULL,
    name character varying NOT NULL,
    level integer NOT NULL,
    base_stats json NOT NULL,
    is_boss boolean
);

CREATE SEQUENCE public.mob_templates_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.mob_templates_id_seq OWNED BY public.mob_templates.id;

CREATE TABLE public.offline_messages (
    id integer NOT NULL,
    sender_id integer NOT NULL,
    recipient_id integer NOT NULL,
    text character varying NOT NULL,
    created_at timestamp without time zone,
    delivered boolean
);

CREATE SEQUENCE public.offline_messages_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.offline_messages_id_seq OWNED BY public.offline_messages.id;

CREATE TABLE public.perks (
    id integer NOT NULL,
    name character varying(50) NOT NULL,
    description character varying(255),
    effect_type character varying(30),
    max_level integer,
    modifiers json,
    affected json
);

CREATE SEQUENCE public.perks_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.perks_id_seq OWNED BY public.perks.id;

CREATE TABLE public.player_armor_inventory (
    id integer NOT NULL,
    user_id integer NOT NULL,
    hero_id integer,
    armor_item_id integer NOT NULL,
    is_equipped boolean,
    quality character varying(32),
    extra_mods json
);

CREATE SEQUENCE public.player_armor_inventory_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.player_armor_inventory_id_seq OWNED BY public.player_armor_inventory.id;

CREATE TABLE public.player_daily_quests (
    id integer NOT NULL,
    user_id integer NOT NULL,
    template_id integer NOT NULL,
    cycle_key character varying(32) NOT NULL,
    progress integer NOT NULL,
    target integer NOT NULL,
    completed boolean NOT NULL,
    claimed boolean NOT NULL,
    completed_at timestamp without time zone,
    claimed_at timestamp without time zone
);

CREATE SEQUENCE public.player_daily_quests_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.player_daily_quests_id_seq OWNED BY public.player_daily_quests.id;

CREATE TABLE public.player_resource_inventory (
    id integer NOT NULL,
    user_id integer NOT NULL,
    resource_id integer NOT NULL,
    quantity integer NOT NULL
);

CREATE SEQUENCE public.player_resource_inventory_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.player_resource_inventory_id_seq OWNED BY public.player_resource_inventory.id;

CREATE TABLE public.player_streaks (
    id integer NOT NULL,
    user_id integer NOT NULL,
    login_streak integer NOT NULL,
    last_login_date character varying(12),
    max_login_streak integer NOT NULL,
    quest_streak integer NOT NULL,
    last_quest_date character varying(12),
    max_quest_streak integer NOT NULL,
    total_quests_completed integer NOT NULL,
    updated_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.player_streaks_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.player_streaks_id_seq OWNED BY public.player_streaks.id;

CREATE TABLE public.pve_battle_logs (
    id integer NOT NULL,
    instance_id integer NOT NULL,
    events json NOT NULL,
    outcome character varying NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.pve_battle_logs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.pve_battle_logs_id_seq OWNED BY public.pve_battle_logs.id;

CREATE TABLE public.pvp_battle_logs (
    id integer NOT NULL,
    match_id integer,
    events json,
    outcome character varying
);

CREATE SEQUENCE public.pvp_battle_logs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.pvp_battle_logs_id_seq OWNED BY public.pvp_battle_logs.id;

CREATE TABLE public.pvp_matches (
    id integer NOT NULL,
    player1_id integer,
    player2_id integer,
    winner_id integer,
    created_at timestamp without time zone,
    finished_at timestamp without time zone
);

CREATE SEQUENCE public.pvp_matches_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.pvp_matches_id_seq OWNED BY public.pvp_matches.id;

CREATE TABLE public.quantum_crafted_items (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    equipment_id integer NOT NULL,
    created_at timestamp without time zone
);

CREATE SEQUENCE public.quantum_crafted_items_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.quantum_crafted_items_id_seq OWNED BY public.quantum_crafted_items.id;

CREATE TABLE public.quantum_equipment (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    slot character varying NOT NULL,
    stability integer NOT NULL,
    energy integer NOT NULL,
    durability integer NOT NULL,
    mutation_chance double precision NOT NULL
);

CREATE SEQUENCE public.quantum_equipment_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.quantum_equipment_id_seq OWNED BY public.quantum_equipment.id;

CREATE TABLE public.quantum_heroes (
    id integer NOT NULL,
    name character varying NOT NULL,
    level integer NOT NULL,
    quantum_crafting_skill integer NOT NULL
);

CREATE SEQUENCE public.quantum_heroes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.quantum_heroes_id_seq OWNED BY public.quantum_heroes.id;

CREATE TABLE public.quantum_recipes (
    id integer NOT NULL,
    output_slot character varying NOT NULL,
    required_resources json NOT NULL,
    mutation_chance double precision NOT NULL
);

CREATE SEQUENCE public.quantum_recipes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.quantum_recipes_id_seq OWNED BY public.quantum_recipes.id;

CREATE TABLE public.quantum_resources (
    id integer NOT NULL,
    name character varying NOT NULL,
    quantity integer NOT NULL,
    CONSTRAINT ck_resource_name CHECK (((name)::text = ANY (ARRAY[('Quantum Dust'::character varying)::text, ('Cosmic Alloy'::character varying)::text, ('Photon Shard'::character varying)::text, ('Nano Gel'::character varying)::text])))
);

CREATE SEQUENCE public.quantum_resources_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.quantum_resources_id_seq OWNED BY public.quantum_resources.id;

CREATE TABLE public.raid_access_scores (
    id integer NOT NULL,
    clan_id integer NOT NULL,
    cycle_key character varying(32) NOT NULL,
    points integer NOT NULL,
    qualified boolean NOT NULL,
    updated_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.raid_access_scores_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_access_scores_id_seq OWNED BY public.raid_access_scores.id;

CREATE TABLE public.raid_admin_actions (
    id character varying(36) NOT NULL,
    actor_type character varying(24) NOT NULL,
    actor_id character varying(128),
    operation character varying(64) NOT NULL,
    target_type character varying(64) NOT NULL,
    target_id character varying(128),
    reason character varying(512) NOT NULL,
    idempotency_key character varying(160) NOT NULL,
    before_metadata jsonb,
    after_metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE TABLE public.raid_arena_instances (
    id integer NOT NULL,
    user_id integer NOT NULL,
    team_ids json NOT NULL,
    boss_id integer NOT NULL,
    waves json,
    current_wave integer,
    status character varying,
    created_at timestamp without time zone NOT NULL,
    is_active boolean
);

CREATE SEQUENCE public.raid_arena_instances_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_arena_instances_id_seq OWNED BY public.raid_arena_instances.id;

CREATE TABLE public.raid_battle_logs (
    id integer NOT NULL,
    room_id integer NOT NULL,
    spawn_id integer NOT NULL,
    outcome character varying(32) NOT NULL,
    total_ticks integer NOT NULL,
    phases_broken integer NOT NULL,
    boss_hp_remaining_pct double precision NOT NULL,
    timeline json NOT NULL,
    summary json NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.raid_battle_logs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_battle_logs_id_seq OWNED BY public.raid_battle_logs.id;

CREATE TABLE public.raid_boss_history (
    id integer NOT NULL,
    template_id integer NOT NULL,
    spawn_id integer NOT NULL,
    room_id integer,
    outcome character varying(32) NOT NULL,
    clan_names json NOT NULL,
    hero_count integer NOT NULL,
    duration_ticks integer NOT NULL,
    xp_gained integer NOT NULL,
    level_before integer NOT NULL,
    level_after integer NOT NULL,
    mutation_gained character varying(64),
    occurred_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.raid_boss_history_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_boss_history_id_seq OWNED BY public.raid_boss_history.id;

CREATE TABLE public.raid_boss_identities (
    id character varying(36) NOT NULL,
    catalog_version_id character varying(36) NOT NULL,
    canonical_code character varying(64) NOT NULL,
    display_name character varying(128) NOT NULL,
    category character varying(32) NOT NULL,
    max_clans integer NOT NULL,
    max_heroes integer DEFAULT 5 NOT NULL,
    current_level integer DEFAULT 1 NOT NULL,
    current_xp integer DEFAULT 0 NOT NULL,
    evolution_tier integer DEFAULT 0 NOT NULL,
    arena_family character varying(32) NOT NULL,
    balance_policy_version character varying(64) NOT NULL,
    state_version integer DEFAULT 1 NOT NULL,
    policy_snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT ck_raid_boss_identity_clans CHECK (((max_clans >= 1) AND (max_clans <= 5))),
    CONSTRAINT ck_raid_boss_identity_heroes CHECK (((max_heroes >= 1) AND (max_heroes <= 5)))
);

CREATE TABLE public.raid_boss_incarnations (
    id character varying(36) NOT NULL,
    boss_identity_id character varying(36) NOT NULL,
    incarnation_sequence integer NOT NULL,
    state character varying(24) DEFAULT 'SCHEDULED'::character varying NOT NULL,
    spawned_at timestamp with time zone,
    challenged_at timestamp with time zone,
    defeated_at timestamp with time zone,
    respawn_at timestamp with time zone,
    deterministic_respawn_seed character varying(128) NOT NULL,
    boss_state_snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    balance_policy_version character varying(64) NOT NULL,
    arena_family character varying(32) NOT NULL,
    state_version integer DEFAULT 1 NOT NULL,
    failure_classification character varying(32),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    current_challenge_room_id character varying(36),
    open_operation_key character varying(160),
    scheduler_lease_owner character varying(128),
    scheduler_lease_expires_at timestamp with time zone,
    retry_count integer DEFAULT 0 NOT NULL,
    next_retry_at timestamp with time zone,
    CONSTRAINT ck_raid_incarnation_sequence_positive CHECK ((incarnation_sequence >= 1)),
    CONSTRAINT ck_raid_incarnation_state CHECK (((state)::text = ANY (ARRAY[('SCHEDULED'::character varying)::text, ('ALIVE'::character varying)::text, ('CHALLENGED'::character varying)::text, ('DEFEATED'::character varying)::text, ('RESPAWN_PENDING'::character varying)::text, ('CANCELLED'::character varying)::text, ('FAILED_RETRYABLE'::character varying)::text, ('FAILED_TERMINAL'::character varying)::text, ('QUARANTINED'::character varying)::text])))
);

CREATE TABLE public.raid_boss_mutations (
    id integer NOT NULL,
    progress_id integer NOT NULL,
    code character varying(64) NOT NULL,
    name character varying(128) NOT NULL,
    description text,
    trigger public.mutationtrigger NOT NULL,
    effect json NOT NULL,
    is_active boolean NOT NULL,
    granted_at timestamp without time zone NOT NULL,
    expires_at timestamp without time zone
);

CREATE SEQUENCE public.raid_boss_mutations_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_boss_mutations_id_seq OWNED BY public.raid_boss_mutations.id;

CREATE TABLE public.raid_boss_phases (
    id integer NOT NULL,
    template_id integer NOT NULL,
    phase_number integer NOT NULL,
    trigger_hp_pct double precision NOT NULL,
    name character varying(128) NOT NULL,
    description text,
    modifiers json NOT NULL,
    abilities json NOT NULL,
    arena_changes json NOT NULL
);

CREATE SEQUENCE public.raid_boss_phases_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_boss_phases_id_seq OWNED BY public.raid_boss_phases.id;

CREATE TABLE public.raid_boss_progress (
    id integer NOT NULL,
    template_id integer NOT NULL,
    current_level integer NOT NULL,
    current_xp integer NOT NULL,
    xp_to_next integer NOT NULL,
    rank integer NOT NULL,
    evolution_stage integer NOT NULL,
    win_streak integer NOT NULL,
    total_wins integer NOT NULL,
    total_defeats integer NOT NULL,
    hero_kills integer NOT NULL,
    learned_resistances json NOT NULL,
    behavior_patterns json NOT NULL,
    updated_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.raid_boss_progress_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_boss_progress_id_seq OWNED BY public.raid_boss_progress.id;

CREATE TABLE public.raid_boss_spawns (
    id integer NOT NULL,
    template_id integer NOT NULL,
    status public.spawnstatus NOT NULL,
    opens_at timestamp without time zone NOT NULL,
    closes_at timestamp without time zone NOT NULL,
    started_at timestamp without time zone,
    resolved_at timestamp without time zone,
    boss_level_snapshot integer NOT NULL,
    win_streak_snapshot integer NOT NULL,
    defeated_by_room_id integer
);

CREATE SEQUENCE public.raid_boss_spawns_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_boss_spawns_id_seq OWNED BY public.raid_boss_spawns.id;

CREATE TABLE public.raid_boss_templates (
    id integer NOT NULL,
    code character varying(64) NOT NULL,
    name character varying(128) NOT NULL,
    category public.bosscategory NOT NULL,
    archetype public.bossarchetype NOT NULL,
    max_clans integer NOT NULL,
    max_heroes integer NOT NULL,
    num_phases integer NOT NULL,
    base_level integer NOT NULL,
    base_hp integer NOT NULL,
    base_armor double precision NOT NULL,
    base_damage integer NOT NULL,
    base_speed double precision NOT NULL,
    base_xp integer NOT NULL,
    spawn_config json NOT NULL,
    requires_qualification boolean NOT NULL,
    min_access_points integer NOT NULL,
    description text,
    lore text
);

CREATE SEQUENCE public.raid_boss_templates_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_boss_templates_id_seq OWNED BY public.raid_boss_templates.id;

CREATE TABLE public.raid_bosses (
    id integer NOT NULL,
    name character varying NOT NULL,
    gen_min integer NOT NULL,
    gen_max integer NOT NULL
);

CREATE SEQUENCE public.raid_bosses_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_bosses_id_seq OWNED BY public.raid_bosses.id;

CREATE TABLE public.raid_canonical_rooms (
    id character varying(36) NOT NULL,
    legacy_room_id integer,
    incarnation_id character varying(36) NOT NULL,
    creator_user_id integer NOT NULL,
    raid_leader_user_id integer NOT NULL,
    room_category character varying(32) NOT NULL,
    state character varying(32) DEFAULT 'PREPARING'::character varying NOT NULL,
    state_version integer DEFAULT 1 NOT NULL,
    room_idempotency_key character varying(128) NOT NULL,
    queue_position bigint,
    is_active_challenge boolean DEFAULT false NOT NULL,
    capacity_snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    clan_count_required integer NOT NULL,
    hero_count_required integer NOT NULL,
    preparing_expires_at timestamp with time zone,
    locked_at timestamp with time zone,
    ready_deadline timestamp with time zone,
    countdown_deadline timestamp with time zone,
    start_operation_key character varying(128),
    cancellation_reason character varying(512),
    terminal_failure_reason character varying(512),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    queue_status character varying(24) DEFAULT 'NONE'::character varying NOT NULL,
    challenge_operation_key character varying(160),
    lock_operation_key character varying(160),
    preparing_last_activity_at timestamp with time zone,
    empty_expires_at timestamp with time zone,
    leader_disconnected_at timestamp with time zone,
    cancellation_votes_required integer DEFAULT 1 NOT NULL,
    CONSTRAINT ck_raid_room_cancel_votes CHECK (((cancellation_votes_required >= 1) AND (cancellation_votes_required <= 5))),
    CONSTRAINT ck_raid_room_clan_requirement CHECK (((clan_count_required >= 1) AND (clan_count_required <= 5))),
    CONSTRAINT ck_raid_room_hero_requirement CHECK (((hero_count_required >= 1) AND (hero_count_required <= 5))),
    CONSTRAINT ck_raid_room_queue_status CHECK (((queue_status)::text = ANY (ARRAY[('NONE'::character varying)::text, ('QUEUED'::character varying)::text, ('ACTIVE_CHALLENGER'::character varying)::text, ('BLOCKED_BY_POLICY'::character varying)::text, ('CANCELLED'::character varying)::text, ('EXPIRED'::character varying)::text]))),
    CONSTRAINT ck_raid_room_state CHECK (((state)::text = ANY (ARRAY[('PREPARING'::character varying)::text, ('LOCKED'::character varying)::text, ('READY_COUNTDOWN'::character varying)::text, ('STARTING'::character varying)::text, ('RUNNING'::character varying)::text, ('COMPLETED'::character varying)::text, ('CANCELLED'::character varying)::text, ('EXPIRED'::character varying)::text, ('FAILED_RETRYABLE'::character varying)::text, ('FAILED_TERMINAL'::character varying)::text, ('QUARANTINED'::character varying)::text])))
);

CREATE TABLE public.raid_catalog_publications (
    id character varying(36) NOT NULL,
    catalog_version_id character varying(36) NOT NULL,
    operation_key character varying(160) NOT NULL,
    publisher_type character varying(24) NOT NULL,
    publisher_id character varying(128),
    boss_count integer NOT NULL,
    policy_snapshot jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT ck_raid_catalog_publication_boss_count CHECK ((boss_count = 9))
);

CREATE TABLE public.raid_catalog_versions (
    id character varying(36) NOT NULL,
    catalog_key character varying(64) NOT NULL,
    version integer NOT NULL,
    is_active boolean DEFAULT false NOT NULL,
    policy_snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT ck_raid_catalog_version_positive CHECK ((version >= 1))
);

CREATE TABLE public.raid_coalition_clans (
    id integer NOT NULL,
    coalition_id integer NOT NULL,
    clan_id integer NOT NULL,
    hero_slots integer NOT NULL,
    accepted boolean NOT NULL,
    invited_at timestamp without time zone NOT NULL,
    accepted_at timestamp without time zone
);

CREATE SEQUENCE public.raid_coalition_clans_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_coalition_clans_id_seq OWNED BY public.raid_coalition_clans.id;

CREATE TABLE public.raid_coalitions (
    id integer NOT NULL,
    spawn_id integer NOT NULL,
    leader_clan_id integer NOT NULL,
    name character varying(128),
    status public.coalitionstatus NOT NULL,
    loot_rule character varying(32) NOT NULL,
    created_at timestamp without time zone NOT NULL,
    disbanded_at timestamp without time zone,
    cooldown_until timestamp without time zone
);

CREATE SEQUENCE public.raid_coalitions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_coalitions_id_seq OWNED BY public.raid_coalitions.id;

CREATE TABLE public.raid_combat_linkages (
    id character varying(36) NOT NULL,
    room_id character varying(36) NOT NULL,
    logical_operation_key character varying(128) NOT NULL,
    combat_battle_uuid character varying(36),
    attempt_number integer DEFAULT 1 NOT NULL,
    max_attempts integer DEFAULT 3 NOT NULL,
    status character varying(24) DEFAULT 'PENDING'::character varying NOT NULL,
    outcome character varying(32),
    replay_manifest_id character varying(36),
    replay_visible_to_participants_at timestamp with time zone,
    replay_visible_to_clans_at timestamp with time zone,
    replay_public_at timestamp with time zone,
    last_error_code character varying(64),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    completed_at timestamp with time zone,
    CONSTRAINT ck_raid_combat_linkage_attempts CHECK (((attempt_number >= 1) AND (max_attempts >= 1) AND (attempt_number <= max_attempts))),
    CONSTRAINT ck_raid_combat_linkage_outcome CHECK (((outcome IS NULL) OR ((outcome)::text = ANY (ARRAY[('RAIDERS_VICTORY'::character varying)::text, ('BOSS_VICTORY'::character varying)::text, ('CANCELLED'::character varying)::text, ('EXPIRED'::character varying)::text, ('TECHNICAL_FAILURE'::character varying)::text])))),
    CONSTRAINT ck_raid_combat_linkage_status CHECK (((status)::text = ANY (ARRAY[('PENDING'::character varying)::text, ('IN_PROGRESS'::character varying)::text, ('COMPLETED'::character varying)::text, ('FAILED_RETRYABLE'::character varying)::text, ('FAILED_TERMINAL'::character varying)::text, ('QUARANTINED'::character varying)::text])))
);

CREATE TABLE public.raid_contribution_snapshots (
    id character varying(36) NOT NULL,
    room_id character varying(36) NOT NULL,
    combat_linkage_id character varying(36) NOT NULL,
    contribution_key character varying(160) NOT NULL,
    scope_type character varying(16) NOT NULL,
    user_id integer,
    hero_id integer,
    clan_id integer,
    policy_version character varying(64) NOT NULL,
    score numeric(20,6) DEFAULT '0'::numeric NOT NULL,
    normalized_share numeric(20,12) DEFAULT '0'::numeric NOT NULL,
    meaningful_action boolean DEFAULT false NOT NULL,
    eligible boolean DEFAULT false NOT NULL,
    source_event_start integer,
    source_event_end integer,
    source_checksum character varying(128),
    finalized_at timestamp with time zone,
    component_snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT ck_raid_contribution_scope CHECK (((scope_type)::text = ANY (ARRAY[('HERO'::character varying)::text, ('PLAYER'::character varying)::text, ('CLAN'::character varying)::text, ('ROOM'::character varying)::text])))
);

CREATE TABLE public.raid_contributions (
    id integer NOT NULL,
    room_id integer NOT NULL,
    user_id integer NOT NULL,
    hero_id integer NOT NULL,
    damage_dealt integer NOT NULL,
    damage_taken integer NOT NULL,
    healing_done integer NOT NULL,
    control_seconds double precision NOT NULL,
    mechanic_hits integer NOT NULL,
    survival_ticks integer NOT NULL,
    kills integer NOT NULL,
    phases_contributed integer NOT NULL,
    contribution_score double precision NOT NULL,
    contribution_pct double precision NOT NULL,
    is_mvp boolean NOT NULL
);

CREATE SEQUENCE public.raid_contributions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_contributions_id_seq OWNED BY public.raid_contributions.id;

CREATE TABLE public.raid_drop_entries (
    id integer NOT NULL,
    template_id integer NOT NULL,
    item_code character varying(64),
    recipe_code character varying(64),
    artifact_code character varying(64),
    display_name character varying(128) NOT NULL,
    rarity public.droprarity NOT NULL,
    ownership public.dropownership NOT NULL,
    drop_group character varying(64),
    base_chance double precision NOT NULL,
    min_qty integer NOT NULL,
    max_qty integer NOT NULL,
    bonus_conditions json NOT NULL,
    is_guaranteed boolean NOT NULL
);

CREATE SEQUENCE public.raid_drop_entries_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_drop_entries_id_seq OWNED BY public.raid_drop_entries.id;

CREATE TABLE public.raid_drops (
    id integer NOT NULL,
    boss_id integer,
    item_id integer NOT NULL,
    chance double precision NOT NULL
);

CREATE SEQUENCE public.raid_drops_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_drops_id_seq OWNED BY public.raid_drops.id;

CREATE TABLE public.raid_hero_reservations (
    id character varying(36) NOT NULL,
    room_id character varying(36) NOT NULL,
    user_id integer NOT NULL,
    hero_id integer NOT NULL,
    clan_id integer,
    state character varying(24) DEFAULT 'PREPARING'::character varying NOT NULL,
    reservation_business_key character varying(160) NOT NULL,
    expected_hero_ownership_version integer,
    reserved_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    consumed_at timestamp with time zone,
    released_at timestamp with time zone,
    release_reason character varying(256),
    terminal_at timestamp with time zone,
    CONSTRAINT ck_raid_hero_reservation_state CHECK (((state)::text = ANY (ARRAY[('PREPARING'::character varying)::text, ('LOCKED'::character varying)::text, ('READY_COUNTDOWN'::character varying)::text, ('STARTING'::character varying)::text, ('RUNNING'::character varying)::text, ('RELEASED'::character varying)::text, ('CONSUMED'::character varying)::text, ('QUARANTINED'::character varying)::text])))
);

CREATE TABLE public.raid_lifecycle_leases (
    id character varying(36) NOT NULL,
    lease_key character varying(192) NOT NULL,
    subject_type character varying(32) NOT NULL,
    subject_id character varying(128) NOT NULL,
    owner_id character varying(128) NOT NULL,
    status character varying(24) DEFAULT 'CLAIMED'::character varying NOT NULL,
    lease_expires_at timestamp with time zone NOT NULL,
    heartbeat_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    attempt_count integer DEFAULT 0 NOT NULL,
    next_retry_at timestamp with time zone,
    last_error_code character varying(96),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    released_at timestamp with time zone,
    CONSTRAINT ck_raid_lifecycle_lease_status CHECK (((status)::text = ANY (ARRAY[('CLAIMED'::character varying)::text, ('RELEASED'::character varying)::text, ('FAILED'::character varying)::text, ('QUARANTINED'::character varying)::text])))
);

CREATE TABLE public.raid_lifecycle_transitions (
    id character varying(36) NOT NULL,
    room_id character varying(36),
    incarnation_id character varying(36),
    actor_type character varying(24) NOT NULL,
    actor_id character varying(128),
    operation character varying(64) NOT NULL,
    from_state character varying(32),
    to_state character varying(32) NOT NULL,
    expected_state_version integer,
    new_state_version integer,
    operation_key character varying(160) NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE TABLE public.raid_outbox (
    id character varying(36) NOT NULL,
    event_key character varying(192) NOT NULL,
    event_type character varying(64) NOT NULL,
    aggregate_type character varying(32) NOT NULL,
    aggregate_id character varying(128) NOT NULL,
    payload_snapshot jsonb NOT NULL,
    state character varying(24) DEFAULT 'PENDING'::character varying NOT NULL,
    attempt_count integer DEFAULT 0 NOT NULL,
    lease_owner character varying(128),
    lease_expires_at timestamp with time zone,
    next_retry_at timestamp with time zone,
    dead_letter_reason character varying(512),
    delivered_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT ck_raid_outbox_state CHECK (((state)::text = ANY (ARRAY[('PENDING'::character varying)::text, ('IN_FLIGHT'::character varying)::text, ('DELIVERED'::character varying)::text, ('DEAD_LETTER'::character varying)::text, ('QUARANTINED'::character varying)::text])))
);

CREATE TABLE public.raid_participants (
    id integer NOT NULL,
    room_id integer NOT NULL,
    user_id integer NOT NULL,
    hero_id integer NOT NULL,
    clan_id integer,
    joined_at timestamp without time zone NOT NULL,
    is_ready boolean NOT NULL
);

CREATE SEQUENCE public.raid_participants_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_participants_id_seq OWNED BY public.raid_participants.id;

CREATE TABLE public.raid_registrations (
    id integer NOT NULL,
    boss_event_id integer NOT NULL,
    registration_type character varying(16) NOT NULL,
    clan_id integer,
    party_leader_id integer,
    created_by integer NOT NULL,
    ticket_commitment integer,
    status character varying(32) NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.raid_registrations_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_registrations_id_seq OWNED BY public.raid_registrations.id;

CREATE TABLE public.raid_reward_rolls (
    id integer NOT NULL,
    battle_log_id integer NOT NULL,
    user_id integer,
    clan_id integer,
    drop_entry_id integer,
    item_code character varying(64),
    recipe_code character varying(64),
    artifact_code character varying(64),
    display_name character varying(128) NOT NULL,
    quantity integer NOT NULL,
    rarity public.droprarity NOT NULL,
    ownership public.dropownership NOT NULL,
    rolled_chance double precision NOT NULL,
    is_ultra_rare boolean NOT NULL,
    granted_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.raid_reward_rolls_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_reward_rolls_id_seq OWNED BY public.raid_reward_rolls.id;

CREATE TABLE public.raid_reward_settlements (
    id character varying(36) NOT NULL,
    room_id character varying(36) NOT NULL,
    combat_linkage_id character varying(36) NOT NULL,
    outcome character varying(32) NOT NULL,
    policy_version character varying(64) NOT NULL,
    input_snapshot jsonb NOT NULL,
    result_snapshot jsonb,
    state character varying(24) DEFAULT 'PENDING'::character varying NOT NULL,
    settlement_business_key character varying(160) NOT NULL,
    attempt_count integer DEFAULT 0 NOT NULL,
    next_retry_at timestamp with time zone,
    lease_owner character varying(128),
    lease_expires_at timestamp with time zone,
    terminal_reason character varying(512),
    completed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT ck_raid_settlement_outcome CHECK (((outcome)::text = ANY (ARRAY[('RAIDERS_VICTORY'::character varying)::text, ('BOSS_VICTORY'::character varying)::text, ('CANCELLED'::character varying)::text, ('EXPIRED'::character varying)::text, ('TECHNICAL_FAILURE'::character varying)::text]))),
    CONSTRAINT ck_raid_settlement_state CHECK (((state)::text = ANY (ARRAY[('PENDING'::character varying)::text, ('IN_PROGRESS'::character varying)::text, ('COMPLETED'::character varying)::text, ('FAILED_RETRYABLE'::character varying)::text, ('FAILED_TERMINAL'::character varying)::text, ('QUARANTINED'::character varying)::text])))
);

CREATE TABLE public.raid_room_cancellation_votes (
    id character varying(36) NOT NULL,
    room_id character varying(36) NOT NULL,
    user_id integer NOT NULL,
    state_version integer NOT NULL,
    vote boolean NOT NULL,
    operation_key character varying(160) NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE TABLE public.raid_room_clans (
    id character varying(36) NOT NULL,
    room_id character varying(36) NOT NULL,
    clan_id integer NOT NULL,
    role character varying(24) DEFAULT 'PARTICIPANT'::character varying NOT NULL,
    accepted boolean DEFAULT false NOT NULL,
    officer_user_id integer,
    clan_snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    accepted_at timestamp with time zone
);

CREATE TABLE public.raid_room_lock_snapshots (
    id character varying(36) NOT NULL,
    room_id character varying(36) NOT NULL,
    snapshot_version integer DEFAULT 1 NOT NULL,
    snapshot_checksum character varying(128) NOT NULL,
    snapshot_json jsonb NOT NULL,
    rng_seed character varying(128) NOT NULL,
    arena_id character varying(64) NOT NULL,
    arena_version character varying(32) NOT NULL,
    arena_checksum character varying(128) NOT NULL,
    contribution_policy_version character varying(64) NOT NULL,
    reward_policy_version character varying(64) NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE TABLE public.raid_room_participants (
    id character varying(36) NOT NULL,
    room_id character varying(36) NOT NULL,
    user_id integer NOT NULL,
    hero_id integer NOT NULL,
    clan_id integer,
    reservation_id character varying(36) NOT NULL,
    role character varying(24) DEFAULT 'PARTICIPANT'::character varying NOT NULL,
    participant_state character varying(24) DEFAULT 'ACTIVE'::character varying NOT NULL,
    is_ready boolean DEFAULT false NOT NULL,
    readiness_state_version integer DEFAULT 1 NOT NULL,
    expected_hero_ownership_version integer,
    joined_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    disconnected_at timestamp with time zone,
    removed_at timestamp with time zone,
    readiness_at timestamp with time zone,
    operation_key character varying(160) NOT NULL,
    CONSTRAINT ck_raid_participant_role CHECK (((role)::text = ANY (ARRAY[('PARTICIPANT'::character varying)::text, ('LEADER'::character varying)::text, ('CAPTAIN'::character varying)::text]))),
    CONSTRAINT ck_raid_participant_state CHECK (((participant_state)::text = ANY (ARRAY[('ACTIVE'::character varying)::text, ('DISCONNECTED'::character varying)::text, ('LEFT'::character varying)::text, ('REMOVED'::character varying)::text, ('QUARANTINED'::character varying)::text])))
);

CREATE TABLE public.raid_rooms (
    id integer NOT NULL,
    spawn_id integer NOT NULL,
    coalition_id integer,
    creator_user_id integer NOT NULL,
    creator_clan_id integer,
    status public.roomstatus NOT NULL,
    loot_rule character varying(32) NOT NULL,
    created_at timestamp without time zone NOT NULL,
    locked_at timestamp without time zone,
    started_at timestamp without time zone,
    finished_at timestamp without time zone,
    outcome character varying(32),
    total_ticks integer
);

CREATE SEQUENCE public.raid_rooms_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_rooms_id_seq OWNED BY public.raid_rooms.id;

CREATE TABLE public.raid_settlement_effects (
    id character varying(36) NOT NULL,
    settlement_id character varying(36) NOT NULL,
    effect_key character varying(192) NOT NULL,
    effect_type character varying(32) NOT NULL,
    user_id integer,
    clan_id integer,
    payload_snapshot jsonb NOT NULL,
    physical_item_ownership_id integer,
    state character varying(24) DEFAULT 'PENDING'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    applied_at timestamp with time zone,
    CONSTRAINT ck_raid_effect_state CHECK (((state)::text = ANY (ARRAY[('PENDING'::character varying)::text, ('APPLIED'::character varying)::text, ('FAILED'::character varying)::text, ('QUARANTINED'::character varying)::text]))),
    CONSTRAINT ck_raid_effect_type CHECK (((effect_type)::text = ANY (ARRAY[('CURRENCY'::character varying)::text, ('RESOURCE'::character varying)::text, ('TICKET'::character varying)::text, ('PHYSICAL_ITEM'::character varying)::text, ('PLAYER'::character varying)::text, ('CLAN'::character varying)::text, ('COALITION'::character varying)::text, ('BOSS_PROGRESS'::character varying)::text])))
);

CREATE TABLE public.raid_ticket_reservations (
    id character varying(36) NOT NULL,
    room_id character varying(36) NOT NULL,
    reservation_id character varying(36) NOT NULL,
    user_id integer NOT NULL,
    ticket_id integer,
    reservation_business_key character varying(160) NOT NULL,
    state character varying(24) DEFAULT 'RESERVED'::character varying NOT NULL,
    reserved_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    consumed_at timestamp with time zone,
    released_at timestamp with time zone,
    release_reason character varying(256),
    CONSTRAINT ck_raid_ticket_reservation_state CHECK (((state)::text = ANY (ARRAY[('RESERVED'::character varying)::text, ('CONSUMED'::character varying)::text, ('RELEASED'::character varying)::text, ('QUARANTINED'::character varying)::text])))
);

CREATE TABLE public.raid_tickets (
    id integer NOT NULL,
    owner_type public.ticket_owner_type NOT NULL,
    owner_user_id integer,
    owner_clan_id integer,
    ticket_type character varying(32) NOT NULL,
    boss_tier integer NOT NULL,
    tradable boolean,
    created_at timestamp without time zone NOT NULL,
    expires_at timestamp without time zone,
    CONSTRAINT ck_ticket_has_owner CHECK (((owner_user_id IS NOT NULL) OR (owner_clan_id IS NOT NULL)))
);

CREATE SEQUENCE public.raid_tickets_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_tickets_id_seq OWNED BY public.raid_tickets.id;

CREATE TABLE public.raid_tournament_matches (
    id integer NOT NULL,
    tournament_id integer NOT NULL,
    side_a_type character varying(16) NOT NULL,
    side_a_id integer NOT NULL,
    side_b_type character varying(16),
    side_b_id integer,
    winner_type character varying(16),
    winner_id integer,
    status public.match_status NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.raid_tournament_matches_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_tournament_matches_id_seq OWNED BY public.raid_tournament_matches.id;

CREATE TABLE public.raid_tournaments (
    id integer NOT NULL,
    boss_event_id integer NOT NULL,
    status public.tournament_status NOT NULL,
    winner_clan_id integer,
    winner_party_id integer,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.raid_tournaments_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.raid_tournaments_id_seq OWNED BY public.raid_tournaments.id;

CREATE TABLE public.recipe_drops (
    id integer NOT NULL,
    boss_id integer,
    recipe_id integer NOT NULL,
    chance double precision NOT NULL
);

CREATE SEQUENCE public.recipe_drops_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.recipe_drops_id_seq OWNED BY public.recipe_drops.id;

CREATE TABLE public.resources (
    id integer NOT NULL,
    code character varying(64) NOT NULL,
    name character varying(128) NOT NULL,
    category public.resource_category NOT NULL,
    source character varying(128),
    description character varying(512)
);

CREATE SEQUENCE public.resources_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.resources_id_seq OWNED BY public.resources.id;

CREATE TABLE public.resurrection_attempts (
    id integer NOT NULL,
    hero_id integer NOT NULL,
    user_id integer NOT NULL,
    craft_attempted_at timestamp without time zone NOT NULL,
    craft_roll double precision NOT NULL,
    craft_succeeded boolean NOT NULL,
    craft_materials json NOT NULL,
    gold_paid integer NOT NULL,
    used_at timestamp without time zone,
    resurrection_ok boolean,
    notes text
);

CREATE SEQUENCE public.resurrection_attempts_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.resurrection_attempts_id_seq OWNED BY public.resurrection_attempts.id;

CREATE TABLE public.skills_catalog (
    id integer NOT NULL,
    skill_code character varying(80) NOT NULL,
    display_name character varying(120) NOT NULL,
    skill_family public.skill_family NOT NULL,
    description_short character varying(255),
    description_full text,
    target_type public.target_type NOT NULL,
    target_team public.target_team NOT NULL,
    cast_type public.cast_type NOT NULL,
    stamina_cost_base integer NOT NULL,
    cooldown_base double precision NOT NULL,
    duration_base double precision NOT NULL,
    power_base integer NOT NULL,
    radius_base double precision NOT NULL,
    requires_vision boolean NOT NULL,
    is_redirectable boolean NOT NULL,
    is_interruptible boolean NOT NULL,
    is_stealable boolean NOT NULL,
    is_upgradable boolean NOT NULL,
    has_kill_trigger boolean NOT NULL,
    control_tier integer,
    metadata_json text
);

COMMENT ON COLUMN public.skills_catalog.skill_code IS 'Canonical machine key, e.g. ''shield_bash''';

COMMENT ON COLUMN public.skills_catalog.control_tier IS 'CC tier 1-5; NULL if not a control skill';

COMMENT ON COLUMN public.skills_catalog.metadata_json IS 'Extra JSON config for special skill behaviour';

CREATE SEQUENCE public.skills_catalog_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.skills_catalog_id_seq OWNED BY public.skills_catalog.id;

CREATE TABLE public.stash (
    id integer NOT NULL,
    user_id integer NOT NULL,
    item_id integer NOT NULL,
    quantity integer
);

CREATE SEQUENCE public.stash_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.stash_id_seq OWNED BY public.stash.id;

CREATE TABLE public.tactical_room_chat_messages (
    id integer NOT NULL,
    room_id integer NOT NULL,
    sender_user_id integer NOT NULL,
    sender_name character varying(128) NOT NULL,
    channel_scope character varying(16) NOT NULL,
    body text NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.tactical_room_chat_messages_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.tactical_room_chat_messages_id_seq OWNED BY public.tactical_room_chat_messages.id;

CREATE TABLE public.team_planning_chat_messages (
    id integer NOT NULL,
    room_id integer NOT NULL,
    team character varying(1) NOT NULL,
    user_id integer NOT NULL,
    body text NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE SEQUENCE public.team_planning_chat_messages_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.team_planning_chat_messages_id_seq OWNED BY public.team_planning_chat_messages.id;

CREATE TABLE public.tournament_instances (
    id integer NOT NULL,
    template_id integer NOT NULL,
    participants json,
    bracket json,
    status character varying,
    created_at timestamp without time zone,
    completed_at timestamp without time zone
);

CREATE SEQUENCE public.tournament_instances_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.tournament_instances_id_seq OWNED BY public.tournament_instances.id;

CREATE TABLE public.tournament_templates (
    id integer NOT NULL,
    name character varying NOT NULL,
    format character varying NOT NULL,
    min_rank integer,
    max_rank integer,
    max_participants integer NOT NULL
);

CREATE SEQUENCE public.tournament_templates_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.tournament_templates_id_seq OWNED BY public.tournament_templates.id;

CREATE TABLE public.users (
    id integer NOT NULL,
    username character varying NOT NULL,
    email character varying NOT NULL,
    hashed_password character varying,
    is_active boolean,
    is_google_account boolean,
    nickname character varying(64),
    balance numeric(12,2) NOT NULL,
    reserved numeric(12,2) NOT NULL,
    role character varying NOT NULL,
    stripe_customer_id character varying(128),
    CONSTRAINT ck_user_balance_non_negative CHECK ((balance >= (0)::numeric)),
    CONSTRAINT ck_user_reserved_non_negative CHECK ((reserved >= (0)::numeric))
);

CREATE SEQUENCE public.users_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.users_id_seq OWNED BY public.users.id;

ALTER TABLE ONLY public.alliance_members ALTER COLUMN id SET DEFAULT nextval('public.alliance_members_id_seq'::regclass);

ALTER TABLE ONLY public.alliance_war_chests ALTER COLUMN id SET DEFAULT nextval('public.alliance_war_chests_id_seq'::regclass);

ALTER TABLE ONLY public.alliances ALTER COLUMN id SET DEFAULT nextval('public.alliances_id_seq'::regclass);

ALTER TABLE ONLY public.announcements ALTER COLUMN id SET DEFAULT nextval('public.announcements_id_seq'::regclass);

ALTER TABLE ONLY public.armor_items ALTER COLUMN id SET DEFAULT nextval('public.armor_items_id_seq'::regclass);

ALTER TABLE ONLY public.armor_set_bonuses ALTER COLUMN id SET DEFAULT nextval('public.armor_set_bonuses_id_seq'::regclass);

ALTER TABLE ONLY public.auction_lots ALTER COLUMN id SET DEFAULT nextval('public.auction_lots_id_seq'::regclass);

ALTER TABLE ONLY public.auctions ALTER COLUMN id SET DEFAULT nextval('public.auctions_id_seq'::regclass);

ALTER TABLE ONLY public.auto_bids ALTER COLUMN id SET DEFAULT nextval('public.auto_bids_id_seq'::regclass);

ALTER TABLE ONLY public.battle_bets ALTER COLUMN id SET DEFAULT nextval('public.battle_bets_id_seq'::regclass);

ALTER TABLE ONLY public.battle_queue ALTER COLUMN id SET DEFAULT nextval('public.battle_queue_id_seq'::regclass);

ALTER TABLE ONLY public.battle_results ALTER COLUMN id SET DEFAULT nextval('public.battle_results_id_seq'::regclass);

ALTER TABLE ONLY public.battle_room_chat_messages ALTER COLUMN id SET DEFAULT nextval('public.battle_room_chat_messages_id_seq'::regclass);

ALTER TABLE ONLY public.battle_room_participants ALTER COLUMN id SET DEFAULT nextval('public.battle_room_participants_id_seq'::regclass);

ALTER TABLE ONLY public.battle_rooms ALTER COLUMN id SET DEFAULT nextval('public.battle_rooms_id_seq'::regclass);

ALTER TABLE ONLY public.battle_rooms_lobby ALTER COLUMN id SET DEFAULT nextval('public.battle_rooms_lobby_id_seq'::regclass);

ALTER TABLE ONLY public.betting_markets ALTER COLUMN id SET DEFAULT nextval('public.betting_markets_id_seq'::regclass);

ALTER TABLE ONLY public.bids ALTER COLUMN id SET DEFAULT nextval('public.bids_id_seq'::regclass);

ALTER TABLE ONLY public.chat_messages ALTER COLUMN id SET DEFAULT nextval('public.chat_messages_id_seq'::regclass);

ALTER TABLE ONLY public.clan_activity_log ALTER COLUMN id SET DEFAULT nextval('public.clan_activity_log_id_seq'::regclass);

ALTER TABLE ONLY public.clan_applications ALTER COLUMN id SET DEFAULT nextval('public.clan_applications_id_seq'::regclass);

ALTER TABLE ONLY public.clan_chat_messages ALTER COLUMN id SET DEFAULT nextval('public.clan_chat_messages_id_seq'::regclass);

ALTER TABLE ONLY public.clan_meetup_participants ALTER COLUMN id SET DEFAULT nextval('public.clan_meetup_participants_id_seq'::regclass);

ALTER TABLE ONLY public.clan_meetups ALTER COLUMN id SET DEFAULT nextval('public.clan_meetups_id_seq'::regclass);

ALTER TABLE ONLY public.clan_members ALTER COLUMN id SET DEFAULT nextval('public.clan_members_id_seq'::regclass);

ALTER TABLE ONLY public.clan_storage_items ALTER COLUMN id SET DEFAULT nextval('public.clan_storage_items_id_seq'::regclass);

ALTER TABLE ONLY public.clan_storage_transactions ALTER COLUMN id SET DEFAULT nextval('public.clan_storage_transactions_id_seq'::regclass);

ALTER TABLE ONLY public.clans ALTER COLUMN id SET DEFAULT nextval('public.clans_id_seq'::regclass);

ALTER TABLE ONLY public.combat_v2_battle_checkpoints ALTER COLUMN id SET DEFAULT nextval('public.combat_v2_battle_checkpoints_id_seq'::regclass);

ALTER TABLE ONLY public.combat_v2_battle_events ALTER COLUMN id SET DEFAULT nextval('public.combat_v2_battle_events_id_seq'::regclass);

ALTER TABLE ONLY public.combat_v2_battle_participants ALTER COLUMN id SET DEFAULT nextval('public.combat_v2_battle_participants_id_seq'::regclass);

ALTER TABLE ONLY public.combat_v2_battles ALTER COLUMN id SET DEFAULT nextval('public.combat_v2_battles_id_seq'::regclass);

ALTER TABLE ONLY public.combat_v2_replay_manifests ALTER COLUMN id SET DEFAULT nextval('public.combat_v2_replay_manifests_id_seq'::regclass);

ALTER TABLE ONLY public.craft_admin_actions ALTER COLUMN id SET DEFAULT nextval('public.craft_admin_actions_id_seq'::regclass);

ALTER TABLE ONLY public.craft_completion_journal ALTER COLUMN id SET DEFAULT nextval('public.craft_completion_journal_id_seq'::regclass);

ALTER TABLE ONLY public.craft_disenchant_journal ALTER COLUMN id SET DEFAULT nextval('public.craft_disenchant_journal_id_seq'::regclass);

ALTER TABLE ONLY public.craft_input_reservations ALTER COLUMN id SET DEFAULT nextval('public.craft_input_reservations_id_seq'::regclass);

ALTER TABLE ONLY public.craft_outbox ALTER COLUMN id SET DEFAULT nextval('public.craft_outbox_id_seq'::regclass);

ALTER TABLE ONLY public.craft_outputs ALTER COLUMN id SET DEFAULT nextval('public.craft_outputs_id_seq'::regclass);

ALTER TABLE ONLY public.craft_queue ALTER COLUMN id SET DEFAULT nextval('public.craft_queue_id_seq'::regclass);

ALTER TABLE ONLY public.craft_recipe_resources ALTER COLUMN id SET DEFAULT nextval('public.craft_recipe_resources_id_seq'::regclass);

ALTER TABLE ONLY public.craft_recipes ALTER COLUMN id SET DEFAULT nextval('public.craft_recipes_id_seq'::regclass);

ALTER TABLE ONLY public.craft_resource_effects ALTER COLUMN id SET DEFAULT nextval('public.craft_resource_effects_id_seq'::regclass);

ALTER TABLE ONLY public.crafted_items ALTER COLUMN id SET DEFAULT nextval('public.crafted_items_id_seq'::regclass);

ALTER TABLE ONLY public.currency_purchases ALTER COLUMN id SET DEFAULT nextval('public.currency_purchases_id_seq'::regclass);

ALTER TABLE ONLY public.currency_transactions ALTER COLUMN id SET DEFAULT nextval('public.currency_transactions_id_seq'::regclass);

ALTER TABLE ONLY public.daily_quest_templates ALTER COLUMN id SET DEFAULT nextval('public.daily_quest_templates_id_seq'::regclass);

ALTER TABLE ONLY public.equipment ALTER COLUMN id SET DEFAULT nextval('public.equipment_id_seq'::regclass);

ALTER TABLE ONLY public.event_definitions ALTER COLUMN id SET DEFAULT nextval('public.event_definitions_id_seq'::regclass);

ALTER TABLE ONLY public.event_instances ALTER COLUMN id SET DEFAULT nextval('public.event_instances_id_seq'::regclass);

ALTER TABLE ONLY public.hero_body_parts ALTER COLUMN id SET DEFAULT nextval('public.hero_body_parts_id_seq'::regclass);

ALTER TABLE ONLY public.hero_combat_stats ALTER COLUMN id SET DEFAULT nextval('public.hero_combat_stats_id_seq'::regclass);

ALTER TABLE ONLY public.hero_generation_layers ALTER COLUMN id SET DEFAULT nextval('public.hero_generation_layers_id_seq'::regclass);

ALTER TABLE ONLY public.hero_heal_orders ALTER COLUMN id SET DEFAULT nextval('public.hero_heal_orders_id_seq'::regclass);

ALTER TABLE ONLY public.hero_hidden_traits ALTER COLUMN id SET DEFAULT nextval('public.hero_hidden_traits_id_seq'::regclass);

ALTER TABLE ONLY public.hero_history ALTER COLUMN id SET DEFAULT nextval('public.hero_history_id_seq'::regclass);

ALTER TABLE ONLY public.hero_orders ALTER COLUMN id SET DEFAULT nextval('public.hero_orders_id_seq'::regclass);

ALTER TABLE ONLY public.hero_pair_trust ALTER COLUMN id SET DEFAULT nextval('public.hero_pair_trust_id_seq'::regclass);

ALTER TABLE ONLY public.hero_perks ALTER COLUMN id SET DEFAULT nextval('public.hero_perks_id_seq'::regclass);

ALTER TABLE ONLY public.hero_resurrection_events ALTER COLUMN id SET DEFAULT nextval('public.hero_resurrection_events_id_seq'::regclass);

ALTER TABLE ONLY public.hero_skill_effects ALTER COLUMN id SET DEFAULT nextval('public.hero_skill_effects_id_seq'::regclass);

ALTER TABLE ONLY public.hero_skills ALTER COLUMN id SET DEFAULT nextval('public.hero_skills_id_seq'::regclass);

ALTER TABLE ONLY public.hero_stats ALTER COLUMN id SET DEFAULT nextval('public.hero_stats_id_seq'::regclass);

ALTER TABLE ONLY public.hero_tags ALTER COLUMN id SET DEFAULT nextval('public.hero_tags_id_seq'::regclass);

ALTER TABLE ONLY public.hero_titles ALTER COLUMN id SET DEFAULT nextval('public.hero_titles_id_seq'::regclass);

ALTER TABLE ONLY public.heroes ALTER COLUMN id SET DEFAULT nextval('public.heroes_id_seq'::regclass);

ALTER TABLE ONLY public.inventory_slots ALTER COLUMN id SET DEFAULT nextval('public.inventory_slots_id_seq'::regclass);

ALTER TABLE ONLY public.item_instances ALTER COLUMN id SET DEFAULT nextval('public.item_instances_id_seq'::regclass);

ALTER TABLE ONLY public.item_ownership ALTER COLUMN id SET DEFAULT nextval('public.item_ownership_id_seq'::regclass);

ALTER TABLE ONLY public.item_ownership_migration_conflicts ALTER COLUMN id SET DEFAULT nextval('public.item_ownership_migration_conflicts_id_seq'::regclass);

ALTER TABLE ONLY public.items ALTER COLUMN id SET DEFAULT nextval('public.items_id_seq'::regclass);

ALTER TABLE ONLY public.live_battle_event_logs ALTER COLUMN id SET DEFAULT nextval('public.live_battle_event_logs_id_seq'::regclass);

ALTER TABLE ONLY public.live_battle_hero_results ALTER COLUMN id SET DEFAULT nextval('public.live_battle_hero_results_id_seq'::regclass);

ALTER TABLE ONLY public.live_battle_sessions ALTER COLUMN id SET DEFAULT nextval('public.live_battle_sessions_id_seq'::regclass);

ALTER TABLE ONLY public.match_bets ALTER COLUMN id SET DEFAULT nextval('public.match_bets_id_seq'::regclass);

ALTER TABLE ONLY public.mob_templates ALTER COLUMN id SET DEFAULT nextval('public.mob_templates_id_seq'::regclass);

ALTER TABLE ONLY public.offline_messages ALTER COLUMN id SET DEFAULT nextval('public.offline_messages_id_seq'::regclass);

ALTER TABLE ONLY public.perks ALTER COLUMN id SET DEFAULT nextval('public.perks_id_seq'::regclass);

ALTER TABLE ONLY public.player_armor_inventory ALTER COLUMN id SET DEFAULT nextval('public.player_armor_inventory_id_seq'::regclass);

ALTER TABLE ONLY public.player_daily_quests ALTER COLUMN id SET DEFAULT nextval('public.player_daily_quests_id_seq'::regclass);

ALTER TABLE ONLY public.player_resource_inventory ALTER COLUMN id SET DEFAULT nextval('public.player_resource_inventory_id_seq'::regclass);

ALTER TABLE ONLY public.player_streaks ALTER COLUMN id SET DEFAULT nextval('public.player_streaks_id_seq'::regclass);

ALTER TABLE ONLY public.pve_battle_logs ALTER COLUMN id SET DEFAULT nextval('public.pve_battle_logs_id_seq'::regclass);

ALTER TABLE ONLY public.pvp_battle_logs ALTER COLUMN id SET DEFAULT nextval('public.pvp_battle_logs_id_seq'::regclass);

ALTER TABLE ONLY public.pvp_matches ALTER COLUMN id SET DEFAULT nextval('public.pvp_matches_id_seq'::regclass);

ALTER TABLE ONLY public.quantum_crafted_items ALTER COLUMN id SET DEFAULT nextval('public.quantum_crafted_items_id_seq'::regclass);

ALTER TABLE ONLY public.quantum_equipment ALTER COLUMN id SET DEFAULT nextval('public.quantum_equipment_id_seq'::regclass);

ALTER TABLE ONLY public.quantum_heroes ALTER COLUMN id SET DEFAULT nextval('public.quantum_heroes_id_seq'::regclass);

ALTER TABLE ONLY public.quantum_recipes ALTER COLUMN id SET DEFAULT nextval('public.quantum_recipes_id_seq'::regclass);

ALTER TABLE ONLY public.quantum_resources ALTER COLUMN id SET DEFAULT nextval('public.quantum_resources_id_seq'::regclass);

ALTER TABLE ONLY public.raid_access_scores ALTER COLUMN id SET DEFAULT nextval('public.raid_access_scores_id_seq'::regclass);

ALTER TABLE ONLY public.raid_arena_instances ALTER COLUMN id SET DEFAULT nextval('public.raid_arena_instances_id_seq'::regclass);

ALTER TABLE ONLY public.raid_battle_logs ALTER COLUMN id SET DEFAULT nextval('public.raid_battle_logs_id_seq'::regclass);

ALTER TABLE ONLY public.raid_boss_history ALTER COLUMN id SET DEFAULT nextval('public.raid_boss_history_id_seq'::regclass);

ALTER TABLE ONLY public.raid_boss_mutations ALTER COLUMN id SET DEFAULT nextval('public.raid_boss_mutations_id_seq'::regclass);

ALTER TABLE ONLY public.raid_boss_phases ALTER COLUMN id SET DEFAULT nextval('public.raid_boss_phases_id_seq'::regclass);

ALTER TABLE ONLY public.raid_boss_progress ALTER COLUMN id SET DEFAULT nextval('public.raid_boss_progress_id_seq'::regclass);

ALTER TABLE ONLY public.raid_boss_spawns ALTER COLUMN id SET DEFAULT nextval('public.raid_boss_spawns_id_seq'::regclass);

ALTER TABLE ONLY public.raid_boss_templates ALTER COLUMN id SET DEFAULT nextval('public.raid_boss_templates_id_seq'::regclass);

ALTER TABLE ONLY public.raid_bosses ALTER COLUMN id SET DEFAULT nextval('public.raid_bosses_id_seq'::regclass);

ALTER TABLE ONLY public.raid_coalition_clans ALTER COLUMN id SET DEFAULT nextval('public.raid_coalition_clans_id_seq'::regclass);

ALTER TABLE ONLY public.raid_coalitions ALTER COLUMN id SET DEFAULT nextval('public.raid_coalitions_id_seq'::regclass);

ALTER TABLE ONLY public.raid_contributions ALTER COLUMN id SET DEFAULT nextval('public.raid_contributions_id_seq'::regclass);

ALTER TABLE ONLY public.raid_drop_entries ALTER COLUMN id SET DEFAULT nextval('public.raid_drop_entries_id_seq'::regclass);

ALTER TABLE ONLY public.raid_drops ALTER COLUMN id SET DEFAULT nextval('public.raid_drops_id_seq'::regclass);

ALTER TABLE ONLY public.raid_participants ALTER COLUMN id SET DEFAULT nextval('public.raid_participants_id_seq'::regclass);

ALTER TABLE ONLY public.raid_registrations ALTER COLUMN id SET DEFAULT nextval('public.raid_registrations_id_seq'::regclass);

ALTER TABLE ONLY public.raid_reward_rolls ALTER COLUMN id SET DEFAULT nextval('public.raid_reward_rolls_id_seq'::regclass);

ALTER TABLE ONLY public.raid_rooms ALTER COLUMN id SET DEFAULT nextval('public.raid_rooms_id_seq'::regclass);

ALTER TABLE ONLY public.raid_tickets ALTER COLUMN id SET DEFAULT nextval('public.raid_tickets_id_seq'::regclass);

ALTER TABLE ONLY public.raid_tournament_matches ALTER COLUMN id SET DEFAULT nextval('public.raid_tournament_matches_id_seq'::regclass);

ALTER TABLE ONLY public.raid_tournaments ALTER COLUMN id SET DEFAULT nextval('public.raid_tournaments_id_seq'::regclass);

ALTER TABLE ONLY public.recipe_drops ALTER COLUMN id SET DEFAULT nextval('public.recipe_drops_id_seq'::regclass);

ALTER TABLE ONLY public.resources ALTER COLUMN id SET DEFAULT nextval('public.resources_id_seq'::regclass);

ALTER TABLE ONLY public.resurrection_attempts ALTER COLUMN id SET DEFAULT nextval('public.resurrection_attempts_id_seq'::regclass);

ALTER TABLE ONLY public.skills_catalog ALTER COLUMN id SET DEFAULT nextval('public.skills_catalog_id_seq'::regclass);

ALTER TABLE ONLY public.stash ALTER COLUMN id SET DEFAULT nextval('public.stash_id_seq'::regclass);

ALTER TABLE ONLY public.tactical_room_chat_messages ALTER COLUMN id SET DEFAULT nextval('public.tactical_room_chat_messages_id_seq'::regclass);

ALTER TABLE ONLY public.team_planning_chat_messages ALTER COLUMN id SET DEFAULT nextval('public.team_planning_chat_messages_id_seq'::regclass);

ALTER TABLE ONLY public.tournament_instances ALTER COLUMN id SET DEFAULT nextval('public.tournament_instances_id_seq'::regclass);

ALTER TABLE ONLY public.tournament_templates ALTER COLUMN id SET DEFAULT nextval('public.tournament_templates_id_seq'::regclass);

ALTER TABLE ONLY public.users ALTER COLUMN id SET DEFAULT nextval('public.users_id_seq'::regclass);

ALTER TABLE ONLY public.equipment
    ADD CONSTRAINT _hero_slot_uc UNIQUE (hero_id, slot);

ALTER TABLE ONLY public.stash
    ADD CONSTRAINT _user_item_uc UNIQUE (user_id, item_id);

ALTER TABLE ONLY public.alliance_members
    ADD CONSTRAINT alliance_members_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.alliance_war_chests
    ADD CONSTRAINT alliance_war_chests_alliance_id_key UNIQUE (alliance_id);

ALTER TABLE ONLY public.alliance_war_chests
    ADD CONSTRAINT alliance_war_chests_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.alliances
    ADD CONSTRAINT alliances_name_key UNIQUE (name);

ALTER TABLE ONLY public.alliances
    ADD CONSTRAINT alliances_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.alliances
    ADD CONSTRAINT alliances_tag_key UNIQUE (tag);

ALTER TABLE ONLY public.announcements
    ADD CONSTRAINT announcements_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.armor_items
    ADD CONSTRAINT armor_items_name_key UNIQUE (name);

ALTER TABLE ONLY public.armor_items
    ADD CONSTRAINT armor_items_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.armor_set_bonuses
    ADD CONSTRAINT armor_set_bonuses_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.auction_lots
    ADD CONSTRAINT auction_lots_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.auctions
    ADD CONSTRAINT auctions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.auto_bids
    ADD CONSTRAINT auto_bids_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.battle_bets
    ADD CONSTRAINT battle_bets_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.battle_queue
    ADD CONSTRAINT battle_queue_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.battle_results
    ADD CONSTRAINT battle_results_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.battle_results
    ADD CONSTRAINT battle_results_room_id_key UNIQUE (room_id);

ALTER TABLE ONLY public.battle_room_chat_messages
    ADD CONSTRAINT battle_room_chat_messages_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.battle_room_participants
    ADD CONSTRAINT battle_room_participants_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.battle_rooms_lobby
    ADD CONSTRAINT battle_rooms_lobby_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.battle_rooms
    ADD CONSTRAINT battle_rooms_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.betting_markets
    ADD CONSTRAINT betting_markets_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.bids
    ADD CONSTRAINT bids_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.chat_messages
    ADD CONSTRAINT chat_messages_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.clan_activity_log
    ADD CONSTRAINT clan_activity_log_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.clan_applications
    ADD CONSTRAINT clan_applications_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.clan_chat_messages
    ADD CONSTRAINT clan_chat_messages_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.clan_meetup_participants
    ADD CONSTRAINT clan_meetup_participants_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.clan_meetups
    ADD CONSTRAINT clan_meetups_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.clan_members
    ADD CONSTRAINT clan_members_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.clan_storage_items
    ADD CONSTRAINT clan_storage_items_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.clan_storage_transactions
    ADD CONSTRAINT clan_storage_transactions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.clans
    ADD CONSTRAINT clans_name_key UNIQUE (name);

ALTER TABLE ONLY public.clans
    ADD CONSTRAINT clans_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.combat_v2_battle_checkpoints
    ADD CONSTRAINT combat_v2_battle_checkpoints_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.combat_v2_battle_events
    ADD CONSTRAINT combat_v2_battle_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.combat_v2_battle_participants
    ADD CONSTRAINT combat_v2_battle_participants_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.combat_v2_battles
    ADD CONSTRAINT combat_v2_battles_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.combat_v2_replay_manifests
    ADD CONSTRAINT combat_v2_replay_manifests_battle_id_key UNIQUE (battle_id);

ALTER TABLE ONLY public.combat_v2_replay_manifests
    ADD CONSTRAINT combat_v2_replay_manifests_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.craft_admin_actions
    ADD CONSTRAINT craft_admin_actions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.craft_completion_journal
    ADD CONSTRAINT craft_completion_journal_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.craft_disenchant_journal
    ADD CONSTRAINT craft_disenchant_journal_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.craft_input_reservations
    ADD CONSTRAINT craft_input_reservations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.craft_outbox
    ADD CONSTRAINT craft_outbox_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.craft_outputs
    ADD CONSTRAINT craft_outputs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.craft_queue
    ADD CONSTRAINT craft_queue_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.craft_recipe_resources
    ADD CONSTRAINT craft_recipe_resources_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.craft_recipes
    ADD CONSTRAINT craft_recipes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.craft_resource_effects
    ADD CONSTRAINT craft_resource_effects_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.crafted_items
    ADD CONSTRAINT crafted_items_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.currency_purchases
    ADD CONSTRAINT currency_purchases_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.currency_transactions
    ADD CONSTRAINT currency_transactions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.daily_quest_templates
    ADD CONSTRAINT daily_quest_templates_code_key UNIQUE (code);

ALTER TABLE ONLY public.daily_quest_templates
    ADD CONSTRAINT daily_quest_templates_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.equipment
    ADD CONSTRAINT equipment_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.event_definitions
    ADD CONSTRAINT event_definitions_name_key UNIQUE (name);

ALTER TABLE ONLY public.event_definitions
    ADD CONSTRAINT event_definitions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.event_instances
    ADD CONSTRAINT event_instances_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_body_parts
    ADD CONSTRAINT hero_body_parts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_combat_stats
    ADD CONSTRAINT hero_combat_stats_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_generation_layers
    ADD CONSTRAINT hero_generation_layers_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_heal_orders
    ADD CONSTRAINT hero_heal_orders_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_hidden_traits
    ADD CONSTRAINT hero_hidden_traits_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_history
    ADD CONSTRAINT hero_history_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_orders
    ADD CONSTRAINT hero_orders_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_pair_trust
    ADD CONSTRAINT hero_pair_trust_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_perks
    ADD CONSTRAINT hero_perks_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_resurrection_events
    ADD CONSTRAINT hero_resurrection_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_skill_effects
    ADD CONSTRAINT hero_skill_effects_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_skills
    ADD CONSTRAINT hero_skills_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_stats
    ADD CONSTRAINT hero_stats_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_tags
    ADD CONSTRAINT hero_tags_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.hero_titles
    ADD CONSTRAINT hero_titles_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.heroes
    ADD CONSTRAINT heroes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.inventory_slots
    ADD CONSTRAINT inventory_slots_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.item_instances
    ADD CONSTRAINT item_instances_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.item_ownership_migration_conflicts
    ADD CONSTRAINT item_ownership_migration_conflicts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.item_ownership
    ADD CONSTRAINT item_ownership_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.items
    ADD CONSTRAINT items_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.leaderboard
    ADD CONSTRAINT leaderboard_pkey PRIMARY KEY (user_id);

ALTER TABLE ONLY public.live_battle_event_logs
    ADD CONSTRAINT live_battle_event_logs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.live_battle_hero_results
    ADD CONSTRAINT live_battle_hero_results_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.live_battle_sessions
    ADD CONSTRAINT live_battle_sessions_battle_uuid_key UNIQUE (battle_uuid);

ALTER TABLE ONLY public.live_battle_sessions
    ADD CONSTRAINT live_battle_sessions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.match_bets
    ADD CONSTRAINT match_bets_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.mob_templates
    ADD CONSTRAINT mob_templates_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.offline_messages
    ADD CONSTRAINT offline_messages_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.perks
    ADD CONSTRAINT perks_name_key UNIQUE (name);

ALTER TABLE ONLY public.perks
    ADD CONSTRAINT perks_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.player_armor_inventory
    ADD CONSTRAINT player_armor_inventory_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.player_daily_quests
    ADD CONSTRAINT player_daily_quests_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.player_resource_inventory
    ADD CONSTRAINT player_resource_inventory_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.player_streaks
    ADD CONSTRAINT player_streaks_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.player_streaks
    ADD CONSTRAINT player_streaks_user_id_key UNIQUE (user_id);

ALTER TABLE ONLY public.pve_battle_logs
    ADD CONSTRAINT pve_battle_logs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.pvp_battle_logs
    ADD CONSTRAINT pvp_battle_logs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.pvp_matches
    ADD CONSTRAINT pvp_matches_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.quantum_crafted_items
    ADD CONSTRAINT quantum_crafted_items_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.quantum_equipment
    ADD CONSTRAINT quantum_equipment_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.quantum_heroes
    ADD CONSTRAINT quantum_heroes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.quantum_recipes
    ADD CONSTRAINT quantum_recipes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.quantum_resources
    ADD CONSTRAINT quantum_resources_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_access_scores
    ADD CONSTRAINT raid_access_scores_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_admin_actions
    ADD CONSTRAINT raid_admin_actions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_arena_instances
    ADD CONSTRAINT raid_arena_instances_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_battle_logs
    ADD CONSTRAINT raid_battle_logs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_battle_logs
    ADD CONSTRAINT raid_battle_logs_room_id_key UNIQUE (room_id);

ALTER TABLE ONLY public.raid_boss_history
    ADD CONSTRAINT raid_boss_history_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_boss_identities
    ADD CONSTRAINT raid_boss_identities_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_boss_incarnations
    ADD CONSTRAINT raid_boss_incarnations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_boss_mutations
    ADD CONSTRAINT raid_boss_mutations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_boss_phases
    ADD CONSTRAINT raid_boss_phases_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_boss_progress
    ADD CONSTRAINT raid_boss_progress_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_boss_progress
    ADD CONSTRAINT raid_boss_progress_template_id_key UNIQUE (template_id);

ALTER TABLE ONLY public.raid_boss_spawns
    ADD CONSTRAINT raid_boss_spawns_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_boss_templates
    ADD CONSTRAINT raid_boss_templates_code_key UNIQUE (code);

ALTER TABLE ONLY public.raid_boss_templates
    ADD CONSTRAINT raid_boss_templates_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_bosses
    ADD CONSTRAINT raid_bosses_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_canonical_rooms
    ADD CONSTRAINT raid_canonical_rooms_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_catalog_publications
    ADD CONSTRAINT raid_catalog_publications_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_catalog_versions
    ADD CONSTRAINT raid_catalog_versions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_coalition_clans
    ADD CONSTRAINT raid_coalition_clans_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_coalitions
    ADD CONSTRAINT raid_coalitions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_combat_linkages
    ADD CONSTRAINT raid_combat_linkages_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_contribution_snapshots
    ADD CONSTRAINT raid_contribution_snapshots_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_contributions
    ADD CONSTRAINT raid_contributions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_drop_entries
    ADD CONSTRAINT raid_drop_entries_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_drops
    ADD CONSTRAINT raid_drops_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_hero_reservations
    ADD CONSTRAINT raid_hero_reservations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_lifecycle_leases
    ADD CONSTRAINT raid_lifecycle_leases_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_lifecycle_transitions
    ADD CONSTRAINT raid_lifecycle_transitions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_outbox
    ADD CONSTRAINT raid_outbox_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_participants
    ADD CONSTRAINT raid_participants_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_registrations
    ADD CONSTRAINT raid_registrations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_reward_rolls
    ADD CONSTRAINT raid_reward_rolls_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_reward_settlements
    ADD CONSTRAINT raid_reward_settlements_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_room_cancellation_votes
    ADD CONSTRAINT raid_room_cancellation_votes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_room_clans
    ADD CONSTRAINT raid_room_clans_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_room_lock_snapshots
    ADD CONSTRAINT raid_room_lock_snapshots_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_room_participants
    ADD CONSTRAINT raid_room_participants_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_rooms
    ADD CONSTRAINT raid_rooms_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_settlement_effects
    ADD CONSTRAINT raid_settlement_effects_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_ticket_reservations
    ADD CONSTRAINT raid_ticket_reservations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_tickets
    ADD CONSTRAINT raid_tickets_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_tournament_matches
    ADD CONSTRAINT raid_tournament_matches_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.raid_tournaments
    ADD CONSTRAINT raid_tournaments_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.recipe_drops
    ADD CONSTRAINT recipe_drops_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.resources
    ADD CONSTRAINT resources_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.resurrection_attempts
    ADD CONSTRAINT resurrection_attempts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.skills_catalog
    ADD CONSTRAINT skills_catalog_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.stash
    ADD CONSTRAINT stash_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tactical_room_chat_messages
    ADD CONSTRAINT tactical_room_chat_messages_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.team_planning_chat_messages
    ADD CONSTRAINT team_planning_chat_messages_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tournament_instances
    ADD CONSTRAINT tournament_instances_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tournament_templates
    ADD CONSTRAINT tournament_templates_name_key UNIQUE (name);

ALTER TABLE ONLY public.tournament_templates
    ADD CONSTRAINT tournament_templates_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.alliance_members
    ADD CONSTRAINT uq_alliance_clan UNIQUE (alliance_id, clan_id);

ALTER TABLE ONLY public.battle_bets
    ADD CONSTRAINT uq_battle_bet_bettor_hero UNIQUE (bettor_id, hero_id);

ALTER TABLE ONLY public.match_bets
    ADD CONSTRAINT uq_bet_per_market UNIQUE (market_id, bettor_id);

ALTER TABLE ONLY public.raid_boss_phases
    ADD CONSTRAINT uq_boss_phase UNIQUE (template_id, phase_number);

ALTER TABLE ONLY public.clan_applications
    ADD CONSTRAINT uq_clan_application UNIQUE (clan_id, user_id);

ALTER TABLE ONLY public.raid_access_scores
    ADD CONSTRAINT uq_clan_cycle UNIQUE (clan_id, cycle_key);

ALTER TABLE ONLY public.clan_members
    ADD CONSTRAINT uq_clan_member UNIQUE (clan_id, user_id);

ALTER TABLE ONLY public.clan_storage_items
    ADD CONSTRAINT uq_clan_storage_item UNIQUE (clan_id, item_type, item_id);

ALTER TABLE ONLY public.raid_coalition_clans
    ADD CONSTRAINT uq_coalition_clan UNIQUE (coalition_id, clan_id);

ALTER TABLE ONLY public.combat_v2_battle_checkpoints
    ADD CONSTRAINT uq_combat_v2_battle_checkpoint_tick UNIQUE (battle_id, tick);

ALTER TABLE ONLY public.combat_v2_battle_participants
    ADD CONSTRAINT uq_combat_v2_battle_combatant UNIQUE (battle_id, combatant_id);

ALTER TABLE ONLY public.combat_v2_battle_events
    ADD CONSTRAINT uq_combat_v2_battle_seq UNIQUE (battle_id, seq);

ALTER TABLE ONLY public.raid_contributions
    ADD CONSTRAINT uq_contribution_hero UNIQUE (room_id, hero_id);

ALTER TABLE ONLY public.craft_admin_actions
    ADD CONSTRAINT uq_craft_admin_action_key UNIQUE (action_key);

ALTER TABLE ONLY public.craft_completion_journal
    ADD CONSTRAINT uq_craft_completion_job UNIQUE (craft_job_id);

ALTER TABLE ONLY public.craft_completion_journal
    ADD CONSTRAINT uq_craft_completion_operation UNIQUE (operation_key);

ALTER TABLE ONLY public.craft_disenchant_journal
    ADD CONSTRAINT uq_craft_disenchant_operation UNIQUE (operation_key);

ALTER TABLE ONLY public.craft_disenchant_journal
    ADD CONSTRAINT uq_craft_disenchant_source UNIQUE (source_item_instance_id);

ALTER TABLE ONLY public.craft_input_reservations
    ADD CONSTRAINT uq_craft_input_job_instance UNIQUE (craft_job_id, reserved_item_instance_id);

ALTER TABLE ONLY public.craft_outbox
    ADD CONSTRAINT uq_craft_outbox_business_key UNIQUE (business_key);

ALTER TABLE ONLY public.craft_outputs
    ADD CONSTRAINT uq_craft_output_instance UNIQUE (item_instance_id);

ALTER TABLE ONLY public.craft_outputs
    ADD CONSTRAINT uq_craft_output_job_index UNIQUE (craft_job_id, output_index);

ALTER TABLE ONLY public.craft_resource_effects
    ADD CONSTRAINT uq_craft_resource_effect_key UNIQUE (effect_key);

ALTER TABLE ONLY public.currency_purchases
    ADD CONSTRAINT uq_currency_stripe_intent UNIQUE (stripe_payment_intent);

ALTER TABLE ONLY public.hero_heal_orders
    ADD CONSTRAINT uq_heal_order_part UNIQUE (hero_id, part_name);

ALTER TABLE ONLY public.hero_body_parts
    ADD CONSTRAINT uq_hero_body_part UNIQUE (hero_id, part_name);

ALTER TABLE ONLY public.hero_generation_layers
    ADD CONSTRAINT uq_hero_gen_layer UNIQUE (hero_id, layer_index);

ALTER TABLE ONLY public.hero_hidden_traits
    ADD CONSTRAINT uq_hero_hidden_trait UNIQUE (hero_id, trait_code);

ALTER TABLE ONLY public.hero_pair_trust
    ADD CONSTRAINT uq_hero_pair_trust_ab UNIQUE (hero_a_id, hero_b_id);

ALTER TABLE ONLY public.hero_perks
    ADD CONSTRAINT uq_hero_perk_hero_perk UNIQUE (hero_id, perk_id);

ALTER TABLE ONLY public.hero_skills
    ADD CONSTRAINT uq_hero_skill_slot UNIQUE (hero_id, slot_index);

ALTER TABLE ONLY public.hero_tags
    ADD CONSTRAINT uq_hero_tag UNIQUE (hero_id, tag_code);

ALTER TABLE ONLY public.hero_titles
    ADD CONSTRAINT uq_hero_title UNIQUE (hero_id, title_code);

ALTER TABLE ONLY public.inventory_slots
    ADD CONSTRAINT uq_inventory_slot_user_index UNIQUE (user_id, slot_index);

ALTER TABLE ONLY public.item_ownership
    ADD CONSTRAINT uq_item_ownership_instance UNIQUE (item_instance_id);

ALTER TABLE ONLY public.betting_markets
    ADD CONSTRAINT uq_market_match UNIQUE (match_type, match_id);

ALTER TABLE ONLY public.clan_meetup_participants
    ADD CONSTRAINT uq_meetup_participant UNIQUE (meetup_id, user_id);

ALTER TABLE ONLY public.player_daily_quests
    ADD CONSTRAINT uq_player_quest_cycle UNIQUE (user_id, template_id, cycle_key);

ALTER TABLE ONLY public.player_resource_inventory
    ADD CONSTRAINT uq_player_resource_inv UNIQUE (user_id, resource_id);

ALTER TABLE ONLY public.raid_admin_actions
    ADD CONSTRAINT uq_raid_admin_action_idempotency UNIQUE (idempotency_key);

ALTER TABLE ONLY public.raid_boss_identities
    ADD CONSTRAINT uq_raid_boss_identity_catalog_code UNIQUE (catalog_version_id, canonical_code);

ALTER TABLE ONLY public.raid_room_cancellation_votes
    ADD CONSTRAINT uq_raid_cancel_vote_operation UNIQUE (operation_key);

ALTER TABLE ONLY public.raid_room_cancellation_votes
    ADD CONSTRAINT uq_raid_cancel_vote_state UNIQUE (room_id, user_id, state_version);

ALTER TABLE ONLY public.raid_catalog_versions
    ADD CONSTRAINT uq_raid_catalog_key_version UNIQUE (catalog_key, version);

ALTER TABLE ONLY public.raid_catalog_publications
    ADD CONSTRAINT uq_raid_catalog_publication_operation UNIQUE (operation_key);

ALTER TABLE ONLY public.raid_catalog_publications
    ADD CONSTRAINT uq_raid_catalog_publication_version UNIQUE (catalog_version_id);

ALTER TABLE ONLY public.raid_combat_linkages
    ADD CONSTRAINT uq_raid_combat_battle_uuid UNIQUE (combat_battle_uuid);

ALTER TABLE ONLY public.raid_combat_linkages
    ADD CONSTRAINT uq_raid_combat_linkage_room UNIQUE (room_id);

ALTER TABLE ONLY public.raid_combat_linkages
    ADD CONSTRAINT uq_raid_combat_logical_operation UNIQUE (logical_operation_key);

ALTER TABLE ONLY public.raid_contribution_snapshots
    ADD CONSTRAINT uq_raid_contribution_key UNIQUE (contribution_key);

ALTER TABLE ONLY public.raid_hero_reservations
    ADD CONSTRAINT uq_raid_hero_reservation_business UNIQUE (reservation_business_key);

ALTER TABLE ONLY public.raid_boss_incarnations
    ADD CONSTRAINT uq_raid_incarnation_identity_sequence UNIQUE (boss_identity_id, incarnation_sequence);

ALTER TABLE ONLY public.raid_lifecycle_leases
    ADD CONSTRAINT uq_raid_lifecycle_lease_key UNIQUE (lease_key);

ALTER TABLE ONLY public.raid_lifecycle_transitions
    ADD CONSTRAINT uq_raid_lifecycle_transition_operation UNIQUE (operation_key);

ALTER TABLE ONLY public.raid_outbox
    ADD CONSTRAINT uq_raid_outbox_event_key UNIQUE (event_key);

ALTER TABLE ONLY public.raid_room_participants
    ADD CONSTRAINT uq_raid_participant_operation UNIQUE (operation_key);

ALTER TABLE ONLY public.raid_room_participants
    ADD CONSTRAINT uq_raid_participant_reservation UNIQUE (reservation_id);

ALTER TABLE ONLY public.raid_room_participants
    ADD CONSTRAINT uq_raid_participant_room_hero UNIQUE (room_id, hero_id);

ALTER TABLE ONLY public.raid_room_clans
    ADD CONSTRAINT uq_raid_room_clan UNIQUE (room_id, clan_id);

ALTER TABLE ONLY public.raid_canonical_rooms
    ADD CONSTRAINT uq_raid_room_creator_idempotency UNIQUE (creator_user_id, room_idempotency_key);

ALTER TABLE ONLY public.raid_canonical_rooms
    ADD CONSTRAINT uq_raid_room_legacy_reference UNIQUE (legacy_room_id);

ALTER TABLE ONLY public.raid_room_lock_snapshots
    ADD CONSTRAINT uq_raid_room_lock_snapshot UNIQUE (room_id);

ALTER TABLE ONLY public.raid_room_lock_snapshots
    ADD CONSTRAINT uq_raid_room_snapshot_checksum UNIQUE (snapshot_checksum);

ALTER TABLE ONLY public.raid_canonical_rooms
    ADD CONSTRAINT uq_raid_room_start_operation UNIQUE (start_operation_key);

ALTER TABLE ONLY public.raid_reward_settlements
    ADD CONSTRAINT uq_raid_settlement_business UNIQUE (settlement_business_key);

ALTER TABLE ONLY public.raid_settlement_effects
    ADD CONSTRAINT uq_raid_settlement_effect_key UNIQUE (effect_key);

ALTER TABLE ONLY public.raid_reward_settlements
    ADD CONSTRAINT uq_raid_settlement_room UNIQUE (room_id);

ALTER TABLE ONLY public.raid_ticket_reservations
    ADD CONSTRAINT uq_raid_ticket_reservation_business UNIQUE (reservation_business_key);

ALTER TABLE ONLY public.raid_participants
    ADD CONSTRAINT uq_room_hero UNIQUE (room_id, hero_id);

ALTER TABLE ONLY public.battle_room_participants
    ADD CONSTRAINT uq_room_participant_hero UNIQUE (room_id, hero_id);

ALTER TABLE ONLY public.battle_room_participants
    ADD CONSTRAINT uq_room_team_slot UNIQUE (room_id, team, slot_index);

ALTER TABLE ONLY public.armor_set_bonuses
    ADD CONSTRAINT uq_set_bonus_type_pieces UNIQUE (set_type, pieces_required);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT uq_users_nickname UNIQUE (nickname);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);

CREATE INDEX ix_alliances_xp ON public.alliances USING btree (xp);

CREATE INDEX ix_announcements_id ON public.announcements USING btree (id);

CREATE INDEX ix_armor_items_id ON public.armor_items USING btree (id);

CREATE INDEX ix_armor_set_bonuses_id ON public.armor_set_bonuses USING btree (id);

CREATE INDEX ix_auction_lots_end_time ON public.auction_lots USING btree (end_time);

CREATE INDEX ix_auction_lots_hero_id ON public.auction_lots USING btree (hero_id);

CREATE INDEX ix_auction_lots_id ON public.auction_lots USING btree (id);

CREATE INDEX ix_auction_lots_seller_id ON public.auction_lots USING btree (seller_id);

CREATE INDEX ix_auction_lots_status ON public.auction_lots USING btree (status);

CREATE INDEX ix_auctions_end_time ON public.auctions USING btree (end_time);

CREATE INDEX ix_auctions_id ON public.auctions USING btree (id);

CREATE INDEX ix_auctions_item_instance_id ON public.auctions USING btree (item_instance_id);

CREATE INDEX ix_auctions_seller_id ON public.auctions USING btree (seller_id);

CREATE INDEX ix_auctions_status ON public.auctions USING btree (status);

CREATE INDEX ix_auto_bids_id ON public.auto_bids USING btree (id);

CREATE INDEX ix_battle_bets_bettor_id ON public.battle_bets USING btree (bettor_id);

CREATE INDEX ix_battle_bets_created_at ON public.battle_bets USING btree (created_at);

CREATE INDEX ix_battle_bets_hero_id ON public.battle_bets USING btree (hero_id);

CREATE INDEX ix_battle_bets_id ON public.battle_bets USING btree (id);

CREATE INDEX ix_battle_queue_created_at ON public.battle_queue USING btree (created_at);

CREATE UNIQUE INDEX ix_battle_queue_hero_id ON public.battle_queue USING btree (hero_id);

CREATE INDEX ix_battle_queue_id ON public.battle_queue USING btree (id);

CREATE UNIQUE INDEX ix_battle_queue_player_id ON public.battle_queue USING btree (player_id);

CREATE INDEX ix_battle_results_id ON public.battle_results USING btree (id);

CREATE INDEX ix_battle_room_chat_messages_created_at ON public.battle_room_chat_messages USING btree (created_at);

CREATE INDEX ix_battle_room_chat_messages_id ON public.battle_room_chat_messages USING btree (id);

CREATE INDEX ix_battle_room_chat_messages_room_id ON public.battle_room_chat_messages USING btree (room_id);

CREATE INDEX ix_battle_room_chat_messages_sender_id ON public.battle_room_chat_messages USING btree (sender_id);

CREATE INDEX ix_battle_room_participants_hero_id ON public.battle_room_participants USING btree (hero_id);

CREATE INDEX ix_battle_room_participants_id ON public.battle_room_participants USING btree (id);

CREATE INDEX ix_battle_room_participants_room_id ON public.battle_room_participants USING btree (room_id);

CREATE INDEX ix_battle_room_participants_user_id ON public.battle_room_participants USING btree (user_id);

CREATE INDEX ix_battle_rooms_id ON public.battle_rooms USING btree (id);

CREATE INDEX ix_battle_rooms_lobby_created_at ON public.battle_rooms_lobby USING btree (created_at);

CREATE INDEX ix_battle_rooms_lobby_id ON public.battle_rooms_lobby USING btree (id);

CREATE INDEX ix_battle_rooms_lobby_mode ON public.battle_rooms_lobby USING btree (mode);

CREATE INDEX ix_battle_rooms_lobby_owner_user_id ON public.battle_rooms_lobby USING btree (owner_user_id);

CREATE INDEX ix_battle_rooms_lobby_status ON public.battle_rooms_lobby USING btree (status);

CREATE INDEX ix_battle_rooms_mode ON public.battle_rooms USING btree (mode);

CREATE INDEX ix_betting_markets_status ON public.betting_markets USING btree (status);

CREATE INDEX ix_bids_auction_id ON public.bids USING btree (auction_id);

CREATE INDEX ix_bids_bidder_id ON public.bids USING btree (bidder_id);

CREATE INDEX ix_bids_id ON public.bids USING btree (id);

CREATE INDEX ix_bids_lot_id ON public.bids USING btree (lot_id);

CREATE UNIQUE INDEX ix_bids_request_id ON public.bids USING btree (request_id);

CREATE INDEX ix_chat_messages_id ON public.chat_messages USING btree (id);

CREATE INDEX ix_clan_activity_log_clan_id ON public.clan_activity_log USING btree (clan_id);

CREATE INDEX ix_clan_activity_log_id ON public.clan_activity_log USING btree (id);

CREATE INDEX ix_clan_applications_clan_id ON public.clan_applications USING btree (clan_id);

CREATE INDEX ix_clan_applications_id ON public.clan_applications USING btree (id);

CREATE INDEX ix_clan_applications_user_id ON public.clan_applications USING btree (user_id);

CREATE INDEX ix_clan_chat_messages_clan_id ON public.clan_chat_messages USING btree (clan_id);

CREATE INDEX ix_clan_chat_messages_created_at ON public.clan_chat_messages USING btree (created_at);

CREATE INDEX ix_clan_chat_messages_id ON public.clan_chat_messages USING btree (id);

CREATE INDEX ix_clan_meetup_participants_id ON public.clan_meetup_participants USING btree (id);

CREATE INDEX ix_clan_meetup_participants_meetup_id ON public.clan_meetup_participants USING btree (meetup_id);

CREATE INDEX ix_clan_meetups_clan_id ON public.clan_meetups USING btree (clan_id);

CREATE INDEX ix_clan_meetups_id ON public.clan_meetups USING btree (id);

CREATE INDEX ix_clan_members_clan_id ON public.clan_members USING btree (clan_id);

CREATE INDEX ix_clan_members_id ON public.clan_members USING btree (id);

CREATE INDEX ix_clan_members_user_id ON public.clan_members USING btree (user_id);

CREATE INDEX ix_clan_storage_items_clan_id ON public.clan_storage_items USING btree (clan_id);

CREATE INDEX ix_clan_storage_items_id ON public.clan_storage_items USING btree (id);

CREATE INDEX ix_clan_storage_transactions_clan_id ON public.clan_storage_transactions USING btree (clan_id);

CREATE INDEX ix_clan_storage_transactions_id ON public.clan_storage_transactions USING btree (id);

CREATE INDEX ix_clans_id ON public.clans USING btree (id);

CREATE INDEX ix_clans_owner_id ON public.clans USING btree (owner_id);

CREATE UNIQUE INDEX ix_clans_slug ON public.clans USING btree (slug);

CREATE INDEX ix_combat_v2_battle_checkpoints_battle_id ON public.combat_v2_battle_checkpoints USING btree (battle_id);

CREATE INDEX ix_combat_v2_battle_events_actor_combatant_id ON public.combat_v2_battle_events USING btree (actor_combatant_id);

CREATE INDEX ix_combat_v2_battle_events_battle_id ON public.combat_v2_battle_events USING btree (battle_id);

CREATE INDEX ix_combat_v2_battle_events_event_type ON public.combat_v2_battle_events USING btree (event_type);

CREATE INDEX ix_combat_v2_battle_events_primary_target_combatant_id ON public.combat_v2_battle_events USING btree (primary_target_combatant_id);

CREATE INDEX ix_combat_v2_battle_events_tick ON public.combat_v2_battle_events USING btree (tick);

CREATE INDEX ix_combat_v2_battle_participants_battle_id ON public.combat_v2_battle_participants USING btree (battle_id);

CREATE INDEX ix_combat_v2_battle_participants_hero_id ON public.combat_v2_battle_participants USING btree (hero_id);

CREATE INDEX ix_combat_v2_battle_participants_team_id ON public.combat_v2_battle_participants USING btree (team_id);

CREATE INDEX ix_combat_v2_battle_participants_user_id ON public.combat_v2_battle_participants USING btree (user_id);

CREATE UNIQUE INDEX ix_combat_v2_battles_battle_uuid ON public.combat_v2_battles USING btree (battle_uuid);

CREATE INDEX ix_combat_v2_battles_mode ON public.combat_v2_battles USING btree (mode);

CREATE INDEX ix_combat_v2_battles_room_id ON public.combat_v2_battles USING btree (room_id);

CREATE INDEX ix_combat_v2_battles_snapshot_checksum ON public.combat_v2_battles USING btree (snapshot_checksum);

CREATE INDEX ix_combat_v2_battles_status ON public.combat_v2_battles USING btree (status);

CREATE INDEX ix_combat_v2_checkpoints_battle_seq_after ON public.combat_v2_battle_checkpoints USING btree (battle_id, seq_after);

CREATE INDEX ix_combat_v2_events_battle_tick_seq ON public.combat_v2_battle_events USING btree (battle_id, tick, seq);

CREATE INDEX ix_combat_v2_events_battle_type_tick ON public.combat_v2_battle_events USING btree (battle_id, event_type, tick);

CREATE INDEX ix_combat_v2_participants_battle_hero ON public.combat_v2_battle_participants USING btree (battle_id, hero_id);

CREATE INDEX ix_combat_v2_participants_battle_team_slot ON public.combat_v2_battle_participants USING btree (battle_id, team_id, slot_index);

CREATE INDEX ix_combat_v2_replay_manifests_battle_uuid ON public.combat_v2_replay_manifests USING btree (battle_uuid);

CREATE INDEX ix_combat_v2_replay_manifests_room_id ON public.combat_v2_replay_manifests USING btree (room_id);

CREATE INDEX ix_craft_admin_actions_target ON public.craft_admin_actions USING btree (target_id, action_type);

CREATE INDEX ix_craft_input_reservations_job ON public.craft_input_reservations USING btree (craft_job_id);

CREATE INDEX ix_craft_outbox_lease_eligibility ON public.craft_outbox USING btree (state, next_attempt_at, lease_expires_at);

CREATE INDEX ix_craft_outbox_pending ON public.craft_outbox USING btree (delivered_at, created_at);

CREATE INDEX ix_craft_outputs_job ON public.craft_outputs USING btree (craft_job_id);

CREATE UNIQUE INDEX ix_craft_queue_operation_key ON public.craft_queue USING btree (operation_key);

CREATE INDEX ix_craft_queue_retry_eligibility ON public.craft_queue USING btree (status, next_attempt_at, claim_expires_at);

CREATE INDEX ix_craft_recipe_resources_item_template_id ON public.craft_recipe_resources USING btree (item_template_id);

CREATE INDEX ix_currency_purchases_user ON public.currency_purchases USING btree (user_id);

CREATE INDEX ix_currency_transactions_id ON public.currency_transactions USING btree (id);

CREATE INDEX ix_currency_transactions_user_id ON public.currency_transactions USING btree (user_id);

CREATE INDEX ix_equipment_id ON public.equipment USING btree (id);

CREATE INDEX ix_equipment_item_instance_id ON public.equipment USING btree (item_instance_id);

CREATE INDEX ix_heal_orders_status ON public.hero_heal_orders USING btree (status, completes_at);

CREATE INDEX ix_hero_body_parts_hero ON public.hero_body_parts USING btree (hero_id);

CREATE INDEX ix_hero_body_parts_hero_id ON public.hero_body_parts USING btree (hero_id);

CREATE INDEX ix_hero_body_parts_id ON public.hero_body_parts USING btree (id);

CREATE UNIQUE INDEX ix_hero_combat_stats_hero_id ON public.hero_combat_stats USING btree (hero_id);

CREATE INDEX ix_hero_combat_stats_id ON public.hero_combat_stats USING btree (id);

CREATE INDEX ix_hero_gen_layers_hero ON public.hero_generation_layers USING btree (hero_id);

CREATE INDEX ix_hero_generation_layers_hero_id ON public.hero_generation_layers USING btree (hero_id);

CREATE INDEX ix_hero_generation_layers_id ON public.hero_generation_layers USING btree (id);

CREATE INDEX ix_hero_hidden_traits_hero ON public.hero_hidden_traits USING btree (hero_id);

CREATE INDEX ix_hero_hidden_traits_hero_id ON public.hero_hidden_traits USING btree (hero_id);

CREATE INDEX ix_hero_hidden_traits_id ON public.hero_hidden_traits USING btree (id);

CREATE INDEX ix_hero_history_hero_event ON public.hero_history USING btree (hero_id, event_type);

CREATE INDEX ix_hero_history_hero_id ON public.hero_history USING btree (hero_id);

CREATE INDEX ix_hero_history_id ON public.hero_history USING btree (id);

CREATE INDEX ix_hero_orders_id ON public.hero_orders USING btree (id);

CREATE INDEX ix_hero_orders_room_id ON public.hero_orders USING btree (room_id);

CREATE INDEX ix_hero_pair_trust_hero_a_id ON public.hero_pair_trust USING btree (hero_a_id);

CREATE INDEX ix_hero_pair_trust_hero_b_id ON public.hero_pair_trust USING btree (hero_b_id);

CREATE INDEX ix_hero_perks_hero_active ON public.hero_perks USING btree (hero_id, is_active);

CREATE INDEX ix_hero_perks_hero_id ON public.hero_perks USING btree (hero_id);

CREATE INDEX ix_hero_perks_id ON public.hero_perks USING btree (id);

CREATE INDEX ix_hero_perks_perk_id ON public.hero_perks USING btree (perk_id);

CREATE INDEX ix_hero_resurrection_events_hero_id ON public.hero_resurrection_events USING btree (hero_id);

CREATE INDEX ix_hero_resurrection_events_id ON public.hero_resurrection_events USING btree (id);

CREATE INDEX ix_hero_skill_effects_hero_skill_id ON public.hero_skill_effects USING btree (hero_skill_id);

CREATE INDEX ix_hero_skill_effects_id ON public.hero_skill_effects USING btree (id);

CREATE INDEX ix_hero_skills_hero ON public.hero_skills USING btree (hero_id);

CREATE INDEX ix_hero_skills_hero_id ON public.hero_skills USING btree (hero_id);

CREATE INDEX ix_hero_skills_id ON public.hero_skills USING btree (id);

CREATE INDEX ix_hero_skills_skill_code ON public.hero_skills USING btree (skill_code);

CREATE UNIQUE INDEX ix_hero_stats_hero_id ON public.hero_stats USING btree (hero_id);

CREATE INDEX ix_hero_stats_id ON public.hero_stats USING btree (id);

CREATE INDEX ix_hero_tags_hero_group ON public.hero_tags USING btree (hero_id, tag_group);

CREATE INDEX ix_hero_tags_hero_id ON public.hero_tags USING btree (hero_id);

CREATE INDEX ix_hero_tags_id ON public.hero_tags USING btree (id);

CREATE INDEX ix_hero_titles_hero ON public.hero_titles USING btree (hero_id);

CREATE INDEX ix_hero_titles_hero_id ON public.hero_titles USING btree (hero_id);

CREATE INDEX ix_hero_titles_id ON public.hero_titles USING btree (id);

CREATE INDEX ix_heroes_deleted_at ON public.heroes USING btree (deleted_at);

CREATE INDEX ix_heroes_id ON public.heroes USING btree (id);

CREATE INDEX ix_heroes_is_deleted ON public.heroes USING btree (is_deleted);

CREATE INDEX ix_heroes_owner_deleted ON public.heroes USING btree (owner_id, is_deleted);

CREATE INDEX ix_heroes_owner_id ON public.heroes USING btree (owner_id);

CREATE INDEX ix_heroes_primary_role ON public.heroes USING btree (primary_role);

CREATE INDEX ix_inventory_slots_id ON public.inventory_slots USING btree (id);

CREATE INDEX ix_inventory_slots_item_instance_id ON public.inventory_slots USING btree (item_instance_id);

CREATE INDEX ix_inventory_slots_slot_index ON public.inventory_slots USING btree (slot_index);

CREATE INDEX ix_inventory_slots_user_id ON public.inventory_slots USING btree (user_id);

CREATE INDEX ix_item_instances_id ON public.item_instances USING btree (id);

CREATE INDEX ix_item_instances_owner_user_id ON public.item_instances USING btree (owner_user_id);

CREATE INDEX ix_item_instances_template_item_id ON public.item_instances USING btree (template_item_id);

CREATE INDEX ix_item_ownership_active_craft_job ON public.item_ownership USING btree (craft_job_id) WHERE ((location_type)::text = 'CRAFT_RESERVED'::text);

CREATE INDEX ix_item_ownership_instance ON public.item_ownership USING btree (item_instance_id);

CREATE INDEX ix_item_ownership_owner ON public.item_ownership USING btree (owner_user_id);

CREATE INDEX ix_item_ownership_state ON public.item_ownership USING btree (location_type);

CREATE INDEX ix_items_id ON public.items USING btree (id);

CREATE INDEX ix_lbel_event_type ON public.live_battle_event_logs USING btree (event_type);

CREATE INDEX ix_lbel_session ON public.live_battle_event_logs USING btree (session_id);

CREATE INDEX ix_lbel_tick ON public.live_battle_event_logs USING btree (tick);

CREATE INDEX ix_lbhr_session ON public.live_battle_hero_results USING btree (session_id);

CREATE INDEX ix_lbhr_user ON public.live_battle_hero_results USING btree (user_id);

CREATE INDEX ix_lbs_created ON public.live_battle_sessions USING btree (created_at);

CREATE INDEX ix_lbs_status ON public.live_battle_sessions USING btree (status);

CREATE INDEX ix_lbs_uuid ON public.live_battle_sessions USING btree (battle_uuid);

CREATE INDEX ix_match_bets_bettor ON public.match_bets USING btree (bettor_id);

CREATE INDEX ix_offline_messages_id ON public.offline_messages USING btree (id);

CREATE INDEX ix_pdq_user_cycle ON public.player_daily_quests USING btree (user_id, cycle_key);

CREATE INDEX ix_player_armor_inventory_id ON public.player_armor_inventory USING btree (id);

CREATE INDEX ix_player_resource_inventory_id ON public.player_resource_inventory USING btree (id);

CREATE INDEX ix_quantum_crafted_items_id ON public.quantum_crafted_items USING btree (id);

CREATE INDEX ix_quantum_equipment_id ON public.quantum_equipment USING btree (id);

CREATE INDEX ix_quantum_heroes_id ON public.quantum_heroes USING btree (id);

CREATE INDEX ix_quantum_recipes_id ON public.quantum_recipes USING btree (id);

CREATE INDEX ix_quantum_resources_id ON public.quantum_resources USING btree (id);

CREATE UNIQUE INDEX ix_raid_active_hero_reservation ON public.raid_hero_reservations USING btree (hero_id) WHERE ((state)::text = ANY (ARRAY[('PREPARING'::character varying)::text, ('LOCKED'::character varying)::text, ('READY_COUNTDOWN'::character varying)::text, ('STARTING'::character varying)::text, ('RUNNING'::character varying)::text]));

CREATE UNIQUE INDEX ix_raid_canonical_room_active_challenge ON public.raid_canonical_rooms USING btree (incarnation_id) WHERE ((is_active_challenge = true) AND ((state)::text = ANY (ARRAY[('LOCKED'::character varying)::text, ('READY_COUNTDOWN'::character varying)::text, ('STARTING'::character varying)::text, ('RUNNING'::character varying)::text])));

CREATE INDEX ix_raid_canonical_room_queue ON public.raid_canonical_rooms USING btree (incarnation_id, queue_position);

CREATE UNIQUE INDEX ix_raid_incarnation_active_identity ON public.raid_boss_incarnations USING btree (boss_identity_id) WHERE ((state)::text = ANY (ARRAY[('SCHEDULED'::character varying)::text, ('ALIVE'::character varying)::text, ('CHALLENGED'::character varying)::text, ('RESPAWN_PENDING'::character varying)::text]));

CREATE INDEX ix_raid_lifecycle_lease_due ON public.raid_lifecycle_leases USING btree (status, lease_expires_at, next_retry_at);

CREATE INDEX ix_raid_lifecycle_transition_incarnation ON public.raid_lifecycle_transitions USING btree (incarnation_id, created_at);

CREATE INDEX ix_raid_lifecycle_transition_room ON public.raid_lifecycle_transitions USING btree (room_id, created_at);

CREATE INDEX ix_raid_outbox_delivery ON public.raid_outbox USING btree (state, next_retry_at, lease_expires_at);

CREATE INDEX ix_raid_registrations_boss_event_id ON public.raid_registrations USING btree (boss_event_id);

CREATE INDEX ix_raid_registrations_id ON public.raid_registrations USING btree (id);

CREATE INDEX ix_raid_room_lifecycle_expiry ON public.raid_canonical_rooms USING btree (state, preparing_last_activity_at, ready_deadline, countdown_deadline);

CREATE INDEX ix_raid_room_participant_room_state ON public.raid_room_participants USING btree (room_id, participant_state, is_ready);

CREATE INDEX ix_raid_room_participant_user ON public.raid_room_participants USING btree (user_id, participant_state);

CREATE INDEX ix_raid_room_reservation_state ON public.raid_hero_reservations USING btree (room_id, state);

CREATE INDEX ix_raid_ticket_reserved_user ON public.raid_ticket_reservations USING btree (user_id, state);

CREATE INDEX ix_raid_tickets_id ON public.raid_tickets USING btree (id);

CREATE INDEX ix_raid_tickets_owner_clan_id ON public.raid_tickets USING btree (owner_clan_id);

CREATE INDEX ix_raid_tickets_owner_user_id ON public.raid_tickets USING btree (owner_user_id);

CREATE INDEX ix_raid_tournament_matches_id ON public.raid_tournament_matches USING btree (id);

CREATE INDEX ix_raid_tournament_matches_tournament_id ON public.raid_tournament_matches USING btree (tournament_id);

CREATE INDEX ix_raid_tournaments_boss_event_id ON public.raid_tournaments USING btree (boss_event_id);

CREATE INDEX ix_raid_tournaments_id ON public.raid_tournaments USING btree (id);

CREATE UNIQUE INDEX ix_resources_code ON public.resources USING btree (code);

CREATE INDEX ix_resurrection_hero ON public.hero_resurrection_events USING btree (hero_id);

CREATE INDEX ix_room_participant_user_room ON public.battle_room_participants USING btree (user_id, room_id);

CREATE INDEX ix_skills_catalog_id ON public.skills_catalog USING btree (id);

CREATE UNIQUE INDEX ix_skills_catalog_skill_code ON public.skills_catalog USING btree (skill_code);

CREATE INDEX ix_stash_id ON public.stash USING btree (id);

CREATE INDEX ix_tactical_room_chat_messages_room_id ON public.tactical_room_chat_messages USING btree (room_id);

CREATE INDEX ix_tactical_room_chat_messages_sender_user_id ON public.tactical_room_chat_messages USING btree (sender_user_id);

CREATE INDEX ix_tactical_room_chat_room_created ON public.tactical_room_chat_messages USING btree (room_id, created_at, id);

CREATE INDEX ix_team_planning_chat_messages_room_id ON public.team_planning_chat_messages USING btree (room_id);

CREATE INDEX ix_team_planning_chat_room_team_created ON public.team_planning_chat_messages USING btree (room_id, team, created_at);

CREATE UNIQUE INDEX ix_users_email ON public.users USING btree (email);

CREATE INDEX ix_users_id ON public.users USING btree (id);

CREATE UNIQUE INDEX ix_users_nickname ON public.users USING btree (nickname);

CREATE UNIQUE INDEX ix_users_username ON public.users USING btree (username);

CREATE UNIQUE INDEX uq_auction_lots_one_active_hero ON public.auction_lots USING btree (hero_id) WHERE ((status)::text = 'active'::text);

CREATE UNIQUE INDEX uq_auctions_one_active_item_instance ON public.auctions USING btree (item_instance_id) WHERE (((status)::text = 'active'::text) AND (item_instance_id IS NOT NULL));

CREATE UNIQUE INDEX uq_craft_input_active_item ON public.craft_input_reservations USING btree (reserved_item_instance_id) WHERE ((state)::text = 'RESERVED'::text);

CREATE UNIQUE INDEX uq_crafted_items_output_instance ON public.crafted_items USING btree (output_item_instance_id) WHERE (output_item_instance_id IS NOT NULL);

CREATE UNIQUE INDEX uq_crafted_items_source_job ON public.crafted_items USING btree (source_craft_job_id) WHERE (source_craft_job_id IS NOT NULL);

CREATE UNIQUE INDEX uq_item_ownership_active_auction_id ON public.item_ownership USING btree (auction_id) WHERE (((location_type)::text = 'AUCTION_ESCROW'::text) AND (auction_id IS NOT NULL));

CREATE UNIQUE INDEX uq_item_ownership_active_auction_lot ON public.item_ownership USING btree (auction_lot_id) WHERE (((location_type)::text = 'AUCTION_ESCROW'::text) AND (auction_lot_id IS NOT NULL));

CREATE UNIQUE INDEX uq_item_ownership_equipment_slot ON public.item_ownership USING btree (hero_id, equipment_slot) WHERE ((location_type)::text = 'EQUIPPED'::text);

CREATE UNIQUE INDEX uq_item_ownership_warehouse_cell ON public.item_ownership USING btree (owner_user_id, warehouse_x, warehouse_y) WHERE (((location_type)::text = 'WAREHOUSE'::text) AND (warehouse_x IS NOT NULL) AND (warehouse_y IS NOT NULL));

CREATE UNIQUE INDEX uq_raid_incarnation_open_operation ON public.raid_boss_incarnations USING btree (open_operation_key);

CREATE UNIQUE INDEX uq_raid_room_challenge_operation ON public.raid_canonical_rooms USING btree (challenge_operation_key);

CREATE UNIQUE INDEX uq_raid_room_lock_operation ON public.raid_canonical_rooms USING btree (lock_operation_key);

CREATE UNIQUE INDEX uq_users_nickname_normalized ON public.users USING btree (lower(btrim((nickname)::text))) WHERE (nickname IS NOT NULL);

ALTER TABLE ONLY public.alliance_members
    ADD CONSTRAINT alliance_members_alliance_id_fkey FOREIGN KEY (alliance_id) REFERENCES public.alliances(id);

ALTER TABLE ONLY public.alliance_members
    ADD CONSTRAINT alliance_members_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.alliance_war_chests
    ADD CONSTRAINT alliance_war_chests_alliance_id_fkey FOREIGN KEY (alliance_id) REFERENCES public.alliances(id);

ALTER TABLE ONLY public.alliances
    ADD CONSTRAINT alliances_founder_clan_id_fkey FOREIGN KEY (founder_clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.alliances
    ADD CONSTRAINT alliances_leader_clan_id_fkey FOREIGN KEY (leader_clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.announcements
    ADD CONSTRAINT announcements_author_id_fkey FOREIGN KEY (author_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.armor_items
    ADD CONSTRAINT armor_items_recipe_id_fkey FOREIGN KEY (recipe_id) REFERENCES public.craft_recipes(id);

ALTER TABLE ONLY public.auction_lots
    ADD CONSTRAINT auction_lots_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id);

ALTER TABLE ONLY public.auction_lots
    ADD CONSTRAINT auction_lots_seller_id_fkey FOREIGN KEY (seller_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.auction_lots
    ADD CONSTRAINT auction_lots_winner_id_fkey FOREIGN KEY (winner_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.auctions
    ADD CONSTRAINT auctions_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id);

ALTER TABLE ONLY public.auctions
    ADD CONSTRAINT auctions_item_instance_id_fkey FOREIGN KEY (item_instance_id) REFERENCES public.item_instances(id);

ALTER TABLE ONLY public.auctions
    ADD CONSTRAINT auctions_seller_id_fkey FOREIGN KEY (seller_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.auctions
    ADD CONSTRAINT auctions_winner_id_fkey FOREIGN KEY (winner_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.auto_bids
    ADD CONSTRAINT auto_bids_auction_id_fkey FOREIGN KEY (auction_id) REFERENCES public.auctions(id);

ALTER TABLE ONLY public.auto_bids
    ADD CONSTRAINT auto_bids_lot_id_fkey FOREIGN KEY (lot_id) REFERENCES public.auction_lots(id);

ALTER TABLE ONLY public.auto_bids
    ADD CONSTRAINT auto_bids_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.battle_bets
    ADD CONSTRAINT battle_bets_bettor_id_fkey FOREIGN KEY (bettor_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.battle_bets
    ADD CONSTRAINT battle_bets_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.battle_queue
    ADD CONSTRAINT battle_queue_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.battle_queue
    ADD CONSTRAINT battle_queue_player_id_fkey FOREIGN KEY (player_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.battle_results
    ADD CONSTRAINT battle_results_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.battle_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.battle_room_chat_messages
    ADD CONSTRAINT battle_room_chat_messages_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.battle_rooms_lobby(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.battle_room_chat_messages
    ADD CONSTRAINT battle_room_chat_messages_sender_id_fkey FOREIGN KEY (sender_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.battle_room_participants
    ADD CONSTRAINT battle_room_participants_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.battle_room_participants
    ADD CONSTRAINT battle_room_participants_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.battle_rooms_lobby(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.battle_room_participants
    ADD CONSTRAINT battle_room_participants_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.battle_rooms
    ADD CONSTRAINT battle_rooms_creator_id_fkey FOREIGN KEY (creator_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.battle_rooms_lobby
    ADD CONSTRAINT battle_rooms_lobby_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.bids
    ADD CONSTRAINT bids_auction_id_fkey FOREIGN KEY (auction_id) REFERENCES public.auctions(id);

ALTER TABLE ONLY public.bids
    ADD CONSTRAINT bids_bidder_id_fkey FOREIGN KEY (bidder_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.bids
    ADD CONSTRAINT bids_lot_id_fkey FOREIGN KEY (lot_id) REFERENCES public.auction_lots(id);

ALTER TABLE ONLY public.chat_messages
    ADD CONSTRAINT chat_messages_recipient_id_fkey FOREIGN KEY (recipient_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.chat_messages
    ADD CONSTRAINT chat_messages_sender_id_fkey FOREIGN KEY (sender_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.clan_activity_log
    ADD CONSTRAINT clan_activity_log_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.clan_activity_log
    ADD CONSTRAINT clan_activity_log_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.clan_applications
    ADD CONSTRAINT clan_applications_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.clan_applications
    ADD CONSTRAINT clan_applications_reviewed_by_fkey FOREIGN KEY (reviewed_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.clan_applications
    ADD CONSTRAINT clan_applications_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.clan_chat_messages
    ADD CONSTRAINT clan_chat_messages_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.clan_chat_messages
    ADD CONSTRAINT clan_chat_messages_sender_user_id_fkey FOREIGN KEY (sender_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.clan_meetup_participants
    ADD CONSTRAINT clan_meetup_participants_meetup_id_fkey FOREIGN KEY (meetup_id) REFERENCES public.clan_meetups(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.clan_meetup_participants
    ADD CONSTRAINT clan_meetup_participants_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.clan_meetups
    ADD CONSTRAINT clan_meetups_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.clan_meetups
    ADD CONSTRAINT clan_meetups_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.clan_members
    ADD CONSTRAINT clan_members_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.clan_members
    ADD CONSTRAINT clan_members_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.clan_storage_items
    ADD CONSTRAINT clan_storage_items_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.clan_storage_transactions
    ADD CONSTRAINT clan_storage_transactions_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.clan_storage_transactions
    ADD CONSTRAINT clan_storage_transactions_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.clans
    ADD CONSTRAINT clans_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.combat_v2_battle_checkpoints
    ADD CONSTRAINT combat_v2_battle_checkpoints_battle_id_fkey FOREIGN KEY (battle_id) REFERENCES public.combat_v2_battles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.combat_v2_battle_events
    ADD CONSTRAINT combat_v2_battle_events_battle_id_fkey FOREIGN KEY (battle_id) REFERENCES public.combat_v2_battles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.combat_v2_battle_participants
    ADD CONSTRAINT combat_v2_battle_participants_battle_id_fkey FOREIGN KEY (battle_id) REFERENCES public.combat_v2_battles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.combat_v2_replay_manifests
    ADD CONSTRAINT combat_v2_replay_manifests_battle_id_fkey FOREIGN KEY (battle_id) REFERENCES public.combat_v2_battles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.craft_admin_actions
    ADD CONSTRAINT craft_admin_actions_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_completion_journal
    ADD CONSTRAINT craft_completion_journal_craft_job_id_fkey FOREIGN KEY (craft_job_id) REFERENCES public.craft_queue(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_disenchant_journal
    ADD CONSTRAINT craft_disenchant_journal_source_item_instance_id_fkey FOREIGN KEY (source_item_instance_id) REFERENCES public.item_instances(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_disenchant_journal
    ADD CONSTRAINT craft_disenchant_journal_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_input_reservations
    ADD CONSTRAINT craft_input_reservations_craft_job_id_fkey FOREIGN KEY (craft_job_id) REFERENCES public.craft_queue(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_input_reservations
    ADD CONSTRAINT craft_input_reservations_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_input_reservations
    ADD CONSTRAINT craft_input_reservations_requested_item_instance_id_fkey FOREIGN KEY (requested_item_instance_id) REFERENCES public.item_instances(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_input_reservations
    ADD CONSTRAINT craft_input_reservations_reserved_item_instance_id_fkey FOREIGN KEY (reserved_item_instance_id) REFERENCES public.item_instances(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_outbox
    ADD CONSTRAINT craft_outbox_craft_job_id_fkey FOREIGN KEY (craft_job_id) REFERENCES public.craft_queue(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_outbox
    ADD CONSTRAINT craft_outbox_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_outputs
    ADD CONSTRAINT craft_outputs_craft_job_id_fkey FOREIGN KEY (craft_job_id) REFERENCES public.craft_queue(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_outputs
    ADD CONSTRAINT craft_outputs_item_instance_id_fkey FOREIGN KEY (item_instance_id) REFERENCES public.item_instances(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_outputs
    ADD CONSTRAINT craft_outputs_template_item_id_fkey FOREIGN KEY (template_item_id) REFERENCES public.items(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_recipe_resources
    ADD CONSTRAINT craft_recipe_resources_item_template_id_fkey FOREIGN KEY (item_template_id) REFERENCES public.items(id);

ALTER TABLE ONLY public.craft_recipe_resources
    ADD CONSTRAINT craft_recipe_resources_recipe_id_fkey FOREIGN KEY (recipe_id) REFERENCES public.craft_recipes(id);

ALTER TABLE ONLY public.craft_recipe_resources
    ADD CONSTRAINT craft_recipe_resources_resource_id_fkey FOREIGN KEY (resource_id) REFERENCES public.resources(id);

ALTER TABLE ONLY public.craft_recipes
    ADD CONSTRAINT craft_recipes_boss_id_fkey FOREIGN KEY (boss_id) REFERENCES public.raid_bosses(id);

ALTER TABLE ONLY public.craft_recipes
    ADD CONSTRAINT craft_recipes_result_item_id_fkey FOREIGN KEY (result_item_id) REFERENCES public.items(id);

ALTER TABLE ONLY public.craft_resource_effects
    ADD CONSTRAINT craft_resource_effects_craft_job_id_fkey FOREIGN KEY (craft_job_id) REFERENCES public.craft_queue(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_resource_effects
    ADD CONSTRAINT craft_resource_effects_resource_id_fkey FOREIGN KEY (resource_id) REFERENCES public.resources(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.craft_resource_effects
    ADD CONSTRAINT craft_resource_effects_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.crafted_items
    ADD CONSTRAINT crafted_items_recipe_id_fkey FOREIGN KEY (recipe_id) REFERENCES public.craft_recipes(id);

ALTER TABLE ONLY public.crafted_items
    ADD CONSTRAINT crafted_items_result_item_id_fkey FOREIGN KEY (result_item_id) REFERENCES public.items(id);

ALTER TABLE ONLY public.crafted_items
    ADD CONSTRAINT crafted_items_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.currency_purchases
    ADD CONSTRAINT currency_purchases_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.currency_transactions
    ADD CONSTRAINT currency_transactions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.equipment
    ADD CONSTRAINT equipment_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id);

ALTER TABLE ONLY public.equipment
    ADD CONSTRAINT equipment_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id);

ALTER TABLE ONLY public.equipment
    ADD CONSTRAINT equipment_item_instance_id_fkey FOREIGN KEY (item_instance_id) REFERENCES public.item_instances(id);

ALTER TABLE ONLY public.event_instances
    ADD CONSTRAINT event_instances_definition_id_fkey FOREIGN KEY (definition_id) REFERENCES public.event_definitions(id);

ALTER TABLE ONLY public.craft_recipe_resources
    ADD CONSTRAINT fk_craft_recipe_resources_item_template_id_items FOREIGN KEY (item_template_id) REFERENCES public.items(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.raid_boss_spawns
    ADD CONSTRAINT fk_raid_boss_spawns_defeated_by_room FOREIGN KEY (defeated_by_room_id) REFERENCES public.raid_rooms(id);

ALTER TABLE ONLY public.raid_boss_incarnations
    ADD CONSTRAINT fk_raid_incarnation_challenge_room FOREIGN KEY (current_challenge_room_id) REFERENCES public.raid_canonical_rooms(id);

ALTER TABLE ONLY public.hero_body_parts
    ADD CONSTRAINT hero_body_parts_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_combat_stats
    ADD CONSTRAINT hero_combat_stats_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_generation_layers
    ADD CONSTRAINT hero_generation_layers_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_heal_orders
    ADD CONSTRAINT hero_heal_orders_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id);

ALTER TABLE ONLY public.hero_heal_orders
    ADD CONSTRAINT hero_heal_orders_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.hero_hidden_traits
    ADD CONSTRAINT hero_hidden_traits_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_history
    ADD CONSTRAINT hero_history_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_orders
    ADD CONSTRAINT hero_orders_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_orders
    ADD CONSTRAINT hero_orders_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.battle_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_orders
    ADD CONSTRAINT hero_orders_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_pair_trust
    ADD CONSTRAINT hero_pair_trust_hero_a_id_fkey FOREIGN KEY (hero_a_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_pair_trust
    ADD CONSTRAINT hero_pair_trust_hero_b_id_fkey FOREIGN KEY (hero_b_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_perks
    ADD CONSTRAINT hero_perks_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_perks
    ADD CONSTRAINT hero_perks_perk_id_fkey FOREIGN KEY (perk_id) REFERENCES public.perks(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_resurrection_events
    ADD CONSTRAINT hero_resurrection_events_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_skill_effects
    ADD CONSTRAINT hero_skill_effects_hero_skill_id_fkey FOREIGN KEY (hero_skill_id) REFERENCES public.hero_skills(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_skills
    ADD CONSTRAINT hero_skills_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_skills
    ADD CONSTRAINT hero_skills_skill_code_fkey FOREIGN KEY (skill_code) REFERENCES public.skills_catalog(skill_code) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_stats
    ADD CONSTRAINT hero_stats_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_tags
    ADD CONSTRAINT hero_tags_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.hero_titles
    ADD CONSTRAINT hero_titles_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.heroes
    ADD CONSTRAINT heroes_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.inventory_slots
    ADD CONSTRAINT inventory_slots_item_instance_id_fkey FOREIGN KEY (item_instance_id) REFERENCES public.item_instances(id);

ALTER TABLE ONLY public.inventory_slots
    ADD CONSTRAINT inventory_slots_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.item_instances
    ADD CONSTRAINT item_instances_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.item_instances
    ADD CONSTRAINT item_instances_template_item_id_fkey FOREIGN KEY (template_item_id) REFERENCES public.items(id);

ALTER TABLE ONLY public.item_ownership
    ADD CONSTRAINT item_ownership_auction_id_fkey FOREIGN KEY (auction_id) REFERENCES public.auctions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.item_ownership
    ADD CONSTRAINT item_ownership_auction_lot_id_fkey FOREIGN KEY (auction_lot_id) REFERENCES public.auction_lots(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.item_ownership
    ADD CONSTRAINT item_ownership_craft_job_id_fkey FOREIGN KEY (craft_job_id) REFERENCES public.craft_queue(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.item_ownership
    ADD CONSTRAINT item_ownership_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.item_ownership
    ADD CONSTRAINT item_ownership_item_instance_id_fkey FOREIGN KEY (item_instance_id) REFERENCES public.item_instances(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.item_ownership
    ADD CONSTRAINT item_ownership_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.leaderboard
    ADD CONSTRAINT leaderboard_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.live_battle_event_logs
    ADD CONSTRAINT live_battle_event_logs_session_id_fkey FOREIGN KEY (session_id) REFERENCES public.live_battle_sessions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.live_battle_hero_results
    ADD CONSTRAINT live_battle_hero_results_session_id_fkey FOREIGN KEY (session_id) REFERENCES public.live_battle_sessions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.match_bets
    ADD CONSTRAINT match_bets_bettor_id_fkey FOREIGN KEY (bettor_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.match_bets
    ADD CONSTRAINT match_bets_market_id_fkey FOREIGN KEY (market_id) REFERENCES public.betting_markets(id);

ALTER TABLE ONLY public.offline_messages
    ADD CONSTRAINT offline_messages_recipient_id_fkey FOREIGN KEY (recipient_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.offline_messages
    ADD CONSTRAINT offline_messages_sender_id_fkey FOREIGN KEY (sender_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.player_armor_inventory
    ADD CONSTRAINT player_armor_inventory_armor_item_id_fkey FOREIGN KEY (armor_item_id) REFERENCES public.armor_items(id);

ALTER TABLE ONLY public.player_armor_inventory
    ADD CONSTRAINT player_armor_inventory_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.player_armor_inventory
    ADD CONSTRAINT player_armor_inventory_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.player_daily_quests
    ADD CONSTRAINT player_daily_quests_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.daily_quest_templates(id);

ALTER TABLE ONLY public.player_daily_quests
    ADD CONSTRAINT player_daily_quests_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.player_resource_inventory
    ADD CONSTRAINT player_resource_inventory_resource_id_fkey FOREIGN KEY (resource_id) REFERENCES public.resources(id);

ALTER TABLE ONLY public.player_resource_inventory
    ADD CONSTRAINT player_resource_inventory_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.player_streaks
    ADD CONSTRAINT player_streaks_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.pve_battle_logs
    ADD CONSTRAINT pve_battle_logs_instance_id_fkey FOREIGN KEY (instance_id) REFERENCES public.raid_arena_instances(id);

ALTER TABLE ONLY public.pvp_battle_logs
    ADD CONSTRAINT pvp_battle_logs_match_id_fkey FOREIGN KEY (match_id) REFERENCES public.pvp_matches(id);

ALTER TABLE ONLY public.pvp_matches
    ADD CONSTRAINT pvp_matches_player1_id_fkey FOREIGN KEY (player1_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.pvp_matches
    ADD CONSTRAINT pvp_matches_player2_id_fkey FOREIGN KEY (player2_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.pvp_matches
    ADD CONSTRAINT pvp_matches_winner_id_fkey FOREIGN KEY (winner_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.quantum_crafted_items
    ADD CONSTRAINT quantum_crafted_items_equipment_id_fkey FOREIGN KEY (equipment_id) REFERENCES public.quantum_equipment(id);

ALTER TABLE ONLY public.quantum_crafted_items
    ADD CONSTRAINT quantum_crafted_items_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.quantum_heroes(id);

ALTER TABLE ONLY public.quantum_equipment
    ADD CONSTRAINT quantum_equipment_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.quantum_heroes(id);

ALTER TABLE ONLY public.raid_access_scores
    ADD CONSTRAINT raid_access_scores_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.raid_arena_instances
    ADD CONSTRAINT raid_arena_instances_boss_id_fkey FOREIGN KEY (boss_id) REFERENCES public.raid_bosses(id);

ALTER TABLE ONLY public.raid_arena_instances
    ADD CONSTRAINT raid_arena_instances_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_battle_logs
    ADD CONSTRAINT raid_battle_logs_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_rooms(id);

ALTER TABLE ONLY public.raid_battle_logs
    ADD CONSTRAINT raid_battle_logs_spawn_id_fkey FOREIGN KEY (spawn_id) REFERENCES public.raid_boss_spawns(id);

ALTER TABLE ONLY public.raid_boss_history
    ADD CONSTRAINT raid_boss_history_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_rooms(id);

ALTER TABLE ONLY public.raid_boss_history
    ADD CONSTRAINT raid_boss_history_spawn_id_fkey FOREIGN KEY (spawn_id) REFERENCES public.raid_boss_spawns(id);

ALTER TABLE ONLY public.raid_boss_history
    ADD CONSTRAINT raid_boss_history_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.raid_boss_templates(id);

ALTER TABLE ONLY public.raid_boss_identities
    ADD CONSTRAINT raid_boss_identities_catalog_version_id_fkey FOREIGN KEY (catalog_version_id) REFERENCES public.raid_catalog_versions(id);

ALTER TABLE ONLY public.raid_boss_incarnations
    ADD CONSTRAINT raid_boss_incarnations_boss_identity_id_fkey FOREIGN KEY (boss_identity_id) REFERENCES public.raid_boss_identities(id);

ALTER TABLE ONLY public.raid_boss_mutations
    ADD CONSTRAINT raid_boss_mutations_progress_id_fkey FOREIGN KEY (progress_id) REFERENCES public.raid_boss_progress(id);

ALTER TABLE ONLY public.raid_boss_phases
    ADD CONSTRAINT raid_boss_phases_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.raid_boss_templates(id);

ALTER TABLE ONLY public.raid_boss_progress
    ADD CONSTRAINT raid_boss_progress_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.raid_boss_templates(id);

ALTER TABLE ONLY public.raid_boss_spawns
    ADD CONSTRAINT raid_boss_spawns_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.raid_boss_templates(id);

ALTER TABLE ONLY public.raid_canonical_rooms
    ADD CONSTRAINT raid_canonical_rooms_creator_user_id_fkey FOREIGN KEY (creator_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_canonical_rooms
    ADD CONSTRAINT raid_canonical_rooms_incarnation_id_fkey FOREIGN KEY (incarnation_id) REFERENCES public.raid_boss_incarnations(id);

ALTER TABLE ONLY public.raid_canonical_rooms
    ADD CONSTRAINT raid_canonical_rooms_legacy_room_id_fkey FOREIGN KEY (legacy_room_id) REFERENCES public.raid_rooms(id);

ALTER TABLE ONLY public.raid_canonical_rooms
    ADD CONSTRAINT raid_canonical_rooms_raid_leader_user_id_fkey FOREIGN KEY (raid_leader_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_catalog_publications
    ADD CONSTRAINT raid_catalog_publications_catalog_version_id_fkey FOREIGN KEY (catalog_version_id) REFERENCES public.raid_catalog_versions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.raid_coalition_clans
    ADD CONSTRAINT raid_coalition_clans_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.raid_coalition_clans
    ADD CONSTRAINT raid_coalition_clans_coalition_id_fkey FOREIGN KEY (coalition_id) REFERENCES public.raid_coalitions(id);

ALTER TABLE ONLY public.raid_coalitions
    ADD CONSTRAINT raid_coalitions_leader_clan_id_fkey FOREIGN KEY (leader_clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.raid_coalitions
    ADD CONSTRAINT raid_coalitions_spawn_id_fkey FOREIGN KEY (spawn_id) REFERENCES public.raid_boss_spawns(id);

ALTER TABLE ONLY public.raid_combat_linkages
    ADD CONSTRAINT raid_combat_linkages_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_canonical_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_contribution_snapshots
    ADD CONSTRAINT raid_contribution_snapshots_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.raid_contribution_snapshots
    ADD CONSTRAINT raid_contribution_snapshots_combat_linkage_id_fkey FOREIGN KEY (combat_linkage_id) REFERENCES public.raid_combat_linkages(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_contribution_snapshots
    ADD CONSTRAINT raid_contribution_snapshots_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id);

ALTER TABLE ONLY public.raid_contribution_snapshots
    ADD CONSTRAINT raid_contribution_snapshots_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_canonical_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_contribution_snapshots
    ADD CONSTRAINT raid_contribution_snapshots_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_contributions
    ADD CONSTRAINT raid_contributions_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id);

ALTER TABLE ONLY public.raid_contributions
    ADD CONSTRAINT raid_contributions_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_rooms(id);

ALTER TABLE ONLY public.raid_contributions
    ADD CONSTRAINT raid_contributions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_drop_entries
    ADD CONSTRAINT raid_drop_entries_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.raid_boss_templates(id);

ALTER TABLE ONLY public.raid_drops
    ADD CONSTRAINT raid_drops_boss_id_fkey FOREIGN KEY (boss_id) REFERENCES public.raid_bosses(id);

ALTER TABLE ONLY public.raid_drops
    ADD CONSTRAINT raid_drops_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id);

ALTER TABLE ONLY public.raid_hero_reservations
    ADD CONSTRAINT raid_hero_reservations_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.raid_hero_reservations
    ADD CONSTRAINT raid_hero_reservations_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id);

ALTER TABLE ONLY public.raid_hero_reservations
    ADD CONSTRAINT raid_hero_reservations_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_canonical_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_hero_reservations
    ADD CONSTRAINT raid_hero_reservations_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_lifecycle_transitions
    ADD CONSTRAINT raid_lifecycle_transitions_incarnation_id_fkey FOREIGN KEY (incarnation_id) REFERENCES public.raid_boss_incarnations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_lifecycle_transitions
    ADD CONSTRAINT raid_lifecycle_transitions_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_canonical_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_participants
    ADD CONSTRAINT raid_participants_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.raid_participants
    ADD CONSTRAINT raid_participants_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id);

ALTER TABLE ONLY public.raid_participants
    ADD CONSTRAINT raid_participants_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_rooms(id);

ALTER TABLE ONLY public.raid_participants
    ADD CONSTRAINT raid_participants_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_registrations
    ADD CONSTRAINT raid_registrations_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.raid_registrations
    ADD CONSTRAINT raid_registrations_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_registrations
    ADD CONSTRAINT raid_registrations_party_leader_id_fkey FOREIGN KEY (party_leader_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_reward_rolls
    ADD CONSTRAINT raid_reward_rolls_battle_log_id_fkey FOREIGN KEY (battle_log_id) REFERENCES public.raid_battle_logs(id);

ALTER TABLE ONLY public.raid_reward_rolls
    ADD CONSTRAINT raid_reward_rolls_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.raid_reward_rolls
    ADD CONSTRAINT raid_reward_rolls_drop_entry_id_fkey FOREIGN KEY (drop_entry_id) REFERENCES public.raid_drop_entries(id);

ALTER TABLE ONLY public.raid_reward_rolls
    ADD CONSTRAINT raid_reward_rolls_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_reward_settlements
    ADD CONSTRAINT raid_reward_settlements_combat_linkage_id_fkey FOREIGN KEY (combat_linkage_id) REFERENCES public.raid_combat_linkages(id);

ALTER TABLE ONLY public.raid_reward_settlements
    ADD CONSTRAINT raid_reward_settlements_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_canonical_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_room_cancellation_votes
    ADD CONSTRAINT raid_room_cancellation_votes_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_canonical_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_room_cancellation_votes
    ADD CONSTRAINT raid_room_cancellation_votes_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.raid_room_clans
    ADD CONSTRAINT raid_room_clans_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.raid_room_clans
    ADD CONSTRAINT raid_room_clans_officer_user_id_fkey FOREIGN KEY (officer_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_room_clans
    ADD CONSTRAINT raid_room_clans_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_canonical_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_room_lock_snapshots
    ADD CONSTRAINT raid_room_lock_snapshots_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_canonical_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_room_participants
    ADD CONSTRAINT raid_room_participants_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.raid_room_participants
    ADD CONSTRAINT raid_room_participants_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.raid_room_participants
    ADD CONSTRAINT raid_room_participants_reservation_id_fkey FOREIGN KEY (reservation_id) REFERENCES public.raid_hero_reservations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.raid_room_participants
    ADD CONSTRAINT raid_room_participants_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_canonical_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_room_participants
    ADD CONSTRAINT raid_room_participants_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.raid_rooms
    ADD CONSTRAINT raid_rooms_coalition_id_fkey FOREIGN KEY (coalition_id) REFERENCES public.raid_coalitions(id);

ALTER TABLE ONLY public.raid_rooms
    ADD CONSTRAINT raid_rooms_creator_clan_id_fkey FOREIGN KEY (creator_clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.raid_rooms
    ADD CONSTRAINT raid_rooms_creator_user_id_fkey FOREIGN KEY (creator_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_rooms
    ADD CONSTRAINT raid_rooms_spawn_id_fkey FOREIGN KEY (spawn_id) REFERENCES public.raid_boss_spawns(id);

ALTER TABLE ONLY public.raid_settlement_effects
    ADD CONSTRAINT raid_settlement_effects_clan_id_fkey FOREIGN KEY (clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.raid_settlement_effects
    ADD CONSTRAINT raid_settlement_effects_physical_item_ownership_id_fkey FOREIGN KEY (physical_item_ownership_id) REFERENCES public.item_ownership(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.raid_settlement_effects
    ADD CONSTRAINT raid_settlement_effects_settlement_id_fkey FOREIGN KEY (settlement_id) REFERENCES public.raid_reward_settlements(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_settlement_effects
    ADD CONSTRAINT raid_settlement_effects_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_ticket_reservations
    ADD CONSTRAINT raid_ticket_reservations_reservation_id_fkey FOREIGN KEY (reservation_id) REFERENCES public.raid_hero_reservations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_ticket_reservations
    ADD CONSTRAINT raid_ticket_reservations_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.raid_canonical_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_ticket_reservations
    ADD CONSTRAINT raid_ticket_reservations_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.raid_tickets
    ADD CONSTRAINT raid_tickets_owner_clan_id_fkey FOREIGN KEY (owner_clan_id) REFERENCES public.clans(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_tickets
    ADD CONSTRAINT raid_tickets_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_tournament_matches
    ADD CONSTRAINT raid_tournament_matches_tournament_id_fkey FOREIGN KEY (tournament_id) REFERENCES public.raid_tournaments(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.raid_tournaments
    ADD CONSTRAINT raid_tournaments_winner_clan_id_fkey FOREIGN KEY (winner_clan_id) REFERENCES public.clans(id);

ALTER TABLE ONLY public.recipe_drops
    ADD CONSTRAINT recipe_drops_boss_id_fkey FOREIGN KEY (boss_id) REFERENCES public.raid_bosses(id);

ALTER TABLE ONLY public.recipe_drops
    ADD CONSTRAINT recipe_drops_recipe_id_fkey FOREIGN KEY (recipe_id) REFERENCES public.craft_recipes(id);

ALTER TABLE ONLY public.resurrection_attempts
    ADD CONSTRAINT resurrection_attempts_hero_id_fkey FOREIGN KEY (hero_id) REFERENCES public.heroes(id);

ALTER TABLE ONLY public.resurrection_attempts
    ADD CONSTRAINT resurrection_attempts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.stash
    ADD CONSTRAINT stash_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id);

ALTER TABLE ONLY public.stash
    ADD CONSTRAINT stash_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.tactical_room_chat_messages
    ADD CONSTRAINT tactical_room_chat_messages_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.battle_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tactical_room_chat_messages
    ADD CONSTRAINT tactical_room_chat_messages_sender_user_id_fkey FOREIGN KEY (sender_user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.team_planning_chat_messages
    ADD CONSTRAINT team_planning_chat_messages_room_id_fkey FOREIGN KEY (room_id) REFERENCES public.battle_rooms(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.team_planning_chat_messages
    ADD CONSTRAINT team_planning_chat_messages_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tournament_instances
    ADD CONSTRAINT tournament_instances_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.tournament_templates(id);
