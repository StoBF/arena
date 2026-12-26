from app.services.tactical_room_realtime import (
    register_ws_client,
    room_ws_registry_summary,
    unregister_ws_client,
)


def test_room_websocket_registry_deduplicates_and_removes_empty_room_entry() -> None:
    room_id = 987654321
    websocket = object()

    register_ws_client(room_id, websocket, 11, "a")
    register_ws_client(room_id, websocket, 11, "a")

    registered = room_ws_registry_summary(room_id)
    assert registered == {
        "room_id": room_id,
        "connection_count": 1,
        "user_ids": [11],
        "teams": ["a"],
        "room_registry_present": True,
        "pubsub_task_present": False,
    }

    unregister_ws_client(room_id, websocket)

    assert room_ws_registry_summary(room_id) == {
        "room_id": room_id,
        "connection_count": 0,
        "user_ids": [],
        "teams": [],
        "room_registry_present": False,
        "pubsub_task_present": False,
    }
