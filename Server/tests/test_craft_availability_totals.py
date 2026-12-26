"""Read-side totals must match the canonical start command's aggregation."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.craft import CraftService


@pytest.mark.asyncio
async def test_duplicate_template_requirements_use_combined_quantity():
    service = CraftService(None)
    service._requirements = AsyncMock(return_value=[
        SimpleNamespace(item_template_id=7, resource_id=None, quantity=2),
        SimpleNamespace(item_template_id=7, resource_id=None, quantity=2),
        SimpleNamespace(item_template_id=9, resource_id=None, quantity=1),
    ])
    service._grid_totals_by_template = AsyncMock(return_value={7: 3, 9: 1})

    assert await service._missing_for_recipe(42, 13) == [
        {"item_template_id": 7, "need": 4, "have": 3}
    ]
    assert not await service.can_craft(42, 13)

    service._grid_totals_by_template.return_value = {7: 4, 9: 1}
    assert await service.can_craft(42, 13)
