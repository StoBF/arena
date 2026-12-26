-- Historical templates and physical instances start at their first recorded revision.
-- No rewrite of identity, cells, quantity or historic battle input.
ALTER TABLE items ADD COLUMN property_revision bigint NOT NULL DEFAULT 1 CHECK (property_revision > 0);
-- statement
ALTER TABLE item_instances ADD COLUMN property_revision bigint NOT NULL DEFAULT 1 CHECK (property_revision > 0);
-- statement
ALTER TABLE raid_room_lock_snapshots ADD COLUMN physical_sources jsonb;
-- statement
DO $$
BEGIN
 IF EXISTS (SELECT 1 FROM equipment WHERE item_instance_id IS NOT NULL GROUP BY item_instance_id HAVING count(*) > 1)
 OR EXISTS (SELECT 1 FROM inventory_slots WHERE item_instance_id IS NOT NULL GROUP BY item_instance_id HAVING count(*) > 1)
 OR EXISTS (
   SELECT 1 FROM equipment e JOIN heroes h ON h.id=e.hero_id
   JOIN item_instances i ON i.id=e.item_instance_id JOIN items t ON t.id=i.template_item_id
   LEFT JOIN item_ownership o ON o.item_instance_id=i.id
   WHERE i.stack_qty<>1 OR i.owner_user_id<>h.owner_id OR e.item_id<>i.template_item_id
      OR o.location_type IS DISTINCT FROM 'EQUIPPED' OR o.owner_user_id IS DISTINCT FROM h.owner_id
      OR o.hero_id IS DISTINCT FROM e.hero_id OR o.equipment_slot IS DISTINCT FROM e.slot
      OR e.slot<>t.slot_type OR t.type::text NOT IN ('equipment','weapon','armor','helmet','artifact')
      OR EXISTS (SELECT 1 FROM inventory_slots s WHERE s.item_instance_id=i.id)
 ) THEN
   RAISE EXCEPTION 'ITEM_CUSTODY_AMBIGUOUS: reconcile equipment, warehouse and canonical ownership before retrying 0060';
 END IF;
END $$;
-- statement
CREATE UNIQUE INDEX uq_equipment_physical_instance ON equipment(item_instance_id)
 WHERE item_instance_id IS NOT NULL;
-- statement
CREATE UNIQUE INDEX uq_warehouse_physical_instance ON inventory_slots(item_instance_id)
 WHERE item_instance_id IS NOT NULL;
-- statement
CREATE FUNCTION arena_guard_claimed_loadout() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
 h int;
 old_hero int;
 new_hero int;
BEGIN
 IF TG_OP='UPDATE' AND to_jsonb(NEW) IS NOT DISTINCT FROM to_jsonb(OLD) THEN RETURN NEW; END IF;
 IF TG_OP<>'INSERT' THEN old_hero:=OLD.hero_id; END IF;
 IF TG_OP<>'DELETE' THEN new_hero:=NEW.hero_id; END IF;
 FOR h IN SELECT id FROM heroes WHERE id IN (old_hero,new_hero) ORDER BY id FOR UPDATE LOOP
   IF EXISTS (SELECT 1 FROM hero_activity_claims WHERE hero_id=h) THEN
     RAISE EXCEPTION 'ITEM_ACTIVITY_CONFLICT: hero loadout is committed' USING ERRCODE='23514';
   END IF;
 END LOOP;
 IF TG_TABLE_NAME='equipment' AND TG_OP<>'DELETE' THEN
   IF NEW.item_instance_id IS NULL THEN
     RAISE EXCEPTION 'ITEM_INSTANCE_REQUIRED: a template is not physical custody' USING ERRCODE='23514';
   END IF;
   IF NOT EXISTS (
     SELECT 1 FROM item_instances i JOIN items t ON i.template_item_id=t.id JOIN heroes h ON h.id=NEW.hero_id
     WHERE i.id=NEW.item_instance_id AND i.owner_user_id=h.owner_id AND i.stack_qty=1
       AND t.id=NEW.item_id AND t.slot_type=NEW.slot
       AND t.type::text IN ('equipment','weapon','armor','helmet','artifact')
       AND NEW.slot IN ('weapon','helmet','spacesuit','boots','artifact','shield','gadget','implant','utility_belt')
     FOR UPDATE OF i
   ) THEN
     RAISE EXCEPTION 'ITEM_SLOT_INCOMPATIBLE: invalid equipped instance, quantity or owner' USING ERRCODE='23514';
   END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;
-- statement
CREATE TRIGGER guard_equipment_activity BEFORE INSERT OR UPDATE OR DELETE ON equipment
 FOR EACH ROW EXECUTE FUNCTION arena_guard_claimed_loadout();
-- statement
CREATE TRIGGER guard_item_activity BEFORE INSERT OR UPDATE OR DELETE ON item_ownership
 FOR EACH ROW EXECUTE FUNCTION arena_guard_claimed_loadout();
-- statement
CREATE FUNCTION arena_revision_item_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_TABLE_NAME='items' THEN
   IF (to_jsonb(NEW) - 'property_revision') IS NOT DISTINCT FROM (to_jsonb(OLD) - 'property_revision') THEN
     NEW.property_revision:=OLD.property_revision;
     RETURN NEW;
   END IF;
   IF EXISTS (SELECT 1 FROM equipment e JOIN hero_activity_claims c ON c.hero_id=e.hero_id
              WHERE e.item_id=OLD.id)
   OR EXISTS (SELECT 1 FROM item_instances i JOIN item_ownership o ON o.item_instance_id=i.id
              WHERE i.template_item_id=OLD.id AND o.location_type IN ('AUCTION_ESCROW','CRAFT_RESERVED')) THEN
     RAISE EXCEPTION 'ITEM_ACTIVITY_CONFLICT: template in use' USING ERRCODE='23514';
   END IF;
   NEW.property_revision:=OLD.property_revision+1;
 ELSE
   IF (NEW.template_item_id,NEW.stack_qty,NEW.owner_user_id) IS DISTINCT FROM
      (OLD.template_item_id,OLD.stack_qty,OLD.owner_user_id)
      AND EXISTS (SELECT 1 FROM equipment e WHERE e.item_instance_id=OLD.id) THEN
     RAISE EXCEPTION 'ITEM_ACTIVITY_CONFLICT: equipped source is immutable' USING ERRCODE='23514';
   END IF;
   NEW.property_revision:=OLD.property_revision+
      CASE WHEN NEW.template_item_id IS DISTINCT FROM OLD.template_item_id THEN 1 ELSE 0 END;
 END IF;
 RETURN NEW;
END $$;
-- statement
CREATE TRIGGER revision_item_template BEFORE UPDATE ON items
 FOR EACH ROW EXECUTE FUNCTION arena_revision_item_source();
-- statement
CREATE TRIGGER revision_physical_instance BEFORE UPDATE ON item_instances
 FOR EACH ROW EXECUTE FUNCTION arena_revision_item_source();
-- statement
CREATE FUNCTION arena_check_physical_projection() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
 iid int;
BEGIN
 FOR iid IN SELECT DISTINCT k FROM unnest(ARRAY[
   CASE WHEN TG_OP<>'INSERT' THEN OLD.item_instance_id END,
   CASE WHEN TG_OP<>'DELETE' THEN NEW.item_instance_id END]) k WHERE k IS NOT NULL
 LOOP
   IF EXISTS (
      SELECT 1 FROM equipment e FULL JOIN item_ownership o USING(item_instance_id)
      WHERE coalesce(e.item_instance_id,o.item_instance_id)=iid
        AND (e.id IS NOT NULL OR o.location_type='EQUIPPED')
        AND (e.id IS NULL OR o.location_type IS DISTINCT FROM 'EQUIPPED'
          OR e.hero_id IS DISTINCT FROM o.hero_id OR e.slot IS DISTINCT FROM o.equipment_slot
          OR EXISTS (SELECT 1 FROM inventory_slots WHERE item_instance_id=iid))
   ) THEN
     RAISE EXCEPTION 'ITEM_PROJECTION_CONFLICT: inconsistent physical equipment' USING ERRCODE='23514';
   END IF;
 END LOOP;
 RETURN NULL;
END $$;
-- statement
CREATE CONSTRAINT TRIGGER check_physical_equipment AFTER INSERT OR UPDATE OR DELETE ON equipment
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_check_physical_projection();
-- statement
CREATE CONSTRAINT TRIGGER check_physical_location AFTER INSERT OR UPDATE OR DELETE ON item_ownership
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_check_physical_projection();
-- statement
CREATE CONSTRAINT TRIGGER check_physical_slot AFTER INSERT OR UPDATE OR DELETE ON inventory_slots
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_check_physical_projection();
-- statement
CREATE FUNCTION arena_immutable_raid_sources() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.physical_sources IS DISTINCT FROM NEW.physical_sources THEN
   RAISE EXCEPTION 'ITEM_SOURCE_CHANGED: frozen Raid loadout' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
-- statement
CREATE TRIGGER immutable_raid_physical_sources BEFORE UPDATE ON raid_room_lock_snapshots
 FOR EACH ROW EXECUTE FUNCTION arena_immutable_raid_sources();
-- statement
-- Historical client keys remain readable verbatim; uniqueness is per
-- authenticated principal/command. Completion already has UNIQUE(craft_job_id).
DROP INDEX ix_craft_queue_operation_key;
-- statement
CREATE UNIQUE INDEX ix_craft_queue_operation_key ON craft_queue(user_id,operation_key);
-- statement
ALTER TABLE craft_completion_journal DROP CONSTRAINT uq_craft_completion_operation;
-- statement
ALTER TABLE craft_disenchant_journal DROP CONSTRAINT uq_craft_disenchant_operation,
 ADD CONSTRAINT uq_craft_disenchant_actor UNIQUE(user_id,operation_key);
-- statement
ALTER TABLE craft_admin_actions DROP CONSTRAINT uq_craft_admin_action_key,
 ADD CONSTRAINT uq_craft_admin_actor_action UNIQUE(actor_user_id,action_type,action_key);
-- statement
CREATE TABLE item_operation_receipts (
 actor_id integer NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
 action varchar(32) NOT NULL,
 intent_id varchar(192) NOT NULL,
 fingerprint varchar(64) NOT NULL,
 response jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (actor_id, action, intent_id)
);
-- statement
CREATE TABLE item_operation_outbox (
 event_key varchar(160) PRIMARY KEY,
 actor_id integer NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
 action varchar(32) NOT NULL,
 payload jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 delivered_at timestamptz
);
