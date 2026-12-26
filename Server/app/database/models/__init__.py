# app/database/models/__init__.py
# This package initializer ensures all sub-modules (models) are imported,
# so that SQLAlchemy's metadata includes every model.
from app.database.base import Base
from .hero import (
    # ── Models ──────────────────────────────────────────────────────
    Hero, HeroStats, HeroGenerationLayer, HeroTag,
    SkillsCatalog, HeroSkill, HeroSkillEffect, HeroHiddenTrait,
    HeroBodyPart, HeroCombatStats, HeroTitle,
    HeroResurrectionEvent, HeroHistory,
    # ── Enums ───────────────────────────────────────────────────────
    HeroRole, SkillFamily, CastType, TargetType, TargetTeam,
    SkillSourceType, HeroCondition, BodyPartStatus,
)
from .user import User
from .wallet import WalletHold, WalletPosting, WalletReceipt, WalletOutbox
from .chat_contact import ContactPreference, ContactPermission, ContactBlock, ContactRequest
from .hero_generation import HeroGenerationOperation
from .sponsorship import (
    Sponsor, SponsorCampaign, SponsorCreative, SponsorPlacement,
    SponsorContextBinding, SponsorPresentation, SponsorDisplay,
    SponsorDailyAggregate, SponsorAdminAction,
)
from .perk import Perk, HeroPerk
from .resource import GameResource
from .craft import (
    CraftRecipe, CraftRecipeResource, CraftedItem, CraftQueue,
    CraftInputReservation, CraftOutput, CraftCompletionJournal,
    CraftResourceEffect, CraftDisenchantJournal, CraftOutbox,
    CraftAdminAction,
)
from .pve import MobTemplate, RaidArenaInstance, PvEBattleLog
from .raid_boss import RaidBoss, RaidDropItem, RecipeDrop
from .tournament import TournamentTemplate, TournamentInstance
from .event import EventDefinition, EventInstance
from .currency_transaction import CurrencyTransaction
from .fixed_betting import FixedBetOffer, FixedBetTicket, FixedBetReceipt
from .battle import BattleQueueEntry, BattleBet
from .models import (
    Item, Auction, AuctionLot, AutoBid, Bid, AuctionBidReservation,
    AuctionSettlement, AuctionLedgerEntry, AuctionOutbox, Announcement,
    ChatMessage, OfflineMessage, Equipment, Stash,
    ItemInstance, InventorySlot, ItemOwnership, ItemLocationState,
    PvPMatch, PvPBattleLog, LeaderboardEntry,
)
from .armor import ArmorItem, ArmorSetBonus, PlayerArmorInventory, ArmorSlot, ArmorSetType
from .battle_room import (
    BattleRoom, HeroOrder, BattleResult, PlayerResourceInventory,
    TeamPlanningChatMessage, TacticalRoomChatMessage, HeroPairTrust,
    BattleRoomStatus, HeroStance,
)
from .battle_room_lobby import (
    BattleRoomLobby, BattleRoomParticipant, BattleRoomChatMessage,
    BattleRoomMode, BattleRoomLifecycle, BattleTeam,
)
from .combat_v2 import (
    CombatV2Battle,
    CombatV2BattleParticipant,
    CombatV2BattleEvent,
    CombatV2BattleCheckpoint,
    CombatV2ReplayManifest,
)
from .combat_execution import (
    CombatExecutionBudget, CombatExecutionJob, ExecutionRoomBinding,
    CombatExecutionAttempt, CombatExecutionArtifact, CombatExecutionOutbox,
)
from .clan import (
    Clan, ClanMember, ClanApplication, ClanActivityLog,
    ClanStorageItem, ClanStorageTransaction,
    ClanMeetup, ClanMeetupParticipant, ClanChatMessage,
    RaidTicket, RaidRegistration, RaidTournament, RaidTournamentMatch,
    ClanType, ClanMode, ClanRole, RecruitmentMode,
    ApplicationStatus, MeetupStatus, StorageAction, TicketOwnerType,
)
from .raid_v2 import (
    RaidBossTemplate, RaidBossSpawn, RaidBossProgress, RaidBossMutation,
    RaidBossPhase, RaidDropEntry,
    RaidRoom, RaidParticipant,
    RaidCoalition, RaidCoalitionClan,
    RaidAccessScore, RaidBattleLog, RaidContribution, RaidRewardRoll,
    RaidBossHistory,
)
from .raid_canonical import (
    RaidCatalogVersion, RaidBossIdentity, RaidBossIncarnation,
    RaidCanonicalRoom, CanonicalRaidRoom, RaidRoomClan, RaidHeroReservation,
    RaidRoomLockSnapshot, RaidCombatLinkage, RaidContributionSnapshot,
    RaidRewardSettlement, RaidSettlementEffect, RaidOutbox,
    RaidTicketReservation, RaidAdminAction,
    RaidCatalogCategory, RaidIncarnationState, CanonicalRaidRoomState,
    RaidHeroReservationState, RaidOutcome, RaidCombatLinkageStatus,
    RaidSettlementState, RaidEffectType, RaidEffectState,
    RaidOutboxState, RaidTicketReservationState,
    RaidQueueStatus, RaidParticipantState, RaidParticipantRole,
    RaidLifecycleLeaseStatus, RaidCatalogPublication, RaidRoomParticipant,
    RaidRoomCancellationVote, RaidLifecycleTransition, RaidLifecycleLease,
)
from . import quantum_models  # noqa: F401 – registers quantum_* tables
from .game_systems import (
    DailyQuestTemplate, PlayerDailyQuest, PlayerStreak,
    BettingMarket, MatchBet,
    HeroHealOrder,
    ResurrectionAttempt,
    CurrencyPurchase,
    Alliance, AllianceMember, AllianceWarChest,
)
