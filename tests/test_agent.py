import asyncio
import time
from types import SimpleNamespace

import agent as agent_module
from agent import ReplyAgent
from storage.messages import MessageRecord
from storage.hotels import HotelRecord


class RecordingLLM:
    def __init__(self, reply):
        self.reply = reply
        self.received_messages = None

    async def ainvoke(self, messages):
        self.received_messages = messages
        return SimpleNamespace(content=self.reply)


def test_reply_agent_builds_prompt_from_history_and_current_message():
    llm = RecordingLLM("可以，我帮你确认一下。")
    agent = ReplyAgent(llm=llm)
    history = [
        MessageRecord(
            cid="cid-1",
            sender_user_id="user-1",
            role="user",
            content="你好",
            item_id="item-1",
            created_at="2026-04-13T10:00:00+08:00",
        ),
        MessageRecord(
            cid="cid-1",
            sender_user_id="user-1",
            role="assistant",
            content="你好，请问想了解什么？",
            item_id="item-1",
            created_at="2026-04-13T10:00:01+08:00",
        ),
    ]

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="这个还能便宜吗？",
            history=history,
            sender_user_name="小王",
            item_id="item-1",
        )
    )

    assert reply == "可以，我帮你确认一下。"
    assert llm.received_messages is not None
    assert len(llm.received_messages) == 4
    assert "cid-1" in llm.received_messages[0].content
    assert "item-1" in llm.received_messages[0].content
    assert llm.received_messages[-1].content == "这个还能便宜吗？"


def test_reply_agent_includes_item_context_in_prompt():
    llm = RecordingLLM("可以，我帮你确认一下。")
    agent = ReplyAgent(llm=llm)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="这个还能便宜吗？",
            history=[],
            sender_user_name="小王",
            item_id="item-1",
            item_context={
                "item_id": "item-1",
                "title": "九成新办公椅",
                "price": "1500",
            },
        )
    )

    assert reply == "可以，我帮你确认一下。"
    assert llm.received_messages is not None
    assert "九成新办公椅" in llm.received_messages[0].content
    assert "1500" in llm.received_messages[0].content


def test_reply_agent_debug_prompt_dump_includes_item_context(monkeypatch):
    llm = RecordingLLM("可以，我帮你确认一下。")
    agent = ReplyAgent(llm=llm, debug_prompt=True)
    info_messages = []
    monkeypatch.setattr(agent_module.logger, "info", lambda message: info_messages.append(message))

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="这个还能便宜吗？",
            history=[
                MessageRecord(
                    cid="cid-1",
                    sender_user_id="user-1",
                    role="user",
                    content="你好",
                    item_id="item-1",
                    created_at="2026-04-13T10:00:00+08:00",
                )
            ],
            sender_user_name="小王",
            item_id="item-1",
            item_context={
                "item_id": "item-1",
                "title": "九成新办公椅",
                "price": "1500",
            },
        )
    )

    assert reply == "可以，我帮你确认一下。"
    assert any("LLM prompt context" in message for message in info_messages)
    assert any("九成新办公椅" in message for message in info_messages)
    assert any("1500" in message for message in info_messages)
    assert any("item_id: item-1" in message for message in info_messages)


class SlowLLM:
    async def ainvoke(self, messages):
        await asyncio.sleep(0.1)
        return SimpleNamespace(content="迟到的回复")


def test_reply_agent_times_out_and_falls_back():
    agent = ReplyAgent(llm=SlowLLM(), timeout_seconds=0.01)

    started_at = time.perf_counter()
    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="这个还能便宜吗？",
            history=[],
            sender_user_name="小王",
            item_id="item-1",
        )
    )
    elapsed = time.perf_counter() - started_at

    assert reply == "你好，小王，我先帮你看一下。"
    assert elapsed < 0.1


class RecordingHotelRepository:
    def __init__(self, hotels):
        self.hotels = hotels
        self.calls = []

    def list_hotels(self, enabled_only=True, limit=None):
        self.calls.append((enabled_only, limit))
        return self.hotels


class FailingHotelRepository:
    def __init__(self, error):
        self.error = error
        self.calls = []

    def list_hotels(self, enabled_only=True, limit=None):
        self.calls.append((enabled_only, limit))
        raise self.error


def test_reply_agent_uses_hotel_tool_for_catalog_questions():
    hotel_repository = RecordingHotelRepository(
        [
            HotelRecord(
                id=1,
                brand="hyatt",
                hotel_code="syxrs",
                name="三亚天丽湾凯悦酒店",
                entry_url="https://example.com/1",
                enabled=True,
                config_json={},
            ),
            HotelRecord(
                id=2,
                brand="hyatt",
                hotel_code="syxgh",
                name="三亚海棠湾君悦酒店",
                entry_url="https://example.com/2",
                enabled=True,
                config_json={},
            ),
        ]
    )
    agent = ReplyAgent(llm=None, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="你们有哪些酒店可以订？",
            history=[],
            sender_user_name="小王",
        )
    )

    assert hotel_repository.calls == [(True, None)]
    assert "三亚天丽湾凯悦酒店" in reply
    assert "三亚海棠湾君悦酒店" in reply
    assert "目前可订酒店有 2 家" in reply
    assert "品牌：" not in reply
    assert "编码：" not in reply


def test_reply_agent_uses_hotel_tool_for_implicit_catalog_question():
    hotel_repository = RecordingHotelRepository(
        [
            HotelRecord(
                id=1,
                brand="hyatt",
                hotel_code="syxrs",
                name="三亚天丽湾凯悦酒店",
                entry_url="https://example.com/1",
                enabled=True,
                config_json={},
            ),
        ]
    )
    agent = ReplyAgent(llm=None, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="你有哪些呢",
            history=[],
            sender_user_name="小王",
        )
    )

    assert hotel_repository.calls == [(True, None)]
    assert "三亚天丽湾凯悦酒店" in reply


def test_reply_agent_uses_hotel_tool_for_city_catalog_question():
    hotel_repository = RecordingHotelRepository(
        [
            HotelRecord(
                id=1,
                brand="hyatt",
                hotel_code="syxrs",
                name="三亚天丽湾凯悦酒店",
                entry_url="https://example.com/1",
                enabled=True,
                config_json={},
            ),
        ]
    )
    agent = ReplyAgent(llm=None, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="三亚的有吗",
            history=[],
            sender_user_name="小王",
        )
    )

    assert hotel_repository.calls == [(True, None)]
    assert "三亚天丽湾凯悦酒店" in reply


def test_reply_agent_keeps_facility_question_on_llm_path():
    llm = RecordingLLM("有泳池和早餐，我可以继续帮你介绍。")
    hotel_repository = RecordingHotelRepository(
        [
            HotelRecord(
                id=1,
                brand="hyatt",
                hotel_code="syxrs",
                name="三亚天丽湾凯悦酒店",
                entry_url="https://example.com/1",
                enabled=True,
                config_json={},
            ),
        ]
    )
    agent = ReplyAgent(llm=llm, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="这个酒店有哪些设施？",
            history=[],
            sender_user_name="小王",
        )
    )

    assert reply == "有泳池和早餐，我可以继续帮你介绍。"
    assert hotel_repository.calls == []
    assert llm.received_messages is not None


def test_reply_agent_includes_hotel_catalog_error_in_prompt():
    llm = RecordingLLM("我这边查询酒店信息时出了点问题，可以帮你转人工继续看看。")
    hotel_repository = FailingHotelRepository(RuntimeError("db down"))
    agent = ReplyAgent(llm=llm, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="你们有哪些酒店可以订？",
            history=[],
            sender_user_name="小王",
        )
    )

    assert reply == "我这边查询酒店信息时出了点问题，可以帮你转人工继续看看。"
    assert hotel_repository.calls == [(True, None)]
    assert llm.received_messages is not None
    assert "酒店目录查询结果：失败" in llm.received_messages[0].content
    assert "请直接告知用户当前查询失败" in llm.received_messages[0].content


def test_reply_agent_returns_catalog_failure_message_without_llm():
    hotel_repository = FailingHotelRepository(RuntimeError("db down"))
    agent = ReplyAgent(llm=None, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="你们有哪些酒店可以订？",
            history=[],
            sender_user_name="小王",
        )
    )

    assert hotel_repository.calls == [(True, None)]
    assert "查询酒店信息时出了点问题" in reply
    assert "人工" in reply


def test_reply_agent_logs_hotel_catalog_tool_execution(monkeypatch):
    hotel_repository = RecordingHotelRepository(
        [
            HotelRecord(
                id=1,
                brand="hyatt",
                hotel_code="syxrs",
                name="三亚天丽湾凯悦酒店",
                entry_url="https://example.com/1",
                enabled=True,
                config_json={},
            ),
        ]
    )
    agent = ReplyAgent(llm=None, hotel_repository=hotel_repository)
    info_messages = []
    monkeypatch.setattr(agent_module.logger, "info", lambda message: info_messages.append(message))

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="你们有哪些酒店可以订？",
            history=[],
            sender_user_name="小王",
        )
    )

    assert "三亚天丽湾凯悦酒店" in reply
    assert any("[tool:hotel_catalog] start" in message for message in info_messages)
    assert any("[tool:hotel_catalog] success" in message and "hotels=1" in message for message in info_messages)
    assert any(
        "[tool:hotel_catalog] reply_preview" in message and "目前可订酒店有 1 家" in message
        for message in info_messages
    )
