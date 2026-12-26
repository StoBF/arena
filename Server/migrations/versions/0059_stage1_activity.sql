-- Older 0001 bootstraps registered only the models imported at install time.
-- No intervening revision created this lobby family. Restore the frozen
-- PostgreSQL floor before the activity projection first consumes it. These
-- are not tactical battle_rooms or combat_v2_battle_participants.
DO $$
DECLARE
    object_name text;
    expected_labels text[];
    actual_labels text[];
    relation_oid oid;
BEGIN
    IF current_schema() IS DISTINCT FROM 'public' THEN
        RAISE EXCEPTION 'LOBBY_SCHEMA_MISMATCH: expected public, check search_path';
    END IF;
    FOREACH object_name IN ARRAY ARRAY['battle_rooms_lobby','battle_room_participants','battle_room_chat_messages'] LOOP
        relation_oid := to_regclass('public.' || object_name);
        IF relation_oid IS NULL THEN
            -- Never shadow or abandon an existing roster in another schema.
            IF EXISTS (SELECT FROM pg_class WHERE relname=object_name) THEN
                RAISE EXCEPTION 'LOBBY_SCHEMA_MISMATCH: % exists outside public; check schema and search_path', object_name;
            END IF;
        ELSIF NOT pg_table_is_visible(relation_oid)
           OR (SELECT relkind FROM pg_class WHERE oid=relation_oid) <> 'r' THEN
            RAISE EXCEPTION 'LOBBY_SCHEMA_MISMATCH: public.% is shadowed or not a table', object_name;
        END IF;
    END LOOP;

    -- Names, labels and ordering are part of the stored protocol. In
    -- particular the stored modes are one_v_one / five_v_five, not 1v1 / 5v5.
    FOR object_name, expected_labels IN VALUES
        ('battle_room_mode', ARRAY['one_v_one','five_v_five','raid']),
        ('battle_room_lifecycle', ARRAY['waiting','ready','in_progress','finished']),
        ('battle_team', ARRAY['A','B'])
    LOOP
        IF to_regtype('public.' || object_name) IS NULL THEN
            EXECUTE format('CREATE TYPE public.%I AS ENUM (%s)', object_name,
                (SELECT string_agg(quote_literal(label), ',' ORDER BY position)
                 FROM unnest(expected_labels) WITH ORDINALITY AS labels(label,position)));
        ELSE
            SELECT array_agg(enumlabel::text ORDER BY enumsortorder) INTO actual_labels
            FROM pg_enum WHERE enumtypid=to_regtype('public.' || object_name);
            IF actual_labels IS DISTINCT FROM expected_labels THEN
                RAISE EXCEPTION 'LOBBY_ENUM_MISMATCH: incompatible public.%', object_name;
            END IF;
        END IF;
    END LOOP;

    IF to_regclass('public.battle_rooms_lobby') IS NULL THEN
        CREATE TABLE public.battle_rooms_lobby (
            id serial PRIMARY KEY,
            mode public.battle_room_mode NOT NULL,
            status public.battle_room_lifecycle NOT NULL,
            owner_user_id integer NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            created_at timestamp without time zone NOT NULL
        );
        CREATE INDEX ix_battle_rooms_lobby_id ON public.battle_rooms_lobby(id);
        CREATE INDEX ix_battle_rooms_lobby_mode ON public.battle_rooms_lobby(mode);
        CREATE INDEX ix_battle_rooms_lobby_status ON public.battle_rooms_lobby(status);
        CREATE INDEX ix_battle_rooms_lobby_owner_user_id ON public.battle_rooms_lobby(owner_user_id);
        CREATE INDEX ix_battle_rooms_lobby_created_at ON public.battle_rooms_lobby(created_at);
    END IF;
    IF to_regclass('public.battle_room_participants') IS NULL THEN
        CREATE TABLE public.battle_room_participants (
            id serial PRIMARY KEY,
            room_id integer NOT NULL REFERENCES public.battle_rooms_lobby(id) ON DELETE CASCADE,
            user_id integer NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            hero_id integer NOT NULL REFERENCES public.heroes(id) ON DELETE CASCADE,
            team public.battle_team NOT NULL,
            slot_index integer NOT NULL,
            ready_status integer NOT NULL,
            created_at timestamp without time zone NOT NULL,
            CONSTRAINT uq_room_participant_hero UNIQUE (room_id,hero_id),
            CONSTRAINT uq_room_team_slot UNIQUE (room_id,team,slot_index)
        );
        CREATE INDEX ix_battle_room_participants_id ON public.battle_room_participants(id);
        CREATE INDEX ix_battle_room_participants_room_id ON public.battle_room_participants(room_id);
        CREATE INDEX ix_battle_room_participants_user_id ON public.battle_room_participants(user_id);
        CREATE INDEX ix_battle_room_participants_hero_id ON public.battle_room_participants(hero_id);
        CREATE INDEX ix_room_participant_user_room ON public.battle_room_participants(user_id,room_id);
    END IF;
    IF to_regclass('public.battle_room_chat_messages') IS NULL THEN
        CREATE TABLE public.battle_room_chat_messages (
            id serial PRIMARY KEY,
            room_id integer NOT NULL REFERENCES public.battle_rooms_lobby(id) ON DELETE CASCADE,
            sender_id integer NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            text varchar(500) NOT NULL,
            created_at timestamp without time zone NOT NULL
        );
        CREATE INDEX ix_battle_room_chat_messages_id ON public.battle_room_chat_messages(id);
        CREATE INDEX ix_battle_room_chat_messages_room_id ON public.battle_room_chat_messages(room_id);
        CREATE INDEX ix_battle_room_chat_messages_sender_id ON public.battle_room_chat_messages(sender_id);
        CREATE INDEX ix_battle_room_chat_messages_created_at ON public.battle_room_chat_messages(created_at);
    END IF;
END $$;
-- statement
-- The migration checkpoint observes today's owner; it never invents historical consent.
ALTER TABLE heroes ADD COLUMN owner_epoch bigint NOT NULL DEFAULT 1 CHECK (owner_epoch > 0),
                   ADD COLUMN life_version bigint NOT NULL DEFAULT 1 CHECK (life_version > 0),
                   ADD COLUMN state_version bigint NOT NULL DEFAULT 1 CHECK (state_version > 0);
-- statement
CREATE TABLE hero_owner_history (
    hero_id integer NOT NULL,
    owner_epoch bigint NOT NULL CHECK (owner_epoch > 0),
    owner_id integer NOT NULL,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    ended_at timestamptz,
    source varchar(20) NOT NULL CHECK (source IN ('migration','creation','transfer')),
    PRIMARY KEY (hero_id, owner_epoch)
);
-- statement
CREATE UNIQUE INDEX uq_hero_current_owner ON hero_owner_history(hero_id) WHERE ended_at IS NULL;
-- statement
INSERT INTO hero_owner_history(hero_id, owner_epoch, owner_id, source)
SELECT id, owner_epoch, owner_id, 'migration' FROM heroes;
-- statement
CREATE TABLE hero_activity_claims (
    hero_id integer PRIMARY KEY REFERENCES heroes(id) ON DELETE RESTRICT,
    owner_id integer NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    owner_epoch bigint NOT NULL CHECK (owner_epoch > 0),
    kind varchar(32) NOT NULL CHECK (kind IN
        ('queue','room','lobby','raid','listing','healing','practice','lethal_raid_test')),
    operation_id varchar(160) NOT NULL CHECK (length(btrim(operation_id)) > 0),
    attempt bigint NOT NULL DEFAULT 1 CHECK (attempt > 0),
    acquired_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(hero_id, owner_epoch) REFERENCES hero_owner_history(hero_id, owner_epoch)
);
-- statement
CREATE INDEX ix_hero_activity_source ON hero_activity_claims(kind, operation_id);
-- statement
CREATE FUNCTION arena_hero_revisions() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    active_kind text;
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.owner_epoch <> 1 OR NEW.life_version <> 1 OR NEW.state_version <> 1 THEN
            RAISE EXCEPTION 'HERO_REVISION_INVALID' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.owner_epoch IS DISTINCT FROM OLD.owner_epoch
       OR NEW.life_version IS DISTINCT FROM OLD.life_version
       OR NEW.state_version IS DISTINCT FROM OLD.state_version THEN
        RAISE EXCEPTION 'HERO_REVISION_IMMUTABLE' USING ERRCODE='23514';
    END IF;
    SELECT kind INTO active_kind FROM hero_activity_claims WHERE hero_id=OLD.id;
    IF active_kind IS NOT NULL AND (
          NEW.owner_id IS DISTINCT FROM OLD.owner_id
          OR (NEW.is_dead,NEW.is_permadead,NEW.dead_at,NEW.is_deleted,NEW.deleted_at)
             IS DISTINCT FROM (OLD.is_dead,OLD.is_permadead,OLD.dead_at,OLD.is_deleted,OLD.deleted_at)
          OR (NEW.current_hp IS DISTINCT FROM OLD.current_hp AND active_kind <> 'healing')
          OR (NEW.is_on_auction IS DISTINCT FROM OLD.is_on_auction AND active_kind <> 'listing')) THEN
        RAISE EXCEPTION 'HERO_ACTIVITY_CONFLICT hero=% activity=%', OLD.id,active_kind USING ERRCODE='23514';
    END IF;
    IF NEW.owner_id IS DISTINCT FROM OLD.owner_id THEN
        IF NEW.is_on_auction OR OLD.is_dead OR OLD.is_permadead OR OLD.is_deleted
           OR EXISTS (SELECT 1 FROM equipment WHERE hero_id=OLD.id) THEN
            RAISE EXCEPTION 'HERO_TRANSFER_UNAVAILABLE hero=%', OLD.id USING ERRCODE='23514';
        END IF;
        NEW.owner_epoch := OLD.owner_epoch+1;
    END IF;
    IF (NEW.is_dead,NEW.is_permadead,NEW.dead_at)
       IS DISTINCT FROM (OLD.is_dead,OLD.is_permadead,OLD.dead_at) THEN
        NEW.life_version := OLD.life_version+1;
    END IF;
    NEW.state_version := OLD.state_version+1;
    RETURN NEW;
END $$;
-- statement
CREATE TRIGGER hero_revisions BEFORE INSERT OR UPDATE ON heroes
FOR EACH ROW EXECUTE FUNCTION arena_hero_revisions();
-- statement
CREATE FUNCTION arena_hero_owner_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='UPDATE' AND NEW.owner_id=OLD.owner_id THEN RETURN NEW; END IF;
    IF TG_OP<>'INSERT' THEN
        UPDATE hero_owner_history SET ended_at=clock_timestamp()
        WHERE hero_id=OLD.id AND owner_epoch=OLD.owner_epoch AND owner_id=OLD.owner_id AND ended_at IS NULL;
        IF NOT FOUND THEN RAISE EXCEPTION 'HERO_HISTORY_CONFLICT' USING ERRCODE='23514'; END IF;
        IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    END IF;
    INSERT INTO hero_owner_history(hero_id,owner_epoch,owner_id,source)
    VALUES(NEW.id,NEW.owner_epoch,NEW.owner_id,CASE WHEN TG_OP='INSERT' THEN 'creation' ELSE 'transfer' END);
    RETURN NEW;
END $$;
-- statement
CREATE TRIGGER hero_owner_history_write AFTER INSERT OR UPDATE OF owner_id OR DELETE ON heroes
FOR EACH ROW EXECUTE FUNCTION arena_hero_owner_history();
-- statement
CREATE FUNCTION arena_claim_identity() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE h heroes%ROWTYPE;
BEGIN
    IF TG_OP='UPDATE' AND ((NEW.hero_id,NEW.owner_id,NEW.owner_epoch,NEW.kind,NEW.operation_id,NEW.acquired_at)
                      IS DISTINCT FROM (OLD.hero_id,OLD.owner_id,OLD.owner_epoch,OLD.kind,OLD.operation_id,OLD.acquired_at)
                      OR NEW.attempt <= OLD.attempt) THEN
        RAISE EXCEPTION 'HERO_ACTIVITY_STALE_ATTEMPT' USING ERRCODE='23514';
    END IF;
    SELECT * INTO h FROM heroes WHERE id=NEW.hero_id FOR NO KEY UPDATE;
    IF NOT FOUND OR (h.owner_id, h.owner_epoch) IS DISTINCT FROM (NEW.owner_id,NEW.owner_epoch) THEN
        RAISE EXCEPTION 'HERO_OWNER_EPOCH_CONFLICT hero=%',NEW.hero_id USING ERRCODE='23514';
    END IF;
    IF h.is_deleted IS DISTINCT FROM false OR h.is_dead IS DISTINCT FROM false
       OR h.is_permadead IS DISTINCT FROM false OR (NEW.kind<>'listing' AND h.is_on_auction IS DISTINCT FROM false)
       OR (NEW.kind='listing' AND EXISTS (SELECT 1 FROM equipment WHERE hero_id=h.id)) THEN
        RAISE EXCEPTION 'HERO_ACTIVITY_UNAVAILABLE hero=%', NEW.hero_id USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
-- statement
CREATE TRIGGER hero_activity_identity BEFORE INSERT OR UPDATE ON hero_activity_claims
FOR EACH ROW EXECUTE FUNCTION arena_claim_identity();
-- statement
-- The active source projection is also a reconciliation query for already
-- accepted work. A consent-less/missing owner produces NULL, never an owner
-- inferred solely from today's Hero row. Multiple healing parts are compatible.
CREATE VIEW hero_activity_sources AS
SELECT hero_id,player_id AS owner_id,'queue'::text AS kind,id::text AS operation_id
  FROM battle_queue
UNION ALL
SELECT hero_id,user_id,'raid',room_id::text FROM raid_hero_reservations
 WHERE state IN ('PREPARING','LOCKED','READY_COUNTDOWN','STARTING','RUNNING')
UNION ALL
SELECT hero_id,seller_id,'listing',id::text FROM auction_lots WHERE status='active'
UNION ALL
SELECT DISTINCT hero_id,user_id,'healing',hero_id::text FROM hero_heal_orders
 WHERE status IN ('queued','in_progress')
UNION ALL
SELECT p.hero_id,p.user_id,'lobby',p.room_id::text FROM battle_room_participants p
 JOIN battle_rooms_lobby l ON l.id=p.room_id WHERE l.status IN ('waiting','ready','in_progress')
UNION ALL
SELECT roster.hid, CASE WHEN roster.members @> jsonb_build_array(h.owner_id) THEN h.owner_id END,
       'room',room.id::text FROM battle_rooms room
 CROSS JOIN LATERAL (
     SELECT value::integer AS hid, room.team_a_ids::jsonb AS members FROM jsonb_array_elements_text(room.team_a_hero_ids::jsonb)
     UNION ALL
     SELECT value::integer, room.team_b_ids::jsonb FROM jsonb_array_elements_text(room.team_b_hero_ids::jsonb)
 ) roster LEFT JOIN heroes h ON h.id=roster.hid
 WHERE room.status IN ('waiting','planning','simulating');
-- statement
-- A source transition is one transaction with the claim. Lock only the
-- affected heroes. Compare-and-release uses a fresh projection: cancelling
-- one treatment/room cannot remove another operation or a successor worker.
CREATE FUNCTION arena_sync_hero_activity(hid integer) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    h heroes%ROWTYPE;
    active hero_activity_claims%ROWTYPE;
    obligation record;
    need_claim boolean := false;
BEGIN
    SELECT * INTO h FROM heroes WHERE id=hid FOR NO KEY UPDATE;
    SELECT * INTO active FROM hero_activity_claims WHERE hero_id=hid FOR UPDATE;
    FOR obligation IN SELECT * FROM hero_activity_sources WHERE hero_id=hid LOOP
       IF need_claim THEN
           RAISE EXCEPTION 'HERO_ACTIVITY_CONFLICT hero=% multiple sources; reconcile before retry',hid
             USING ERRCODE='23514';
       END IF;
       need_claim := true;
       IF h.id IS NULL OR obligation.owner_id IS DISTINCT FROM h.owner_id THEN
           RAISE EXCEPTION 'HERO_ACTIVITY_OWNER_CONFLICT hero=%; check active roster and ownership',hid
             USING ERRCODE='23514';
       END IF;
       IF active.hero_id IS NULL THEN
           INSERT INTO hero_activity_claims(hero_id,owner_id,owner_epoch,kind,operation_id)
           VALUES(h.id,h.owner_id,h.owner_epoch,obligation.kind,obligation.operation_id);
       ELSIF (active.kind,active.operation_id,active.owner_epoch,active.owner_id)
             IS DISTINCT FROM (obligation.kind,obligation.operation_id,h.owner_epoch,h.owner_id) THEN
           RAISE EXCEPTION 'HERO_ACTIVITY_CONFLICT hero=% activity=%',hid,active.kind USING ERRCODE='23514';
       END IF;
    END LOOP;
    IF NOT need_claim AND active.hero_id IS NOT NULL AND active.kind NOT IN ('practice','lethal_raid_test') THEN
        DELETE FROM hero_activity_claims
         WHERE hero_id=hid AND owner_epoch=active.owner_epoch AND kind=active.kind
           AND operation_id=active.operation_id AND attempt=active.attempt;
    END IF;
END $$;
-- statement
DO $$
DECLARE hid integer;
BEGIN
    FOR hid IN SELECT DISTINCT hero_id FROM hero_activity_sources ORDER BY hero_id LOOP
        PERFORM arena_sync_hero_activity(hid);
    END LOOP;
    SELECT h.id INTO hid FROM heroes h LEFT JOIN hero_activity_claims c ON c.hero_id=h.id
     WHERE coalesce(h.is_on_auction,false) IS DISTINCT FROM coalesce(c.kind='listing',false) LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'HERO_LISTING_RECONCILIATION_REQUIRED hero=%; check active auction lot before retry',hid;
    END IF;
END $$;
-- statement
CREATE FUNCTION arena_hero_source_changed() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    ids integer[] := '{}';
    hid integer;
BEGIN
    IF TG_TABLE_NAME='battle_rooms' THEN
        IF TG_OP<>'INSERT' THEN
            ids := ids || ARRAY(SELECT value::integer FROM jsonb_array_elements_text(
                OLD.team_a_hero_ids::jsonb || OLD.team_b_hero_ids::jsonb));
        END IF;
        IF TG_OP<>'DELETE' THEN
            ids := ids || ARRAY(SELECT value::integer FROM jsonb_array_elements_text(
                NEW.team_a_hero_ids::jsonb || NEW.team_b_hero_ids::jsonb));
        END IF;
    ELSIF TG_TABLE_NAME='battle_rooms_lobby' THEN
        ids := ARRAY(SELECT p.hero_id FROM battle_room_participants p WHERE p.room_id=NEW.id);
    ELSE
        IF TG_OP<>'INSERT' THEN ids := array_append(ids, OLD.hero_id); END IF;
        IF TG_OP<>'DELETE' THEN ids := array_append(ids, NEW.hero_id); END IF;
    END IF;
    FOR hid IN SELECT DISTINCT i FROM unnest(ids) AS actor(i) WHERE i IS NOT NULL ORDER BY i LOOP
        PERFORM arena_sync_hero_activity(hid);
    END LOOP;
    RETURN NULL;
END $$;
-- statement
CREATE TRIGGER activity_queue AFTER INSERT OR UPDATE OR DELETE ON battle_queue
FOR EACH ROW EXECUTE FUNCTION arena_hero_source_changed();
-- statement
CREATE TRIGGER activity_room AFTER INSERT OR UPDATE OF status,team_a_ids,team_b_ids,team_a_hero_ids,team_b_hero_ids OR DELETE ON battle_rooms
FOR EACH ROW EXECUTE FUNCTION arena_hero_source_changed();
-- statement
CREATE TRIGGER activity_lobby_roster AFTER INSERT OR UPDATE OR DELETE ON battle_room_participants
FOR EACH ROW EXECUTE FUNCTION arena_hero_source_changed();
-- statement
CREATE TRIGGER activity_lobby_status AFTER UPDATE OF status ON battle_rooms_lobby
FOR EACH ROW EXECUTE FUNCTION arena_hero_source_changed();
-- statement
CREATE TRIGGER activity_raid AFTER INSERT OR UPDATE OF state,hero_id,room_id,user_id OR DELETE ON raid_hero_reservations
FOR EACH ROW EXECUTE FUNCTION arena_hero_source_changed();
-- statement
CREATE TRIGGER activity_listing AFTER INSERT OR UPDATE OF status,hero_id,seller_id OR DELETE ON auction_lots
FOR EACH ROW EXECUTE FUNCTION arena_hero_source_changed();
-- statement
CREATE TRIGGER activity_heal AFTER INSERT OR UPDATE OF status,hero_id,user_id OR DELETE ON hero_heal_orders
FOR EACH ROW EXECUTE FUNCTION arena_hero_source_changed();
-- statement
CREATE VIEW hero_activity_reconciliation AS
SELECT coalesce(s.hero_id,c.hero_id) AS hero_id,s.kind AS source_kind,c.kind AS claim_kind,
       s.operation_id AS source_operation,c.operation_id AS claim_operation
FROM hero_activity_sources s FULL JOIN hero_activity_claims c USING (hero_id)
LEFT JOIN heroes h ON h.id=coalesce(s.hero_id,c.hero_id)
WHERE (s.hero_id IS NOT NULL AND (s.kind,s.operation_id,s.owner_id,h.owner_epoch)
       IS DISTINCT FROM (c.kind,c.operation_id,c.owner_id,c.owner_epoch))
   OR (s.hero_id IS NULL AND c.kind NOT IN ('practice','lethal_raid_test'))
   OR c.owner_id IS DISTINCT FROM h.owner_id OR c.owner_epoch IS DISTINCT FROM h.owner_epoch;
-- statement
-- Deleting a claim directly must not make an active queue/room/lot invisible.
-- Validate the final state, not the intermediate queue -> room hand-off.
CREATE FUNCTION arena_check_activity_projection() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE hid integer;
BEGIN
    hid := CASE WHEN TG_OP='DELETE' THEN OLD.hero_id ELSE NEW.hero_id END;
    IF EXISTS (SELECT 1 FROM hero_activity_reconciliation r WHERE r.hero_id=hid) THEN
        RAISE EXCEPTION 'HERO_ACTIVITY_RECONCILIATION_REQUIRED hero=%',hid USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
-- statement
CREATE CONSTRAINT TRIGGER hero_activity_projection_guard
AFTER INSERT OR UPDATE OR DELETE ON hero_activity_claims DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION arena_check_activity_projection();
