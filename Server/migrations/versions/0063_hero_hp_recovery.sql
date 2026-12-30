-- current_hp of existing heroes is not touched: nobody loses or gains HP.
-- battle_hp_ppm is the share of HP (parts per million) left after the last
-- battle; NULL means that current_hp is the starting point. Both values count
-- from hp_marked_at. With the switch off the server never reads them.
ALTER TABLE heroes
 ADD COLUMN battle_hp_ppm integer CHECK (battle_hp_ppm BETWEEN 0 AND 1000000),
 ADD COLUMN hp_marked_at timestamptz NOT NULL DEFAULT now();
-- statement
-- Any other writer of current_hp (healing, revival, a confirmed death) starts
-- a new count without knowing about these columns.
CREATE FUNCTION arena_hero_hp_marker() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.current_hp IS DISTINCT FROM OLD.current_hp
       AND NEW.hp_marked_at IS NOT DISTINCT FROM OLD.hp_marked_at THEN
        NEW.battle_hp_ppm := NULL;
        NEW.hp_marked_at := clock_timestamp();
    END IF;
    RETURN NEW;
END $$;
-- statement
CREATE TRIGGER hero_hp_marker BEFORE UPDATE ON heroes
FOR EACH ROW EXECUTE FUNCTION arena_hero_hp_marker();
