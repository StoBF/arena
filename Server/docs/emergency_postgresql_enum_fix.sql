-- Emergency manual fix when Alembic is unavailable or migrations are mid-chain.
-- Safe to re-run: uses DO blocks / IF EXISTS patterns where applicable.
-- Adjust schema if your database uses a non-public search_path.

-- 1) Native enum types (match SQLAlchemy SAEnum names + labels)
DO $t$
BEGIN
    CREATE TYPE tactical_battle_room_mode AS ENUM ('one_v_one', 'five_v_five');
EXCEPTION WHEN duplicate_object THEN NULL;
END $t$;

DO $s$
BEGIN
    CREATE TYPE battle_room_status AS ENUM (
        'waiting', 'planning', 'simulating', 'completed', 'cancelled'
    );
EXCEPTION WHEN duplicate_object THEN NULL;
END $s$;

DO $h$
BEGIN
    CREATE TYPE hero_stance AS ENUM (
        'attack', 'defense', 'control', 'support', 'intercept', 'reserve'
    );
EXCEPTION WHEN duplicate_object THEN NULL;
END $h$;

-- 2) battle_rooms.mode: widen legacy VARCHAR(8) before storing canonical strings
ALTER TABLE IF EXISTS battle_rooms
    ALTER COLUMN mode TYPE VARCHAR(32);

ALTER TABLE IF EXISTS battle_rooms
    ALTER COLUMN status TYPE VARCHAR(32);

UPDATE battle_rooms SET mode = 'one_v_one' WHERE lower(trim(mode)) IN ('1v1', 'one_v_one');
UPDATE battle_rooms SET mode = 'five_v_five' WHERE lower(trim(mode)) IN ('5v5', 'five_v_five');

ALTER TABLE IF EXISTS battle_rooms
    ALTER COLUMN mode TYPE tactical_battle_room_mode
    USING (
        CASE lower(trim(mode::text))
            WHEN '1v1' THEN 'one_v_one'::tactical_battle_room_mode
            WHEN '5v5' THEN 'five_v_five'::tactical_battle_room_mode
            WHEN 'one_v_one' THEN 'one_v_one'::tactical_battle_room_mode
            WHEN 'five_v_five' THEN 'five_v_five'::tactical_battle_room_mode
            ELSE 'one_v_one'::tactical_battle_room_mode
        END
    );

ALTER TABLE IF EXISTS battle_rooms
    ALTER COLUMN mode SET DEFAULT 'one_v_one'::tactical_battle_room_mode;

-- 3) battle_rooms.status (map informal ``finished`` → ``completed``)
UPDATE battle_rooms SET status = 'completed'
WHERE lower(trim(status::text)) IN ('finished', 'complete');

ALTER TABLE IF EXISTS battle_rooms
    ALTER COLUMN status TYPE battle_room_status
    USING (
        CASE lower(trim(status::text))
            WHEN 'waiting' THEN 'waiting'::battle_room_status
            WHEN 'planning' THEN 'planning'::battle_room_status
            WHEN 'simulating' THEN 'simulating'::battle_room_status
            WHEN 'simulation' THEN 'simulating'::battle_room_status
            WHEN 'completed' THEN 'completed'::battle_room_status
            WHEN 'finished' THEN 'completed'::battle_room_status
            WHEN 'cancelled' THEN 'cancelled'::battle_room_status
            WHEN 'canceled' THEN 'cancelled'::battle_room_status
            ELSE 'waiting'::battle_room_status
        END
    );

ALTER TABLE IF EXISTS battle_rooms
    ALTER COLUMN status SET DEFAULT 'waiting'::battle_room_status;

-- 4) hero_orders.stance
ALTER TABLE IF EXISTS hero_orders
    ALTER COLUMN stance TYPE hero_stance
    USING (
        CASE lower(trim(stance::text))
            WHEN 'attack' THEN 'attack'::hero_stance
            WHEN 'defense' THEN 'defense'::hero_stance
            WHEN 'control' THEN 'control'::hero_stance
            WHEN 'support' THEN 'support'::hero_stance
            WHEN 'intercept' THEN 'intercept'::hero_stance
            WHEN 'reserve' THEN 'reserve'::hero_stance
            ELSE 'attack'::hero_stance
        END
    );

ALTER TABLE IF EXISTS hero_orders
    ALTER COLUMN stance SET DEFAULT 'attack'::hero_stance;

-- 5) Optional JSON profile cleanup (skip if column is absent — will error; comment out if needed)
-- UPDATE heroes
-- SET tactical_market_profile = regexp_replace(
--     tactical_market_profile::text,
--     '"preferred_mode"\s*:\s*"1v1"',
--     '"preferred_mode":"one_v_one"',
--     'g'
-- )::jsonb
-- WHERE tactical_market_profile IS NOT NULL AND tactical_market_profile::text LIKE '%"1v1"%';
