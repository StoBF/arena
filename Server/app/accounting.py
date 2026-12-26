from decimal import Decimal
from typing import Optional
from fastapi import HTTPException
from app.services.base_service import BaseService
from app.services.wallet import Wallet, cents, money, adjust_reserved
from app.database.models.currency_transaction import CurrencyTransaction


class AccountingService(BaseService):
    async def adjust_balance(self, user_id: int, amount: Decimal, tx_type: str,
                             reference_id: Optional[int] = None, field: str = "balance", *,
                             business_id=None, counterparty=None):
        """Domain reservation/legacy journal adapter. Caller owns commit and resource locks."""
        minor = cents(amount)
        if not minor:
            raise HTTPException(422, detail={"code": "INVALID_WALLET_AMOUNT"})
        wallet = Wallet(self.session)
        user = (await wallet.lock(user_id))[user_id]
        if field == "reserved":
            adjust_reserved(user, minor)
        elif field == "balance":
            identity = business_id if business_id is not None else reference_id
            await wallet.post_locked(user, minor, tx_type, identity, counterparty=counterparty)
        else:
            raise HTTPException(400, detail={"code":"UNSUPPORTED_WALLET_FIELD"})
        tx = CurrencyTransaction(user_id=user_id, amount=money(minor), type=tx_type, reference_id=reference_id)
        self.session.add(tx)
        await self.session.flush()
        return tx
