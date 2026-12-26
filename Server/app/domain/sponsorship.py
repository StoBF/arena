"""Version 1 contextual advertising contract. Contains no game rules."""
CONTEXT_PLACEMENTS = {
    "hub": ("hub_banner", "event_banner"),
    "auction": ("auction_banner",),
    "hero_generation": ("hero_generation_banner",),
    "healing": ("healing_banner",),
    "match": ("arena_perimeter", "arena_wall", "prematch_card", "result_credit", "replay_overlay", "event_banner"),
    "raid": ("raid_room_card", "raid_arena_wall", "raid_result_credit", "raid_replay_overlay"),
}
PLACEMENTS = {
    code: {
        "code": code,
        "surface": "arena_venue" if code in ("arena_perimeter", "arena_wall", "raid_arena_wall") else code,
        "formats": ["image", "text"],
        "display_rules": {"aspect_ratio": "4:1", "max_width": 1024, "max_height": 256,
                          "max_texture_bytes": 262144, "animation": False,
                          "cover_gameplay": False, "disclosure_required": True},
        "fallback": "arena_neutral_v1", "max_concurrent": 1,
    }
    for code in dict.fromkeys(code for codes in CONTEXT_PLACEMENTS.values() for code in codes)
}
ALLOWED_CATEGORIES = ("demo", "sports", "education", "technology", "arts")
LOCALES = ("en", "uk", "pl")
TRANSITIONS = {
    "draft": {"pending_review"},
    "pending_review": {"draft", "approved"},
    "approved": {"active", "paused", "expired"},
    "active": {"paused", "expired"},
    "paused": {"active", "expired"},
    "expired": set(),
}
DISCLOSURES = {"en": "Advertisement", "uk": "Реклама", "pl": "Reklama"}
DEMO_DISCLOSURES = {"en": "Fictional demo sponsor", "uk": "Вигаданий демоспонсор", "pl": "Fikcyjny sponsor demonstracyjny"}

# Physical slots are presentation-only and versioned independently of gameplay.
BOARD_CATALOG_VERSION = 1
BOARD_ARENAS = {
    "signal_ring_v1": {"revision": 1, "slots": ("signal_north_west", "signal_north_east")},
    "relay_station_v1": {"revision": 1, "slots": ("relay_north_west", "relay_north_east", "relay_south_west", "relay_south_east")},
    "vault_warden_lair_v1": {"revision": 1, "slots": ("vault_service_north", "vault_service_south")},
}
for arena_id, definition in BOARD_ARENAS.items():
    for slot_id in definition["slots"]:
        PLACEMENTS[slot_id] = {"code": slot_id, "surface": "arena_venue", "arena_id": arena_id,
            "arena_revision": definition["revision"], "catalog_version": BOARD_CATALOG_VERSION,
            "formats": ["image"], "display_rules": {"aspect_ratio": "4:1", "max_width": 1024,
            "max_height": 256, "max_texture_bytes": 262144, "animation": False,
            "cover_gameplay": False, "disclosure_required": True},
            "fallback": "arena_neutral_v1", "max_concurrent": 1}
