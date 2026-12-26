extends RefCounted
## Render one immutable server receipt. Never calculate, claim or grant a reward.
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const Arena := preload("res://scripts/arena/ArenaText.gd")
const VERSION := "pvp_material_reward_receipt_v1"
const PROFILE := "mvp_pvp_material_reward_v1"
const ZERO_REASONS := {
	"LOSS": "reward_reason_loss", "DRAW": "reward_reason_draw",
	"DAILY_CAP_REACHED": "reward_reason_cap", "TECHNICAL_CANCELLED": "reward_reason_technical",
	"INELIGIBLE_OUTCOME": "reward_reason_ineligible",
}


# A standard team reward is not a material receipt. The execution, room,
# viewer and recipient must all agree before a currency amount is shown.
static func credit(result: Dictionary, user_id: int, battle: String) -> String:
	var exec: Variant = result.get("execution")
	if user_id <= 0 or battle.is_empty() or not exec is Dictionary or exec.get("state") != "COMPLETED":
		return ""
	if str(exec.get("battle_uuid", "")) != battle or str(result.get("battle_uuid", battle)) != battle:
		return ""
	var room := _integer(result.get("room_id"))
	if room <= 0 or _integer(exec.get("room_id")) != room:
		return ""
	var side := str(result.get("viewer_team", "")).to_lower()
	var members: Variant = result.get("team_" + side + "_user_ids")
	if not side in ["a", "b"] or not members is Array or not members.any(func(id):return _integer(id) == user_id):
		return ""
	var rewards: Variant = result.get("rewards")
	if not rewards is Dictionary:
		return ""
	if rewards.is_empty():
		return Arena.text("arena_no_award")
	var receipt: Variant = rewards.get(str(user_id))
	if not receipt is Dictionary or receipt.has("version") or _integer(receipt.get("user_id")) != user_id:
		return ""
	var amount := _integer(receipt.get("currency"))
	if amount < 0:
		return ""
	return Arena.text("arena_team_credit", {"amount": amount})


static func summary(result: Dictionary, user_id: int, expected_battle_uuid: String = "") -> String:
	var battle_uuid := str(result.get("battle_uuid", expected_battle_uuid))
	var identity := Words.text("reward_battle") % (battle_uuid if not battle_uuid.is_empty() else "—")
	var rewards: Variant = result.get("rewards", {})
	if not rewards is Dictionary:
		return identity + "\n" + Words.text("reward_unconfirmed")
	if rewards.is_empty():
		return identity + "\n" + Words.text("reward_no_profile")
	var coins := credit(result, user_id, expected_battle_uuid)
	if not coins.is_empty():
		return identity + "\n" + coins
	var receipt: Variant = rewards.get(str(user_id), {})
	if not receipt is Dictionary or receipt.is_empty():
		return identity + "\n" + Words.text("reward_no_recipient")
	if user_id <= 0 or battle_uuid.is_empty() or (not expected_battle_uuid.is_empty() and battle_uuid != expected_battle_uuid) or str(receipt.get("battle_uuid", "")) != battle_uuid or _integer(receipt.get("recipient_user_id")) != user_id or str(receipt.get("version", "")) != VERSION or str(receipt.get("profile", "")) != PROFILE or str(receipt.get("award_id", "")).is_empty():
		return identity + "\n" + Words.text("reward_unconfirmed")
	var status := str(receipt.get("status", ""))
	if status == "PENDING":
		return identity + "\n" + Words.text("reward_dev_profile") + "\n" + Words.text("reward_pending")
	var quantity := _integer(receipt.get("quantity"))
	var material: Variant = receipt.get("material", {})
	var reason := str(receipt.get("reason", ""))
	if status != "SETTLED" or not quantity in [0, 1] or not material is Dictionary or str(material.get("type", "")) != "material" or _integer(material.get("template_item_id")) <= 0 or str(material.get("name", "")).is_empty():
		return identity + "\n" + Words.text("reward_unconfirmed")
	var lines: Array[String] = [identity, Words.text("reward_dev_profile")]
	if quantity == 1:
		var physical_id := _integer(receipt.get("item_instance_id"))
		var delivery := str(receipt.get("delivery", ""))
		if reason != "AWARDED" or physical_id <= 0 or _integer(receipt.get("ownership_version")) <= 0 or not delivery in ["warehouse", "overflow"]:
			return identity + "\n" + Words.text("reward_unconfirmed")
		lines.append(Words.text("reward_settled") % [str(material.name), quantity, physical_id, _integer(material.template_item_id), Words.text("reward_delivery_" + delivery)])
	else:
		if not ZERO_REASONS.has(reason):
			return identity + "\n" + Words.text("reward_unconfirmed")
		lines.append(Words.text("reward_zero") % Words.text(str(ZERO_REASONS[reason])))
	lines.append(Words.text("reward_material_route"))
	lines.append(Words.text("reward_receipt") % [str(receipt.award_id), user_id])
	var quota: Variant = receipt.get("quota", {})
	if quota is Dictionary and _integer(quota.get("limit")) > 0 and _integer(quota.get("rewarded_wins_today")) >= 0:
		lines.append(Words.text("reward_quota") % [str(receipt.get("completion_day", "—")), _integer(quota.rewarded_wins_today), _integer(quota.limit)])
	lines.append(Words.text("reward_historical_note"))
	return "\n".join(lines)


static func _integer(value: Variant) -> int:
	if not (value is int or value is float) or not is_finite(float(value)) or float(value) != float(int(value)):
		return -1
	return int(value)
