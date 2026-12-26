-- Integer hundredths at posting boundary. One debit and credit per positive posting.
-- External command identities are scoped by actor AND action. They do not
-- compete with server-generated reservation or settlement business keys.
DROP INDEX ix_bids_request_id
-- statement
CREATE UNIQUE INDEX uq_item_bid_intent ON bids(bidder_id,request_id) WHERE auction_id IS NOT NULL
-- statement
CREATE UNIQUE INDEX uq_hero_bid_intent ON bids(bidder_id,request_id) WHERE lot_id IS NOT NULL
-- statement
DROP INDEX ix_auctions_listing_request_id
-- statement
CREATE UNIQUE INDEX ix_auctions_listing_request_id ON auctions(seller_id,listing_request_id)
-- statement
DROP INDEX ix_auction_lots_listing_request_id
-- statement
CREATE UNIQUE INDEX ix_auction_lots_listing_request_id ON auction_lots(seller_id,listing_request_id)
-- statement
ALTER TABLE auction_settlements DROP CONSTRAINT uq_auction_settlement_idempotency
-- statement
CREATE UNIQUE INDEX uq_wallet_buyout_actor ON auction_settlements(buyer_id,idempotency_key)
 WHERE reason='buyout'
-- statement
CREATE UNIQUE INDEX uq_wallet_cancel_actor ON auction_settlements(seller_id,idempotency_key)
 WHERE reason='cancelled'
-- statement
CREATE TABLE wallet_holds (
 id varchar(36) PRIMARY KEY,
 user_id integer NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
 action varchar(64) NOT NULL,
 operation_id varchar(192) NOT NULL,
 terms_hash varchar(64) NOT NULL,
 amount_cents bigint NOT NULL CHECK (amount_cents BETWEEN 1 AND 999999999999),
 state varchar(12) NOT NULL CHECK (state IN ('HELD','CAPTURED','RELEASED')),
 reason varchar(128), recipient_id integer REFERENCES users(id) ON DELETE RESTRICT,
 created_at timestamptz NOT NULL DEFAULT now(), closed_at timestamptz,
 CONSTRAINT uq_wallet_hold_operation UNIQUE (user_id,action,operation_id),
 CHECK ((state='HELD')=(closed_at IS NULL)),
 CHECK ((state='RELEASED')=(reason IS NOT NULL))
)
-- statement
CREATE INDEX ix_wallet_holds_user_id ON wallet_holds(user_id)
-- statement
CREATE TABLE wallet_postings (
 id varchar(36) PRIMARY KEY,
 effect varchar(64) NOT NULL UNIQUE,
 kind varchar(64) NOT NULL,
 debit_account varchar(128) NOT NULL, credit_account varchar(128) NOT NULL,
 amount_cents bigint NOT NULL CHECK(amount_cents BETWEEN 1 AND 999999999999),
 hold_id varchar(36) UNIQUE REFERENCES wallet_holds(id),
 reverses_id varchar(36) UNIQUE REFERENCES wallet_postings(id),
 created_at timestamptz NOT NULL DEFAULT now(),
 CHECK (debit_account <> credit_account)
)
-- statement
CREATE INDEX ix_wallet_postings_debit_account ON wallet_postings(debit_account)
-- statement
CREATE INDEX ix_wallet_postings_credit_account ON wallet_postings(credit_account)
-- statement
CREATE TABLE wallet_receipts (
 actor_id integer NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
 command varchar(16) NOT NULL, action varchar(64) NOT NULL,
 intent_id varchar(192) NOT NULL, fingerprint varchar(64) NOT NULL,
 result json NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(actor_id,command,action,intent_id)
)
-- statement
CREATE TABLE wallet_outbox (
 event_id varchar(64) PRIMARY KEY, user_id integer NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
 payload json NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), delivered_at timestamptz
)
-- statement
-- Preserve the actual outstanding 0057 obligations: physical proxy maxima were
-- not held (only the winning principal); Hero and legacy proxy maxima were.
ALTER TABLE auto_bids ADD COLUMN reserved_amount numeric(12,2) NOT NULL DEFAULT 0
  CHECK(reserved_amount>=0 AND reserved_amount<=max_amount)
-- statement
UPDATE auto_bids p SET reserved_amount = p.max_amount
WHERE EXISTS (SELECT 1 FROM auction_lots l WHERE l.id=p.lot_id AND l.status='active')
 OR EXISTS (SELECT 1 FROM auctions a WHERE a.id=p.auction_id AND a.item_instance_id IS NULL AND a.status='active')
-- statement
-- Stash-only legacy bids did not maintain is_winning. A live winner is
-- attributable only with exactly one matching retained bid at current price.
DO $$
BEGIN
 IF EXISTS (
   SELECT 1 FROM auctions a WHERE a.item_instance_id IS NULL AND a.status='active'
   AND (a.winner_id IS NOT NULL OR EXISTS (SELECT 1 FROM bids b WHERE b.auction_id=a.id))
   AND (SELECT count(*) FROM bids b WHERE b.auction_id=a.id AND b.bidder_id=a.winner_id AND b.amount=a.current_price)<>1
 ) THEN
   RAISE EXCEPTION 'WALLET_AMBIGUOUS_LEGACY_BID: reconcile the active stash lot winner and bid before retry';
 END IF;
 IF EXISTS (SELECT 1 FROM auto_bids WHERE (auction_id IS NULL)=(lot_id IS NULL))
    OR EXISTS (SELECT 1 FROM auto_bids GROUP BY auction_id,lot_id,user_id HAVING count(*)>1) THEN
   RAISE EXCEPTION 'WALLET_AMBIGUOUS_AUTOBID: reconcile duplicated or ambiguous proxy identities before retry';
 END IF;
END $$;
-- statement
UPDATE bids b SET reserved_amount=b.amount, is_winning=true
 FROM auctions a WHERE b.auction_id=a.id AND a.item_instance_id IS NULL AND a.status='active'
 AND b.bidder_id=a.winner_id AND b.amount=a.current_price
-- statement
CREATE UNIQUE INDEX uq_wallet_auto_item ON auto_bids(auction_id,user_id) WHERE auction_id IS NOT NULL
-- statement
CREATE UNIQUE INDEX uq_wallet_auto_hero ON auto_bids(lot_id,user_id) WHERE lot_id IS NOT NULL
-- statement
-- Existing dedicated reservations remain authoritative. Do not copy stack,
-- physical-item or fixed-ticket money into independent wallet_holds again.
CREATE VIEW wallet_active_holds AS
 SELECT user_id, 'service'::text AS domain, id::text AS source_id, amount_cents FROM wallet_holds WHERE state='HELD'
 UNION ALL SELECT account_id,'fixed',id::text,stake*100 FROM fixed_bet_tickets WHERE state='RESERVED'
 UNION ALL SELECT bidder_id,'item',id::text,(amount*100)::bigint FROM auction_bid_reservations WHERE status='active'
 UNION ALL SELECT bidder_id,'hero',id::text,(reserved_amount*100)::bigint FROM bids
    WHERE lot_id IS NOT NULL AND is_winning AND reserved_amount>0
 UNION ALL SELECT b.bidder_id,'legacy',b.id::text,(b.reserved_amount*100)::bigint FROM bids b
    JOIN auctions a ON a.id=b.auction_id WHERE a.item_instance_id IS NULL AND b.is_winning AND b.reserved_amount>0
 UNION ALL SELECT user_id,'proxy',id::text,(reserved_amount*100)::bigint FROM auto_bids WHERE reserved_amount>0
-- statement
-- Positive opening entry for migrated accounts. Newly registered accounts are
-- funded exactly once by the INSERT trigger; no fake zero-value movement.
INSERT INTO wallet_postings(id,effect,kind,debit_account,credit_account,amount_cents)
 SELECT 'opening:'||id,'opening:'||id,'opening','system:opening','user:'||id,(balance*100)::bigint
 FROM users WHERE balance>0
-- statement
CREATE FUNCTION wallet_opening() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.balance>0 THEN
  INSERT INTO wallet_postings(id,effect,kind,debit_account,credit_account,amount_cents)
   VALUES ('opening:'||NEW.id,'opening:'||NEW.id,'opening','system:opening','user:'||NEW.id,(NEW.balance*100)::bigint);
 END IF;
 RETURN NEW;
END $$;
-- statement
CREATE TRIGGER wallet_opening AFTER INSERT ON users FOR EACH ROW EXECUTE FUNCTION wallet_opening()
-- statement
CREATE VIEW wallet_reconciliation AS
 SELECT u.id AS user_id, (u.reserved*100)::bigint AS reserved_cents, held.amount AS held_cents,
    (u.balance*100)::bigint AS balance_cents, credits.amount-debits.amount AS posted_cents
 FROM users u
 CROSS JOIN LATERAL (SELECT coalesce(sum(amount_cents),0) AS amount FROM wallet_active_holds h WHERE h.user_id=u.id) held
 CROSS JOIN LATERAL (SELECT coalesce(sum(amount_cents),0) AS amount FROM wallet_postings p WHERE p.credit_account='user:'||u.id) credits
 CROSS JOIN LATERAL (SELECT coalesce(sum(amount_cents),0) AS amount FROM wallet_postings p WHERE p.debit_account='user:'||u.id) debits
 WHERE u.reserved>u.balance OR u.reserved*100<>held.amount OR u.balance*100<>credits.amount-debits.amount
-- statement
DO $$
DECLARE bad integer;
BEGIN
 SELECT user_id INTO bad FROM wallet_reconciliation ORDER BY user_id LIMIT 1;
 IF FOUND THEN
   RAISE EXCEPTION 'WALLET_RECONCILIATION_REQUIRED account %: compare 0057 user reserved with open tickets, bids, physical reservations and proxies. No automatic adjustment; reconcile provenance then retry.', bad;
 END IF;
END $$;
-- statement
ALTER TABLE users ADD CONSTRAINT ck_wallet_available CHECK (reserved<=balance)
-- statement
CREATE FUNCTION wallet_validate() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE uid integer; account_column text; ids integer[] := '{}';
BEGIN
 IF TG_TABLE_NAME='wallet_postings' THEN
   IF NEW.debit_account LIKE 'user:%' THEN ids:=array_append(ids,substr(NEW.debit_account,6)::integer); END IF;
   IF NEW.credit_account LIKE 'user:%' THEN ids:=array_append(ids,substr(NEW.credit_account,6)::integer); END IF;
   IF NEW.reverses_id IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM wallet_postings p WHERE p.id=NEW.reverses_id
       AND p.reverses_id IS NULL AND p.amount_cents=NEW.amount_cents
       AND p.debit_account=NEW.credit_account AND p.credit_account=NEW.debit_account
   ) THEN RAISE EXCEPTION 'WALLET_REFUND_MISMATCH' USING ERRCODE='23514'; END IF;
   IF NEW.hold_id IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM wallet_holds h WHERE h.id=NEW.hold_id AND h.state='CAPTURED'
       AND NEW.amount_cents=h.amount_cents AND NEW.debit_account='user:'||h.user_id
   ) THEN RAISE EXCEPTION 'WALLET_CAPTURE_MISMATCH' USING ERRCODE='23514'; END IF;
 ELSE
   IF TG_TABLE_NAME='wallet_holds' THEN
      IF NEW.state='CAPTURED' AND NOT EXISTS (
         SELECT 1 FROM wallet_postings p WHERE p.hold_id=NEW.id
      ) THEN RAISE EXCEPTION 'WALLET_CAPTURE_MISSING_POSTING' USING ERRCODE='23514'; END IF;
   END IF;
   account_column:=TG_ARGV[0];
   IF TG_OP<>'INSERT' THEN
      ids:=array_append(ids,(to_jsonb(OLD)->>account_column)::integer);
   END IF;
   IF TG_OP<>'DELETE' THEN
      ids:=array_append(ids,(to_jsonb(NEW)->>account_column)::integer);
   END IF;
 END IF;
 FOR uid IN SELECT DISTINCT k FROM unnest(ids) k WHERE k IS NOT NULL ORDER BY k LOOP
   PERFORM id FROM users WHERE id=uid FOR UPDATE;
   IF NOT FOUND OR EXISTS(SELECT 1 FROM wallet_reconciliation WHERE user_id=uid) THEN
     RAISE EXCEPTION 'WALLET_RECONCILIATION_REQUIRED for account %', uid USING ERRCODE='23514';
   END IF;
 END LOOP;
 RETURN NULL;
END $$;
-- statement
DO $$
DECLARE t text; k text;
BEGIN
 FOR t,k IN SELECT * FROM (VALUES
   ('wallet_holds','user_id'),('fixed_bet_tickets','account_id'),('auto_bids','user_id'),
   ('bids','bidder_id'),('auction_bid_reservations','bidder_id'),('wallet_postings','')) AS src(t,k)
 LOOP
   EXECUTE format('CREATE CONSTRAINT TRIGGER wallet_validate_%I AFTER INSERT OR UPDATE OR DELETE ON %I DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION wallet_validate(%L)', t,t,k);
 END LOOP;
END $$;
-- statement
CREATE CONSTRAINT TRIGGER wallet_validate_users AFTER INSERT OR UPDATE OF balance,reserved ON users
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION wallet_validate('id')
-- statement
CREATE FUNCTION wallet_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_TABLE_NAME='wallet_holds' AND TG_OP='UPDATE' THEN
    IF OLD.state='HELD' AND NEW.state IN ('CAPTURED','RELEASED')
       AND (OLD.id,OLD.user_id,OLD.action,OLD.operation_id,OLD.terms_hash,OLD.amount_cents,OLD.created_at)
        IS NOT DISTINCT FROM (NEW.id,NEW.user_id,NEW.action,NEW.operation_id,NEW.terms_hash,NEW.amount_cents,NEW.created_at)
    THEN RETURN NEW; END IF;
 END IF;
 RAISE EXCEPTION 'WALLET_IMMUTABLE_EFFECT' USING ERRCODE='23514';
END $$;
-- statement
CREATE TRIGGER wallet_holds_immutable BEFORE UPDATE OR DELETE ON wallet_holds FOR EACH ROW EXECUTE FUNCTION wallet_immutable()
-- statement
CREATE TRIGGER wallet_postings_immutable BEFORE UPDATE OR DELETE ON wallet_postings FOR EACH ROW EXECUTE FUNCTION wallet_immutable()
-- statement
CREATE TRIGGER wallet_receipts_immutable BEFORE UPDATE OR DELETE ON wallet_receipts FOR EACH ROW EXECUTE FUNCTION wallet_immutable()
