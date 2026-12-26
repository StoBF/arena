-- Do not infer a past owner or a physical loadout from the current hero.
-- Reconciliation must have resolved all provable cases before this invariant.
DO $$
BEGIN
    IF EXISTS (
        SELECT FROM combat_execution_jobs
        WHERE state NOT IN ('COMPLETED','TECHNICAL_CANCELLED')
          AND (room_id IS NOT NULL OR payload->>'reservation' IS NOT NULL
               OR payload->'initial_state'->>'mode'='raid')
          AND (jsonb_typeof(payload->'physical_sources') IS DISTINCT FROM 'array'
               OR payload->'physical_sources'='[]'::jsonb)
    ) OR EXISTS (
        SELECT FROM raid_room_lock_snapshots s
        JOIN hero_activity_claims c ON c.kind='raid' AND c.operation_id=s.room_id
        WHERE s.physical_sources IS NULL OR s.physical_sources IN ('null'::jsonb,'[]'::jsonb)
    ) THEN
        RAISE EXCEPTION 'EXECUTION_AUTHORITY_MISSING: перевірте незавершені завдання та зафіксовані резерви Raid; оновлення скасовано';
    END IF;
END $$;
-- statement
-- Internal service delivery records, not an exercise catalog or scheduling queue.
CREATE TABLE service_deliveries (
    id varchar(36) PRIMARY KEY,
    account_id integer NOT NULL REFERENCES users(id),
    action text NOT NULL CHECK (action IN ('intro','paid')),
    quote_id text NOT NULL CHECK (length(quote_id) BETWEEN 1 AND 160),
    fingerprint varchar(64) NOT NULL,
    hero_id integer NOT NULL,
    owner_epoch bigint NOT NULL,
    sources jsonb NOT NULL,
    hold_id varchar(36) UNIQUE REFERENCES wallet_holds(id),
    attempt bigint NOT NULL DEFAULT 1 CHECK (attempt > 0),
    state text NOT NULL DEFAULT 'HELD' CHECK (state IN ('HELD','STARTED','DELIVERED','CANCELLED','FAILED')),
    terminal jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(hero_id,owner_epoch) REFERENCES hero_owner_history(hero_id,owner_epoch),
    UNIQUE(id,account_id),
    UNIQUE(id,account_id,action),
    CHECK ((state IN ('HELD','STARTED'))=(terminal IS NULL)),
    CHECK ((action='paid')=(hold_id IS NOT NULL))
);
-- statement
CREATE INDEX service_unfinished ON service_deliveries(updated_at,id) WHERE terminal IS NULL;
-- statement
CREATE UNIQUE INDEX one_accepted_quote ON service_deliveries(account_id,quote_id) WHERE action='paid';
-- statement
CREATE TABLE service_intents (
    account_id integer NOT NULL,
    action text NOT NULL,
    intent_id text NOT NULL CHECK (length(intent_id) BETWEEN 1 AND 160),
    operation_id varchar(36) NOT NULL,
    PRIMARY KEY(account_id,action,intent_id),
    FOREIGN KEY(operation_id,account_id,action) REFERENCES service_deliveries(id,account_id,action)
);
-- statement
-- One authoritative delivered exercise cannot settle two different commands.
CREATE UNIQUE INDEX one_confirmed_delivery ON service_deliveries((terminal->>'result_id'))
 WHERE state='DELIVERED';
-- statement
CREATE TABLE introductory_claims (
    operation_id varchar(36) PRIMARY KEY,
    account_id integer NOT NULL REFERENCES users(id),
    state text NOT NULL CHECK (state IN ('HELD','CONSUMED','RELEASED')),
    FOREIGN KEY(operation_id, account_id) REFERENCES service_deliveries(id, account_id)
);
-- statement
CREATE UNIQUE INDEX one_intro_per_account ON introductory_claims(account_id) WHERE state <> 'RELEASED';
-- statement
CREATE TABLE service_outbox (
    operation_id varchar(36) NOT NULL,
    event_type text NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(operation_id,event_type)
);
-- statement
CREATE TABLE service_event_receipts (
    consumer text NOT NULL CHECK (length(consumer)>0),
    operation_id varchar(36) NOT NULL,
    event_type text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(consumer, operation_id, event_type),
    FOREIGN KEY(operation_id,event_type) REFERENCES service_outbox(operation_id,event_type)
);
-- statement
CREATE VIEW service_delivery_reconciliation AS
SELECT d.id,d.state,d.action,d.attempt,d.updated_at
FROM service_deliveries d
LEFT JOIN hero_activity_claims c ON c.hero_id=d.hero_id AND c.kind='practice' AND c.operation_id=d.id
LEFT JOIN introductory_claims i ON i.operation_id=d.id
LEFT JOIN wallet_holds w ON w.id=d.hold_id
WHERE (d.terminal IS NULL AND (c.hero_id IS NULL OR c.owner_epoch<>d.owner_epoch OR c.attempt<>d.attempt OR c.owner_id<>d.account_id))
   OR (d.terminal IS NOT NULL AND c.hero_id IS NOT NULL)
   OR (d.action='intro' AND i.state IS DISTINCT FROM
       CASE WHEN d.terminal IS NULL THEN 'HELD' WHEN d.state='DELIVERED' THEN 'CONSUMED' ELSE 'RELEASED' END)
   OR (d.action='paid' AND (i.operation_id IS NOT NULL OR w.user_id IS DISTINCT FROM d.account_id
       OR w.operation_id IS DISTINCT FROM d.id OR w.action IS DISTINCT FROM 'practice'
       OR w.state IS DISTINCT FROM CASE WHEN d.terminal IS NULL THEN 'HELD' WHEN d.state='DELIVERED' THEN 'CAPTURED' ELSE 'RELEASED' END));
-- statement
CREATE FUNCTION arena_check_delivery() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE op_id text;
BEGIN
    IF TG_TABLE_NAME='service_deliveries' THEN
        op_id:=NEW.id;
    ELSIF TG_TABLE_NAME='hero_activity_claims' THEN
        IF OLD.kind<>'practice' THEN RETURN NULL; END IF;
        op_id:=OLD.operation_id;
    ELSIF TG_TABLE_NAME='wallet_holds' THEN
        IF NEW.action<>'practice' THEN RETURN NULL; END IF;
        op_id:=NEW.operation_id;
    ELSE
        op_id:=COALESCE(NEW.operation_id, OLD.operation_id);
    END IF;
    IF EXISTS (SELECT 1 FROM service_delivery_reconciliation WHERE id=op_id) THEN
        RAISE EXCEPTION 'DELIVERY_RECONCILIATION_REQUIRED' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
-- statement
CREATE CONSTRAINT TRIGGER check_delivery_state AFTER INSERT OR UPDATE ON service_deliveries
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_check_delivery();
-- statement
CREATE CONSTRAINT TRIGGER check_intro_hold AFTER INSERT OR UPDATE OR DELETE ON introductory_claims
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_check_delivery();
-- statement
CREATE CONSTRAINT TRIGGER check_delivery_claim AFTER UPDATE OR DELETE ON hero_activity_claims
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_check_delivery();
-- statement
CREATE CONSTRAINT TRIGGER check_delivery_funds AFTER UPDATE ON wallet_holds
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_check_delivery();
-- statement
CREATE FUNCTION arena_immutable_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'IMMUTABLE_OPERATION_EVIDENCE' USING ERRCODE='23514';
END $$;
-- statement
CREATE FUNCTION arena_guard_delivery() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' OR OLD.terminal IS NOT NULL
       OR (to_jsonb(OLD)-ARRAY['state','terminal','updated_at','attempt'])
          IS DISTINCT FROM (to_jsonb(NEW)-ARRAY['state','terminal','updated_at','attempt'])
       OR NOT ((NEW.attempt=OLD.attempt AND
                ((OLD.state='HELD' AND NEW.state IN ('STARTED','CANCELLED','FAILED')) OR
                 (OLD.state='STARTED' AND NEW.state IN ('DELIVERED','FAILED'))))
               OR (NEW.attempt=OLD.attempt+1 AND OLD.state='STARTED' AND NEW.state='STARTED')) THEN
        RAISE EXCEPTION 'INVALID_DELIVERY_TRANSITION' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
-- statement
CREATE TRIGGER guard_service_delivery BEFORE UPDATE OR DELETE ON service_deliveries
FOR EACH ROW EXECUTE FUNCTION arena_guard_delivery();
-- statement
CREATE TRIGGER guard_service_outbox BEFORE UPDATE OR DELETE ON service_outbox
FOR EACH ROW EXECUTE FUNCTION arena_immutable_evidence();
-- statement
CREATE FUNCTION arena_intro_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' OR OLD.state<>'HELD' OR NEW.state='HELD'
       OR (NEW.account_id,NEW.operation_id) IS DISTINCT FROM (OLD.account_id,OLD.operation_id) THEN
        RAISE EXCEPTION 'INTRO_TERMINAL_OR_IMMUTABLE' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
-- statement
CREATE TRIGGER guard_intro_claim BEFORE UPDATE OR DELETE ON introductory_claims
FOR EACH ROW EXECUTE FUNCTION arena_intro_transition();
-- statement
-- No live fatal mode is enabled. These sources are written only by a trusted
-- isolated lethal-contract producer, never by an HTTP client or a delivery.
CREATE TABLE fatal_rosters (
    battle_id varchar(128) NOT NULL,
    hero_id integer NOT NULL,
    owner_id integer NOT NULL REFERENCES users(id),
    owner_epoch bigint NOT NULL,
    life_version bigint NOT NULL CHECK (life_version>0),
    boss_id varchar(36) REFERENCES raid_boss_identities(id),
    revival_template_id integer NOT NULL REFERENCES items(id),
    template_revision bigint NOT NULL,
    sources jsonb NOT NULL,
    permanent_stats jsonb NOT NULL,
    mode text NOT NULL CHECK (mode='LETHAL_RAID'),
    PRIMARY KEY(battle_id,hero_id),
    FOREIGN KEY(hero_id,owner_epoch) REFERENCES hero_owner_history(hero_id,owner_epoch)
);
-- statement
CREATE TABLE confirmed_fatal_results (
    battle_id varchar(128) NOT NULL, hero_id integer NOT NULL,
    attempt bigint NOT NULL CHECK (attempt>0),
    event_time timestamptz NOT NULL,
    boss_id varchar(36) REFERENCES raid_boss_identities(id),
    PRIMARY KEY(battle_id,hero_id),
    FOREIGN KEY(battle_id,hero_id) REFERENCES fatal_rosters(battle_id,hero_id)
);
-- statement
CREATE TABLE fatal_cases (
    id varchar(36) PRIMARY KEY,
    battle_id varchar(128) NOT NULL,
    hero_id integer NOT NULL REFERENCES heroes(id),
    state text NOT NULL CHECK (state IN ('OPEN','REVIEW','REVIVED','ABSORBED')),
    deadline timestamptz NOT NULL,
    death_version bigint NOT NULL CHECK (death_version>0),
    result jsonb,
    UNIQUE(battle_id,hero_id),
    FOREIGN KEY(battle_id,hero_id) REFERENCES confirmed_fatal_results(battle_id,hero_id),
    CHECK ((state IN ('OPEN','REVIEW'))=(result IS NULL))
);
-- statement
CREATE UNIQUE INDEX one_unresolved_fatal_case ON fatal_cases(hero_id) WHERE state IN ('OPEN','REVIEW');
-- statement
CREATE INDEX pending_fatal_deadline ON fatal_cases(deadline,id) WHERE state='OPEN';
-- statement
CREATE TABLE revival_receipts (
    actor_id integer NOT NULL REFERENCES users(id),
    intent_id text NOT NULL,
    fingerprint varchar(64) NOT NULL,
    case_id varchar(36) NOT NULL UNIQUE REFERENCES fatal_cases(id),
    item_instance_id integer NOT NULL UNIQUE REFERENCES item_instances(id),
    result jsonb NOT NULL,
    PRIMARY KEY(actor_id,intent_id)
);
-- statement
CREATE TABLE fatal_absorptions (
    case_id varchar(36) PRIMARY KEY REFERENCES fatal_cases(id),
    boss_id varchar(36) NOT NULL REFERENCES raid_boss_identities(id),
    vector jsonb NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- statement
CREATE TABLE boss_permanent_totals (
    boss_id varchar(36) PRIMARY KEY REFERENCES raid_boss_identities(id),
    revision bigint NOT NULL CHECK (revision>0),
    vector jsonb NOT NULL
);
-- statement
DO $$
DECLARE tbl text;
BEGIN
    FOREACH tbl IN ARRAY ARRAY['fatal_rosters','confirmed_fatal_results','revival_receipts','fatal_absorptions','service_event_receipts','service_intents']
    LOOP
        EXECUTE format('CREATE TRIGGER immutable_%I BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION arena_immutable_evidence()', tbl,tbl);
    END LOOP;
END $$;
-- statement
CREATE FUNCTION arena_case_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' OR OLD.state NOT IN ('OPEN','REVIEW')
        OR NEW.state NOT IN ('REVIVED','ABSORBED')
        OR (NEW.id,NEW.hero_id,NEW.battle_id,NEW.deadline,NEW.death_version)
           IS DISTINCT FROM (OLD.id,OLD.hero_id,OLD.battle_id,OLD.deadline,OLD.death_version) THEN
        RAISE EXCEPTION 'FATAL_CASE_ALREADY_DECIDED' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
-- statement
CREATE TRIGGER guard_fatal_transition BEFORE UPDATE OR DELETE ON fatal_cases
FOR EACH ROW EXECUTE FUNCTION arena_case_transition();
-- statement
CREATE FUNCTION arena_life_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.is_dead,NEW.is_permadead,NEW.dead_at) IS DISTINCT FROM
       (OLD.is_dead,OLD.is_permadead,OLD.dead_at) AND NOT EXISTS (
        SELECT 1 FROM fatal_cases c JOIN fatal_rosters r USING(battle_id,hero_id)
        WHERE c.hero_id=NEW.id AND r.owner_epoch=NEW.owner_epoch AND r.owner_id=NEW.owner_id
        AND ((c.death_version=NEW.life_version AND c.state IN ('OPEN','REVIEW') AND NEW.is_dead AND NOT NEW.is_permadead)
        OR (c.death_version=OLD.life_version AND c.state='REVIVED' AND NOT NEW.is_dead AND NOT NEW.is_permadead)
        OR (c.death_version=OLD.life_version AND c.state='ABSORBED' AND NEW.is_permadead AND NEW.is_dead))
    ) THEN
        RAISE EXCEPTION 'LIFE_AUTHORITY_REQUIRED' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
-- statement
CREATE CONSTRAINT TRIGGER check_life_authority AFTER UPDATE ON heroes
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_life_transition();
-- statement
CREATE VIEW fatal_case_reconciliation AS
SELECT c.id,c.state,c.hero_id FROM fatal_cases c
JOIN confirmed_fatal_results f USING (battle_id,hero_id)
LEFT JOIN revival_receipts r ON r.case_id=c.id
LEFT JOIN fatal_absorptions a ON a.case_id=c.id
WHERE (c.state='REVIVED') IS DISTINCT FROM (r.case_id IS NOT NULL)
   OR (c.state='ABSORBED') IS DISTINCT FROM (a.case_id IS NOT NULL)
   OR (a.case_id IS NOT NULL AND a.boss_id IS DISTINCT FROM f.boss_id)
   OR c.deadline<>f.event_time+interval '168 hours';
-- statement
CREATE FUNCTION arena_fatal_effect() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE cid text;
BEGIN
    IF TG_TABLE_NAME='fatal_cases' THEN cid:=NEW.id; ELSE cid:=NEW.case_id; END IF;
    IF EXISTS (SELECT 1 FROM fatal_case_reconciliation WHERE id=cid) THEN
        RAISE EXCEPTION 'FATAL_EFFECT_CONFLICT' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
-- statement
CREATE CONSTRAINT TRIGGER check_terminal_case AFTER INSERT OR UPDATE ON fatal_cases
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_fatal_effect();
-- statement
CREATE CONSTRAINT TRIGGER check_revival_effect AFTER INSERT ON revival_receipts
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_fatal_effect();
-- statement
CREATE CONSTRAINT TRIGGER check_absorption_effect AFTER INSERT ON fatal_absorptions
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_fatal_effect();
