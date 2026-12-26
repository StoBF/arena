"""Add optional contextual sponsorship tables and fixed placement catalog.

All DDL below is frozen in this revision. No gameplay table, historical row,
financial ledger, Combat V2 payload, clock, trigger or index is modified.
"""
from alembic import op
import sqlalchemy as sa

revision = "0046_sponsorship_domain"
down_revision = "0045_execution_notifications"
branch_labels = None
depends_on = None

DDL = ['CREATE TABLE sponsors (\n'
 '\tid SERIAL NOT NULL, \n'
 '\tcode VARCHAR(64) NOT NULL, \n'
 '\tdisplay_name VARCHAR(128) NOT NULL, \n'
 '\tlegal_identity VARCHAR(256), \n'
 '\tcategory VARCHAR(32) NOT NULL, \n'
 '\tstatus VARCHAR(16) NOT NULL, \n'
 '\tapproved_domains JSON NOT NULL, \n'
 '\tcontact_metadata JSON NOT NULL, \n'
 '\tdemo BOOLEAN NOT NULL, \n'
 '\tversion INTEGER NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 "\tCONSTRAINT ck_sponsor_status CHECK (status IN ('active','paused')), \n"
 "\tCONSTRAINT ck_sponsor_category CHECK (category IN ('demo','sports','education','technology','arts')), \n"
 '\tCONSTRAINT ck_sponsor_version CHECK (version > 0), \n'
 '\tUNIQUE (code)\n'
 ')',
 'CREATE TABLE sponsor_campaigns (\n'
 '\tid SERIAL NOT NULL, \n'
 '\tsponsor_id INTEGER NOT NULL, \n'
 '\tcode VARCHAR(64) NOT NULL, \n'
 '\tname VARCHAR(128) NOT NULL, \n'
 '\tstatus VARCHAR(24) NOT NULL, \n'
 '\tstarts_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, \n'
 '\tends_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, \n'
 '\tplacement_codes JSON NOT NULL, \n'
 '\tlocales JSON NOT NULL, \n'
 '\tpriority INTEGER NOT NULL, \n'
 '\tallocation_policy VARCHAR(40) NOT NULL, \n'
 '\tdestination_url VARCHAR(512), \n'
 '\tcontract_reference VARCHAR(128), \n'
 '\tversion INTEGER NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT ck_sponsor_campaign_status CHECK (status IN '
 "('draft','pending_review','approved','active','paused','expired')), \n"
 '\tCONSTRAINT ck_sponsor_campaign_period CHECK (ends_at > starts_at), \n'
 '\tCONSTRAINT ck_sponsor_campaign_priority CHECK (priority BETWEEN 0 AND 100), \n'
 "\tCONSTRAINT ck_sponsor_campaign_allocation CHECK (allocation_policy = 'deterministic_priority_v1'), \n"
 '\tCONSTRAINT ck_sponsor_campaign_version CHECK (version > 0), \n'
 '\tFOREIGN KEY(sponsor_id) REFERENCES sponsors (id) ON DELETE RESTRICT, \n'
 '\tUNIQUE (code)\n'
 ')',
 'CREATE TABLE sponsor_creatives (\n'
 '\tid SERIAL NOT NULL, \n'
 '\tcampaign_id INTEGER NOT NULL, \n'
 '\tformat VARCHAR(16) NOT NULL, \n'
 '\tasset_key VARCHAR(64), \n'
 '\twidth INTEGER NOT NULL, \n'
 '\theight INTEGER NOT NULL, \n'
 '\tmedia_type VARCHAR(32) NOT NULL, \n'
 '\tcontent_hash VARCHAR(64) NOT NULL, \n'
 '\talt_text VARCHAR(200) NOT NULL, \n'
 '\ttext VARCHAR(240), \n'
 '\tlocale VARCHAR(2) NOT NULL, \n'
 '\tmoderation_status VARCHAR(24) NOT NULL, \n'
 '\treview_note VARCHAR(512), \n'
 '\tversion INTEGER NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 "\tCONSTRAINT ck_sponsor_creative_format CHECK (format IN ('image','text')), \n"
 "\tCONSTRAINT ck_sponsor_creative_locale CHECK (locale IN ('en','uk','pl')), \n"
 '\tCONSTRAINT ck_sponsor_creative_moderation CHECK (moderation_status IN '
 "('pending_review','approved','rejected')), \n"
 '\tCONSTRAINT ck_sponsor_creative_dimensions CHECK (width BETWEEN 1 AND 1024 AND height BETWEEN 1 AND '
 '512), \n'
 '\tCONSTRAINT ck_sponsor_creative_version CHECK (version > 0), \n'
 '\tFOREIGN KEY(campaign_id) REFERENCES sponsor_campaigns (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE TABLE sponsor_placements (\n'
 '\tcode VARCHAR(48) NOT NULL, \n'
 '\tsurface VARCHAR(64) NOT NULL, \n'
 '\tformats JSON NOT NULL, \n'
 '\tdisplay_rules JSON NOT NULL, \n'
 '\tfallback VARCHAR(64) NOT NULL, \n'
 '\tmax_concurrent INTEGER NOT NULL, \n'
 '\tPRIMARY KEY (code), \n'
 '\tCONSTRAINT ck_sponsor_placement_concurrency CHECK (max_concurrent = 1)\n'
 ')',
 'CREATE TABLE sponsor_context_bindings (\n'
 '\tid SERIAL NOT NULL, \n'
 '\tcontext_key VARCHAR(128) NOT NULL, \n'
 '\tcontext VARCHAR(24) NOT NULL, \n'
 '\troom_id INTEGER, \n'
 '\tassignments JSON NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT ck_sponsor_context CHECK (context IN '
 "('hub','auction','hero_generation','healing','match')), \n"
 '\tUNIQUE (context_key)\n'
 ')',
 'CREATE TABLE sponsor_presentations (\n'
 '\tid SERIAL NOT NULL, \n'
 '\tnonce_hash VARCHAR(64) NOT NULL, \n'
 '\tsubject_hash VARCHAR(64) NOT NULL, \n'
 '\tbinding_id INTEGER NOT NULL, \n'
 '\tassignments JSON NOT NULL, \n'
 '\texpires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tUNIQUE (nonce_hash), \n'
 '\tFOREIGN KEY(binding_id) REFERENCES sponsor_context_bindings (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE TABLE sponsor_displays (\n'
 '\tid SERIAL NOT NULL, \n'
 '\tpresentation_id INTEGER NOT NULL, \n'
 '\tplacement_code VARCHAR(48) NOT NULL, \n'
 '\tcampaign_id INTEGER NOT NULL, \n'
 '\tcreative_id INTEGER NOT NULL, \n'
 '\tvalidity VARCHAR(40) NOT NULL, \n'
 '\tbillable BOOLEAN NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_sponsor_display_nonce_placement UNIQUE (presentation_id, placement_code), \n'
 "\tCONSTRAINT ck_sponsor_display_validity CHECK (validity = 'untrusted_client_report'), \n"
 '\tCONSTRAINT ck_sponsor_display_nonbillable CHECK (billable = false), \n'
 '\tFOREIGN KEY(presentation_id) REFERENCES sponsor_presentations (id) ON DELETE CASCADE, \n'
 '\tFOREIGN KEY(placement_code) REFERENCES sponsor_placements (code) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(campaign_id) REFERENCES sponsor_campaigns (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(creative_id) REFERENCES sponsor_creatives (id) ON DELETE RESTRICT\n'
 ')',
 'CREATE TABLE sponsor_daily_aggregates (\n'
 '\tid SERIAL NOT NULL, \n'
 '\tcampaign_id INTEGER NOT NULL, \n'
 '\tplacement_code VARCHAR(48) NOT NULL, \n'
 '\tday VARCHAR(10) NOT NULL, \n'
 '\tpresentations INTEGER NOT NULL, \n'
 '\tuntrusted_displays INTEGER NOT NULL, \n'
 '\tPRIMARY KEY (id), \n'
 '\tCONSTRAINT uq_sponsor_daily_aggregate UNIQUE (campaign_id, placement_code, day), \n'
 '\tCONSTRAINT ck_sponsor_aggregate_counts CHECK (presentations >= 0 AND untrusted_displays >= 0), \n'
 '\tFOREIGN KEY(campaign_id) REFERENCES sponsor_campaigns (id) ON DELETE RESTRICT, \n'
 '\tFOREIGN KEY(placement_code) REFERENCES sponsor_placements (code) ON DELETE RESTRICT\n'
 ')',
 'CREATE TABLE sponsor_admin_actions (\n'
 '\tid SERIAL NOT NULL, \n'
 '\tactor_user_id INTEGER NOT NULL, \n'
 '\taction VARCHAR(48) NOT NULL, \n'
 '\ttarget_type VARCHAR(24) NOT NULL, \n'
 '\ttarget_id INTEGER NOT NULL, \n'
 '\ttarget_version INTEGER NOT NULL, \n'
 '\tcreated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, \n'
 '\tPRIMARY KEY (id)\n'
 ')',
 'CREATE INDEX ix_sponsor_campaign_eligibility ON sponsor_campaigns (status, starts_at, ends_at)',
 'CREATE INDEX ix_sponsor_creative_campaign ON sponsor_creatives (campaign_id, locale, moderation_status)',
 'CREATE INDEX ix_sponsor_presentation_retention ON sponsor_presentations (created_at)',
 'CREATE INDEX ix_sponsor_presentation_subject_time ON sponsor_presentations (subject_hash, created_at)']

PLACEMENTS = [{'code': 'hub_banner',
  'display_rules': {'animation': False,
                    'aspect_ratio': '4:1',
                    'cover_gameplay': False,
                    'disclosure_required': True,
                    'max_height': 256,
                    'max_texture_bytes': 524288,
                    'max_width': 1024},
  'fallback': 'arena_neutral_v1',
  'formats': ['image', 'text'],
  'max_concurrent': 1,
  'surface': 'hub_banner'},
 {'code': 'event_banner',
  'display_rules': {'animation': False,
                    'aspect_ratio': '4:1',
                    'cover_gameplay': False,
                    'disclosure_required': True,
                    'max_height': 256,
                    'max_texture_bytes': 524288,
                    'max_width': 1024},
  'fallback': 'arena_neutral_v1',
  'formats': ['image', 'text'],
  'max_concurrent': 1,
  'surface': 'event_banner'},
 {'code': 'auction_banner',
  'display_rules': {'animation': False,
                    'aspect_ratio': '4:1',
                    'cover_gameplay': False,
                    'disclosure_required': True,
                    'max_height': 256,
                    'max_texture_bytes': 524288,
                    'max_width': 1024},
  'fallback': 'arena_neutral_v1',
  'formats': ['image', 'text'],
  'max_concurrent': 1,
  'surface': 'auction_banner'},
 {'code': 'hero_generation_banner',
  'display_rules': {'animation': False,
                    'aspect_ratio': '4:1',
                    'cover_gameplay': False,
                    'disclosure_required': True,
                    'max_height': 256,
                    'max_texture_bytes': 524288,
                    'max_width': 1024},
  'fallback': 'arena_neutral_v1',
  'formats': ['image', 'text'],
  'max_concurrent': 1,
  'surface': 'hero_generation_banner'},
 {'code': 'healing_banner',
  'display_rules': {'animation': False,
                    'aspect_ratio': '4:1',
                    'cover_gameplay': False,
                    'disclosure_required': True,
                    'max_height': 256,
                    'max_texture_bytes': 524288,
                    'max_width': 1024},
  'fallback': 'arena_neutral_v1',
  'formats': ['image', 'text'],
  'max_concurrent': 1,
  'surface': 'healing_banner'},
 {'code': 'arena_perimeter',
  'display_rules': {'animation': False,
                    'aspect_ratio': '4:1',
                    'cover_gameplay': False,
                    'disclosure_required': True,
                    'max_height': 256,
                    'max_texture_bytes': 524288,
                    'max_width': 1024},
  'fallback': 'arena_neutral_v1',
  'formats': ['image', 'text'],
  'max_concurrent': 1,
  'surface': 'arena_venue'},
 {'code': 'arena_wall',
  'display_rules': {'animation': False,
                    'aspect_ratio': '4:1',
                    'cover_gameplay': False,
                    'disclosure_required': True,
                    'max_height': 256,
                    'max_texture_bytes': 524288,
                    'max_width': 1024},
  'fallback': 'arena_neutral_v1',
  'formats': ['image', 'text'],
  'max_concurrent': 1,
  'surface': 'arena_venue'},
 {'code': 'prematch_card',
  'display_rules': {'animation': False,
                    'aspect_ratio': '4:1',
                    'cover_gameplay': False,
                    'disclosure_required': True,
                    'max_height': 256,
                    'max_texture_bytes': 524288,
                    'max_width': 1024},
  'fallback': 'arena_neutral_v1',
  'formats': ['image', 'text'],
  'max_concurrent': 1,
  'surface': 'prematch_card'},
 {'code': 'result_credit',
  'display_rules': {'animation': False,
                    'aspect_ratio': '4:1',
                    'cover_gameplay': False,
                    'disclosure_required': True,
                    'max_height': 256,
                    'max_texture_bytes': 524288,
                    'max_width': 1024},
  'fallback': 'arena_neutral_v1',
  'formats': ['image', 'text'],
  'max_concurrent': 1,
  'surface': 'result_credit'},
 {'code': 'replay_overlay',
  'display_rules': {'animation': False,
                    'aspect_ratio': '4:1',
                    'cover_gameplay': False,
                    'disclosure_required': True,
                    'max_height': 256,
                    'max_texture_bytes': 524288,
                    'max_width': 1024},
  'fallback': 'arena_neutral_v1',
  'formats': ['image', 'text'],
  'max_concurrent': 1,
  'surface': 'replay_overlay'}]


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("The source migration chain requires explicitly selected PostgreSQL")
    for statement in DDL:
        op.execute(statement)
    catalog = sa.table("sponsor_placements", sa.column("code", sa.String()),
        sa.column("surface", sa.String()), sa.column("formats", sa.JSON()),
        sa.column("display_rules", sa.JSON()), sa.column("fallback", sa.String()),
        sa.column("max_concurrent", sa.Integer()))
    op.bulk_insert(catalog, PLACEMENTS)


def downgrade():
    raise RuntimeError("Sponsorship audit data is preserved; disable delivery instead of destructive downgrade")
