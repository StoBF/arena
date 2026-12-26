"""Fixed decimal odds, reserved integer coins and exactly-once receipts."""
from alembic import op
import sqlalchemy as sa

revision = "0055_fixed_coin_betting"
down_revision = "0054_bounded_arena_scheduling"
branch_labels = None
depends_on = None


def upgrade():
    from app.database.models.fixed_betting import FixedBetOffer, FixedBetTicket, FixedBetReceipt
    for model in (FixedBetOffer, FixedBetTicket, FixedBetReceipt):
        model.__table__.create(op.get_bind())
    op.execute("""CREATE FUNCTION fixed_offer_identity_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF (NEW.job_id, NEW.input_checksum, NEW.market_type, NEW.odds_version, NEW.odds::text, NEW.limits::text, NEW.deadline)
         IS DISTINCT FROM
         (OLD.job_id, OLD.input_checksum, OLD.market_type, OLD.odds_version, OLD.odds::text, OLD.limits::text, OLD.deadline)
         OR (OLD.state <> 'OPEN' AND NEW.state = 'OPEN')
         OR (OLD.state IN ('SETTLED','VOID') AND to_jsonb(NEW) IS DISTINCT FROM to_jsonb(OLD))
      THEN RAISE EXCEPTION 'immutable fixed offer' USING ERRCODE='23514'; END IF;
      RETURN NEW;
    END $$""")
    op.execute("CREATE TRIGGER fixed_offer_identity_guard BEFORE UPDATE ON fixed_bet_offers FOR EACH ROW EXECUTE FUNCTION fixed_offer_identity_guard()")
    op.execute("""CREATE FUNCTION fixed_ticket_identity_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF (NEW.offer_id, NEW.account_id, NEW.request_key, NEW.request_fingerprint, NEW.outcome, NEW.odds_version,
          NEW.locked_odds, NEW.stake, NEW.total_return, NEW.currency, NEW.rounding_version, NEW.accepted_at)
         IS DISTINCT FROM
         (OLD.offer_id, OLD.account_id, OLD.request_key, OLD.request_fingerprint, OLD.outcome, OLD.odds_version,
          OLD.locked_odds, OLD.stake, OLD.total_return, OLD.currency, OLD.rounding_version, OLD.accepted_at)
         OR (OLD.state <> 'RESERVED' AND NEW IS DISTINCT FROM OLD)
      THEN RAISE EXCEPTION 'immutable accepted ticket' USING ERRCODE='23514'; END IF;
      RETURN NEW;
    END $$""")
    op.execute("CREATE TRIGGER fixed_ticket_identity_guard BEFORE UPDATE ON fixed_bet_tickets FOR EACH ROW EXECUTE FUNCTION fixed_ticket_identity_guard()")


def downgrade():
    op.execute("DROP FUNCTION fixed_ticket_identity_guard() CASCADE")
    op.execute("DROP FUNCTION fixed_offer_identity_guard() CASCADE")
    for name in ("fixed_bet_receipts", "fixed_bet_tickets", "fixed_bet_offers"):
        op.drop_table(name)
