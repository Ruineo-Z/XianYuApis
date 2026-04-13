import asyncio

import pytest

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

    async def generate_reply(self, **_kwargs):
        return self.reply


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
