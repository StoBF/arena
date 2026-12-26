extends SceneTree

## Headless contract smoke for the canonical item auction UI boundary.

func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var failures: Array[String] = []
	var source := FileAccess.get_file_as_string("res://scenes/auction/AuctionScene.gd")
	var routes := FileAccess.get_file_as_string("res://core/ApiRoutes.gd")
	var network := FileAccess.get_file_as_string("res://autoload/NetworkManager.gd")
	if source.find("ApiRoutes.AUCTIONS") < 0 or source.find("ApiRoutes.BIDS") < 0:
		failures.append("AuctionScene does not load canonical item auctions/bids")
	if source.find("Idempotency-Key") < 0 or source.find("_auction_command_pending") < 0:
		failures.append("AuctionScene does not guard and key mutating commands")
	if source.find('"request_id": key') < 0 or source.find('"amount": amount_s') < 0:
		failures.append("AuctionScene does not send decimal bid strings and request identity")
	if routes.find("AUCTION_SETTLEMENT") < 0 or routes.find("AUCTION_RECONCILIATION") < 0:
		failures.append("settlement/reconciliation routes are missing")
	if network.find("extra_headers") < 0:
		failures.append("NetworkManager cannot attach command headers")
	if failures.is_empty():
		print("[AuctionSettlementContract] PASS canonical routes/decimal/idempotency/pending guard")
		quit(0)
		return
	for failure: String in failures:
		push_error("[AuctionSettlementContract] " + failure)
	quit(1)
