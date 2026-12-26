CREATE SCHEMA exact_progression;
-- statement
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='arena_exact_ledger_writer') THEN
    CREATE ROLE arena_exact_ledger_writer NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='arena_exact_ledger_reader') THEN
    CREATE ROLE arena_exact_ledger_reader NOLOGIN;
  END IF;
END $$;
-- statement
CREATE TABLE exact_progression.accounts (
  account_id text PRIMARY KEY CHECK (length(account_id) BETWEEN 1 AND 200),
  revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0),
  health numeric(78,0) NOT NULL DEFAULT 0 CHECK (health >= 0),
  stamina numeric(78,0) NOT NULL DEFAULT 0 CHECK (stamina >= 0),
  defense numeric(78,0) NOT NULL DEFAULT 0 CHECK (defense >= 0),
  vision numeric(78,0) NOT NULL DEFAULT 0 CHECK (vision >= 0),
  speed numeric(78,0) NOT NULL DEFAULT 0 CHECK (speed >= 0),
  agility numeric(78,0) NOT NULL DEFAULT 0 CHECK (agility >= 0),
  luck numeric(78,0) NOT NULL DEFAULT 0 CHECK (luck >= 0),
  willpower numeric(78,0) NOT NULL DEFAULT 0 CHECK (willpower >= 0)
);
-- statement
CREATE TABLE exact_progression.grants (
  consequence_id text PRIMARY KEY CHECK (length(consequence_id) BETWEEN 1 AND 200),
  account_id text NOT NULL REFERENCES exact_progression.accounts ON DELETE RESTRICT,
  vector jsonb NOT NULL,
  evidence jsonb NOT NULL,
  status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','APPLIED')),
  error text,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- statement
CREATE TABLE exact_progression.receipts (
  consequence_id text PRIMARY KEY REFERENCES exact_progression.grants ON DELETE RESTRICT,
  account_id text NOT NULL REFERENCES exact_progression.accounts ON DELETE RESTRICT,
  vector jsonb NOT NULL,
  account_revision bigint NOT NULL,
  applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- statement
CREATE FUNCTION exact_progression.validate_vector(v jsonb) RETURNS void
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $$
DECLARE k text; keys text[] := ARRAY['agility','defense','health','luck','speed','stamina','vision','willpower'];
BEGIN
  IF jsonb_typeof(v) IS DISTINCT FROM 'object' THEN RAISE EXCEPTION 'EXACT_VECTOR_KEYS' USING ERRCODE='22023'; END IF;
  IF (SELECT array_agg(key ORDER BY key) FROM jsonb_object_keys(v) key) IS DISTINCT FROM keys THEN
    RAISE EXCEPTION 'EXACT_VECTOR_KEYS' USING ERRCODE='22023';
  END IF;
  FOREACH k IN ARRAY keys LOOP
    IF jsonb_typeof(v->k) IS DISTINCT FROM 'string' OR (v->>k) !~ '^(0|[1-9][0-9]{0,77})$' THEN
      RAISE EXCEPTION 'EXACT_INTEGER_FORMAT %', k USING ERRCODE='22023';
    END IF;
  END LOOP;
END $$;
-- statement
CREATE FUNCTION exact_progression.enqueue(cid text, aid text, v jsonb, e jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,exact_progression AS $$
DECLARE g exact_progression.grants%ROWTYPE;
BEGIN
  PERFORM exact_progression.validate_vector(v);
  IF jsonb_typeof(e) IS DISTINCT FROM 'object' OR e='{}'::jsonb THEN
    RAISE EXCEPTION 'MISSING_GRANT_EVIDENCE' USING ERRCODE='22023';
  END IF;
  INSERT INTO exact_progression.grants(consequence_id,account_id,vector,evidence) VALUES(cid,aid,v,e) ON CONFLICT DO NOTHING;
  SELECT * INTO STRICT g FROM exact_progression.grants WHERE consequence_id=cid FOR UPDATE;
  IF g.account_id<>aid OR g.vector<>v OR g.evidence<>e THEN
    RAISE EXCEPTION 'CONSEQUENCE_CONFLICT' USING ERRCODE='22023';
  END IF;
  RETURN jsonb_build_object('status',g.status,'consequence_id',cid);
END $$;
-- statement
CREATE FUNCTION exact_progression.apply_grant(cid text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,exact_progression AS $$
DECLARE g exact_progression.grants%ROWTYPE; a exact_progression.accounts%ROWTYPE;
  k text; total numeric; totals jsonb := '{}'::jsonb;
  ceiling numeric := repeat('9',78)::numeric;
BEGIN
  SELECT * INTO STRICT g FROM exact_progression.grants WHERE consequence_id=cid FOR UPDATE;
  IF g.status='APPLIED' THEN
    RETURN jsonb_build_object('status','APPLIED','consequence_id',cid,'duplicate',true);
  END IF;
  PERFORM exact_progression.validate_vector(g.vector);
  SELECT * INTO STRICT a FROM exact_progression.accounts WHERE account_id=g.account_id FOR UPDATE;
  FOR k IN SELECT jsonb_object_keys(g.vector) LOOP
    -- Both operands were validated before casting; sum has unconstrained scale.
    total := (to_jsonb(a)->>k)::numeric + (g.vector->>k)::numeric;
    IF total>ceiling OR a.revision=9223372036854775807 THEN
      UPDATE exact_progression.grants SET error='EXACT_VECTOR_OVERFLOW' WHERE consequence_id=cid;
      RETURN jsonb_build_object('status','PENDING','error','EXACT_VECTOR_OVERFLOW','consequence_id',cid);
    END IF;
    totals := totals || jsonb_build_object(k,total::text);
  END LOOP;
  UPDATE exact_progression.accounts SET
    health=(totals->>'health')::numeric, stamina=(totals->>'stamina')::numeric,
    defense=(totals->>'defense')::numeric, vision=(totals->>'vision')::numeric,
    speed=(totals->>'speed')::numeric, agility=(totals->>'agility')::numeric,
    luck=(totals->>'luck')::numeric, willpower=(totals->>'willpower')::numeric,
    revision=revision+1 WHERE account_id=g.account_id;
  INSERT INTO exact_progression.receipts(consequence_id,account_id,vector,account_revision)
    VALUES(cid,g.account_id,g.vector,a.revision+1);
  UPDATE exact_progression.grants SET status='APPLIED', error=NULL WHERE consequence_id=cid;
  RETURN jsonb_build_object('status','APPLIED','consequence_id',cid,'duplicate',false);
END $$;
-- statement
REVOKE ALL ON SCHEMA exact_progression FROM PUBLIC;
-- statement
REVOKE ALL ON ALL TABLES IN SCHEMA exact_progression FROM PUBLIC;
-- statement
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA exact_progression FROM PUBLIC;
-- statement
GRANT USAGE ON SCHEMA exact_progression TO arena_exact_ledger_writer, arena_exact_ledger_reader;
-- statement
GRANT SELECT ON ALL TABLES IN SCHEMA exact_progression TO arena_exact_ledger_writer, arena_exact_ledger_reader;
-- statement
GRANT EXECUTE ON FUNCTION exact_progression.enqueue(text,text,jsonb,jsonb), exact_progression.apply_grant(text) TO arena_exact_ledger_writer;
