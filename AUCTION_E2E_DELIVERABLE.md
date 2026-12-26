# Auction + client E2E repair — deliverable

This document ties together the auction/hero/chat/UI fixes and follow-up hardening so `is_on_auction` is enforced consistently on the server wherever combat or raid teams are formed.

## Root causes (numbered)

1. **Lot detail `ValidationError`**: Nested ORM `hero` on `AuctionLotPublicOut` did not satisfy Pydantic when `available_for_gameplay` was expected as a computed/concrete field on the nested model.
2. **Thin auction popups**: Responses lacked a rich hero payload until `hero_detail` + client merge.
3. **Create-lot buyout**: Client or API treated buyout as strictly greater than starting; business rule is buyout ≥ starting when set.
4. **Generation UX**: Boost input was limited; keypad gives arbitrary amounts with server-side validation.
5. **Chat layout**: `ItemList` does not wrap long lines; replaced with wrapped labels in a scroll area.
6. **Hero preview**: Animation default was not looping while the preview is visible.
7. **`_lot_to_public` regression**: `POST /auctions/lots` and `GET /auctions/lots/{id}` called an undefined helper → `NameError` at runtime; fixed to use `auction_lot_public_with_hero_read`.
8. **Combat vs auction**: `list_heroes` excluded auction heroes, but battle/raid/battle-room paths could still accept those heroes by ID; fixed with shared checks and stricter SQL filters.

## Per-file notes

| Path | Status | Why |
|------|--------|-----|
| `Server/app/schemas/auction.py` | Changed | `AuctionLotCreate` validation; `HeroLotSummaryOut` + `available_for_gameplay`; optional `hero_detail`. |
| `Server/app/routers/auction.py` | Changed | `auction_lot_public_from_orm` / `auction_lot_public_with_hero_read`; create + detail use enriched path (no `_lot_to_public`). |
| `Server/app/services/auction_lot.py` | Changed | Decimal prices; buyout ≥ starting in service. |
| `Server/app/services/hero.py` | Changed | `raise_if_hero_blocked_for_combat` (auction, dead, permadead). |
| `Server/app/services/battle_room_service.py` | Changed | Lobby hero validation excludes deleted, auction, dead, permadead. |
| `Server/app/services/raid.py` | Changed | Raid party validation excludes deleted, auction, dead, permadead. |
| `Server/app/routers/battle.py` | Changed | Duel / team / raid / queue submit use combat guard. |
| `Server/app/routers/battle_room.py` | Changed | Tactical room create/join/order uses same eligibility rules. |
| `client/autoload/AuctionManager.gd` | Changed | Debug logging on fetch/create. |
| `client/scripts/ui/modules_mmo/AuctionModule.gd` | Changed | `hero_detail` merge; buyout submit when ≥ starting; inspect wiring. |
| `client/scripts/ui/components/ChatPanel.gd` + `.tscn` | Changed | Scroll + autowrap labels. |
| `client/scripts/ui/components/HeroPreview3D.gd` | Changed | Loop mode for preview animation. |
| `client/scripts/ui/modules_mmo/HeroCreationModule.gd` + `.tscn` | Changed | 3×4 keypad (Clear \| 0 \| All money); guard duplicate keypad. |
| `client/scripts/ui/scenes/HeroCreation.gd` + `.tscn` | Changed | Same keypad behavior where used. |

## Redis / cache

Active lot list may be cached (~30s TTL). After mutations, invalidation should refresh shape; if you see stale fields, wait for TTL or flush the relevant keys.

## Verification (run locally)

From `arena/Server` with your venv activated:

```bash
python -m pytest tests -q
```

Godot: open the client project, run the auction flow (list → detail → bid/buyout), hero creation keypad, chat long message, and hero preview selection.

## Client paths already aware of `is_on_auction`

`UIModels.gd`, `HeroInfoPanel.gd`, `hero_card_view.gd`, `HeroBottomBar.gd`, `PlayerHub.gd` surface or respect listing state in UI; server now blocks combat/raid/lobby usage even if IDs are forged.
