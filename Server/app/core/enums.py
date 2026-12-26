from enum import Enum


class AuctionStatus(str, Enum):
    ACTIVE = "active"
    FINISHED = "finished"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    EXPIRED_NO_BIDS = "expired_no_bids"
    SETTLEMENT_PENDING = "settlement_pending"
    SOLD = "sold"
    SETTLEMENT_FAILED = "settlement_failed"
    QUARANTINED = "quarantined"
