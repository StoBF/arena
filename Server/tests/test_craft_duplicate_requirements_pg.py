"""The availability read and transaction agree about repeated inputs."""
from uuid import uuid4

import pytest

from app.database.models.craft import CraftRecipeResource
from app.services.craft import CraftService
from app.services.crafting_completion import CraftCommandError
from tests.test_crafting_completion import _fixture


@pytest.mark.asyncio
async def test_duplicate_requirement_cannot_advertise_short_stack(async_session, test_user):
    recipe, material, _result, instance = await _fixture(async_session, test_user, quantity=3)
    first = (await CraftService(async_session)._requirements(recipe.id))[0]
    async_session.add(CraftRecipeResource(
        recipe_id=recipe.id, resource_id=first.resource_id,
        item_template_id=material.id, quantity=2, type="physical",
    ))
    await async_session.commit()

    service = CraftService(async_session)
    assert not await service.can_craft(test_user.id, recipe)
    with pytest.raises(CraftCommandError) as failure:
        await service.start_craft(test_user.id, recipe.id, [{
            "item_instance_id": instance.id, "expected_version": 1, "quantity": 3,
        }], operation_key=str(uuid4()))
    assert failure.value.code == "CRAFT_INPUT_REQUIRED"
