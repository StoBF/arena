import pytest
from httpx import AsyncClient


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_legacy_battle_predict_deprecated(test_client: AsyncClient, test_user_token: str):
    r = await test_client.get("/battle/predict", headers=_auth(test_user_token))
    assert r.status_code == 410


@pytest.mark.asyncio
async def test_legacy_battle_bet_deprecated(test_client: AsyncClient, test_user_token: str):
    r = await test_client.post(
        "/battle/bet",
        json={"hero_id": 123, "amount": "10"},
        headers=_auth(test_user_token),
    )
    assert r.status_code == 410

