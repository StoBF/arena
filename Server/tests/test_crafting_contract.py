import pytest
from httpx import AsyncClient

from app.main import app


@pytest.mark.asyncio
async def test_openapi_exposes_canonical_crafting_contracts(test_client: AsyncClient):
    schema = app.openapi()
    paths = schema["paths"]
    for path in ("/craft/start", "/craft/finish", "/craft/retry", "/craft/cancel", "/craft/disenchant", "/craft/reconciliation"):
        assert path in paths
    start_body = paths["/craft/start"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    start_schema = schema["components"]["schemas"][start_body["$ref"].rsplit("/", 1)[-1]]
    assert "inputs" in start_schema["properties"]


@pytest.mark.asyncio
async def test_recipe_only_start_is_typed_legacy_rejection(test_client: AsyncClient, test_user_token):
    response = await test_client.post(
        "/craft/start",
        headers={"Authorization": f"Bearer {test_user_token}"},
        json={"recipe_id": 1, "inputs": []},
    )
    assert response.status_code == 410
    assert response.json()["detail"]["code"] == "LEGACY_CRAFT_TEMPLATE_INPUT_RETIRED"
