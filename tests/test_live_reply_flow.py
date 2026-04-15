import asyncio
import io
import json

import pytest

import goofish_live
from goofish_live import XianyuLive
from storage.messages import MessageRecord


class RecordingRepository:
    def __init__(self):
        self.events = []

    def insert_message(self, cid, sender_user_id, role, content, item_id=None):
        self.events.append((role, content))

    def get_recent_messages(self, sender_user_id, limit=12):
        return [
            MessageRecord(
                cid="cid-1",
                sender_user_id=sender_user_id,
                role="user",
                content="你好",
                item_id="item-1",
                created_at="2026-04-13T12:00:00+08:00",
            )
        ]


class FixedReplyAgent:
    def __init__(self, reply):
        self.reply = reply
        self.last_kwargs = None

    async def generate_reply(self, **kwargs):
        self.last_kwargs = kwargs
        return self.reply


class FakeXianyuApis:
    def __init__(self, item_info):
        self.item_info = item_info
        self.requested_item_ids = []

    def get_item_info(self, item_id):
        self.requested_item_ids.append(item_id)
        return self.item_info


class FakeWebSocket:
    def __init__(self, events, should_fail=False):
        self.events = events
        self.should_fail = should_fail

    async def send(self, payload):
        self.events.append("send")
        if self.should_fail:
            raise RuntimeError("send failed")


def make_live():
    live = XianyuLive("unb=test-user;")
    live.message_repository = RecordingRepository()
    live.reply_agent = FixedReplyAgent("可以，我帮你看一下。")
    return live


def test_reply_is_persisted_after_successful_send():
    live = make_live()
    websocket_events = []
    websocket = FakeWebSocket(websocket_events)

    asyncio.run(
        live._reply_to_customer(
            websocket,
            "cid-1",
            "user-1",
            "小王",
            "这个还能便宜吗？",
            "item-1",
        )
    )

    assert websocket_events == ["send"]
    assert live.message_repository.events == [
        ("user", "这个还能便宜吗？"),
        ("assistant", "可以，我帮你看一下。"),
    ]


def test_reply_is_not_persisted_when_send_fails():
    live = make_live()
    websocket_events = []
    websocket = FakeWebSocket(websocket_events, should_fail=True)

    with pytest.raises(RuntimeError):
        asyncio.run(
            live._reply_to_customer(
                websocket,
                "cid-1",
                "user-1",
                "小王",
                "这个还能便宜吗？",
                "item-1",
            )
        )

    assert websocket_events == ["send"]
    assert live.message_repository.events == [
        ("user", "这个还能便宜吗？"),
    ]


def test_handle_message_skips_non_message_sync_events(monkeypatch):
    live = make_live()
    websocket = FakeWebSocket([])
    decrypt_called = False
    info_messages = []

    def fake_decrypt(_data):
        nonlocal decrypt_called
        decrypt_called = True
        return "{}"

    monkeypatch.setattr(goofish_live.logger, "info", lambda message: info_messages.append(message))
    monkeypatch.setattr(goofish_live, "decrypt", fake_decrypt)

    message = {
        "body": {
            "syncPushPackage": {
                "data": [
                    {
                        "objectType": 40102,
                        "data": "ignored",
                    }
                ]
            }
        }
    }

    asyncio.run(live.handle_message(message, websocket))

    assert decrypt_called is False
    assert websocket.events == []
    assert live.message_repository.events == []
    assert info_messages == []


def test_handle_message_processes_message_sync_event(monkeypatch):
    live = make_live()
    websocket_events = []
    websocket = FakeWebSocket(websocket_events)
    info_messages = []

    payload = {
        "1": {
            "2": "cid-1@goofish",
            "6": {
                "3": {
                    "4": 1,
                }
            },
            "10": {
                "reminderTitle": "小王",
                "senderUserId": "user-1",
                "reminderContent": "这个还能便宜吗？",
            },
        }
    }
    monkeypatch.setattr(goofish_live.logger, "info", lambda message: info_messages.append(message))
    monkeypatch.setattr(goofish_live, "decrypt", lambda _data: json.dumps(payload))

    message = {
        "body": {
            "syncPushPackage": {
                "data": [
                    {
                        "objectType": 40000,
                        "data": "encrypted",
                    }
                ]
            }
        }
    }

    asyncio.run(live.handle_message(message, websocket))

    assert websocket_events == ["send"]
    assert live.message_repository.events == [
        ("user", "这个还能便宜吗？"),
        ("assistant", "可以，我帮你看一下。"),
    ]
    assert any("[message] received" in message and "text=这个还能便宜吗？" in message for message in info_messages)
    assert any("[llm] start" in message for message in info_messages)
    assert any("[llm] output" in message and "可以，我帮你看一下。" in message for message in info_messages)


def test_handle_message_skips_system_reminder_message(monkeypatch):
    live = make_live()
    websocket_events = []
    websocket = FakeWebSocket(websocket_events)
    info_messages = []

    payload = {
        "1": {
            "2": "cid-1@goofish",
            "10": {
                "reminderTitle": "x***5",
                "senderUserId": "2222323614317",
                "senderUserType": 2,
                "reminderType": 1,
                "reminderContent": "[不想宝贝被砍价?设置不砍价回复  ]",
            },
        }
    }
    monkeypatch.setattr(goofish_live.logger, "info", lambda message: info_messages.append(message))
    monkeypatch.setattr(goofish_live, "decrypt", lambda _data: json.dumps(payload))

    message = {
        "body": {
            "syncPushPackage": {
                "data": [
                    {
                        "objectType": 40000,
                        "data": "encrypted",
                    }
                ]
            }
        }
    }

    asyncio.run(live.handle_message(message, websocket))

    assert websocket_events == []
    assert live.message_repository.events == []
    assert info_messages == []


def test_handle_message_processes_customer_message_even_if_text_looks_like_system_copy(monkeypatch):
    live = make_live()
    websocket_events = []
    websocket = FakeWebSocket(websocket_events)
    info_messages = []

    payload = {
        "1": {
            "2": "cid-1@goofish",
            "6": {
                "3": {
                    "4": 1,
                }
            },
            "10": {
                "reminderTitle": "x***5",
                "senderUserId": "user-1",
                "senderUserType": 0,
                "reminderContent": "小主回来啦，AI回复已暂停",
            },
        }
    }
    monkeypatch.setattr(goofish_live.logger, "info", lambda message: info_messages.append(message))
    monkeypatch.setattr(goofish_live, "decrypt", lambda _data: json.dumps(payload))

    message = {
        "body": {
            "syncPushPackage": {
                "data": [
                    {
                        "objectType": 40000,
                        "data": "encrypted",
                    }
                ]
            }
        }
    }

    asyncio.run(live.handle_message(message, websocket))

    assert websocket_events == ["send"]
    assert live.message_repository.events == [
        ("user", "小主回来啦，AI回复已暂停"),
        ("assistant", "可以，我帮你看一下。"),
    ]
    assert any("[message] received" in message and "text=小主回来啦，AI回复已暂停" in message for message in info_messages)
    assert any("[llm] start" in message for message in info_messages)
    assert any("[llm] output" in message and "可以，我帮你看一下。" in message for message in info_messages)


def test_parse_customer_message_event_uses_session_item_id(monkeypatch):
    live = make_live()

    payload = {
        "1": {
            "2": "cid-1@goofish",
            "6": {
                "3": {
                    "4": 1,
                }
            },
            "10": {
                "reminderTitle": "小王",
                "senderUserId": "user-1",
                "reminderContent": "这个还能便宜吗？",
            },
        },
        "sessionInfo": {
            "itemInfo": {
                "itemId": "item-1",
                "title": "九成新办公椅",
            }
        },
    }
    monkeypatch.setattr(goofish_live, "decrypt", lambda _data: json.dumps(payload))

    parsed = live._parse_customer_message_event(
        {
            "objectType": 40000,
            "data": "encrypted",
        }
    )

    assert parsed is not None
    assert parsed["item_id"] == "item-1"


def test_reply_to_customer_does_not_fetch_item_context_over_http_by_default(monkeypatch):
    live = make_live()
    live.xianyu = FakeXianyuApis(
        {
            "data": {
                "itemInfo": {
                    "itemId": "item-1",
                    "title": "九成新办公椅",
                    "price": "1500",
                    "mainPic": "https://example.com/chair.jpg",
                }
            }
        }
    )
    live.reply_agent = FixedReplyAgent("可以，我帮你看一下。")
    websocket = FakeWebSocket([])

    asyncio.run(
        live._reply_to_customer(
            websocket,
            "cid-1",
            "user-1",
            "小王",
            "这个还能便宜吗？",
            "item-1",
        )
    )

    assert live.xianyu.requested_item_ids == []
    assert live.reply_agent.last_kwargs is not None
    assert live.reply_agent.last_kwargs["item_context"] is None


def test_configure_logging_hides_debug_by_default(monkeypatch):
    output = io.StringIO()

    monkeypatch.delenv("LOG_LEVEL", raising=False)

    goofish_live.configure_logging(sink=output)
    goofish_live.logger.debug("debug-hidden")
    goofish_live.logger.info("info-visible")

    rendered = output.getvalue()

    assert "info-visible" in rendered
    assert "debug-hidden" not in rendered
