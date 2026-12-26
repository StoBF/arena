"""Response schemas must serialize every existing physical catalog type."""
from datetime import datetime
import unittest

from pydantic import ValidationError

from app.database.models.craft import CraftedItem
from app.database.models.models import ItemType as DatabaseItemType
from app.schemas.craft import CraftedItemOut, CraftRecipeOut
from app.schemas.item import ItemCreate, ItemOut, ItemType


class EquipmentItemSchemaTests(unittest.TestCase):
    def test_api_item_types_match_existing_database_contract(self):
        self.assertEqual({value.value for value in ItemType}, {value.value for value in DatabaseItemType})

    def test_catalog_item_and_recipe_responses_support_physical_equipment_types(self):
        for kind in ("weapon", "armor", "helmet"):
            with self.subTest(kind=kind):
                created = ItemCreate(name="Fixture equipment", type=kind, slot_type="helmet")
                item = ItemOut.model_validate({"id": 1, "name": "Fixture equipment", "type": kind, "slot_type": "helmet"})
                recipe = CraftRecipeOut.model_validate({"id": 1, "name": "Fixture recipe", "item_type": kind,
                    "grade": 1, "boss_id": None, "craft_time_sec": 20, "result_item_id": 1, "resources": []})
                self.assertEqual(created.type.value, kind)
                self.assertEqual(item.model_dump(mode="json")["type"], kind)
                self.assertEqual(recipe.model_dump(mode="json")["item_type"], kind)

    def test_completed_helmet_job_serializes_actual_crafted_orm_history(self):
        # This is the actual model->response call made by GET /craft/jobs/{id}
        # and /craft/finish after the background worker has already committed.
        completed = CraftedItem(id=1, user_id=1, result_item_id=2, item_type="helmet", grade=1,
            outcome="success", is_mutated=False, recipe_id=1, created_at=datetime(2026, 12, 15),
            output_item_instance_id=5, source_craft_job_id=2)
        response = CraftedItemOut.model_validate(completed).model_dump(mode="json")
        self.assertEqual(response["item_type"], "helmet")
        self.assertEqual(response["output_item_instance_id"], 5)
        self.assertEqual(response["source_craft_job_id"], 2)

    def test_unknown_item_types_still_fail_validation(self):
        with self.assertRaises(ValidationError):
            ItemCreate(name="Invalid fixture", type="unknown_equipment", slot_type="helmet")


if __name__ == "__main__":
    unittest.main()
