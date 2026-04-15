import asyncio
import time
from types import SimpleNamespace

import agent as agent_module
from agent import ReplyAgent
from langchain_core.messages import AIMessage, ToolMessage
from storage.messages import MessageRecord
from storage.hotels import HotelRecord, InvalidRoomQueryError, RoomPriceRecord


class RecordingLLM:
    def __init__(self, reply):
        self.reply = reply
        self.received_messages = None

    async def ainvoke(self, messages):
        self.received_messages = messages
        return SimpleNamespace(content=self.reply)


class ToolCallingLLM:
    def __init__(self, tool_calls, final_reply):
        self.tool_calls = tool_calls
        self.final_reply = final_reply
        self.bound_tools = None
        self.bind_kwargs = None
        self.invocations = []

    def bind_tools(self, tools, **kwargs):
        self.bound_tools = {tool.name: tool for tool in tools}
        self.bind_kwargs = kwargs
        return self

    async def ainvoke(self, messages):
        self.invocations.append(messages)
        if len(self.invocations) == 1:
            return AIMessage(content="", tool_calls=self.tool_calls)
        return AIMessage(content=self.final_reply)


class MultiStepToolCallingLLM:
    def __init__(self, responses):
        self.responses = responses
        self.bound_tools = None
        self.bind_kwargs = None
        self.invocations = []

    def bind_tools(self, tools, **kwargs):
        self.bound_tools = {tool.name: tool for tool in tools}
        self.bind_kwargs = kwargs
        return self

    async def ainvoke(self, messages):
        self.invocations.append(messages)
        index = len(self.invocations) - 1
        return self.responses[index]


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
        self.find_calls = []
        self.room_calls = []
        self.rooms = []

    def list_hotels(self, enabled_only=True, limit=None):
        self.calls.append((enabled_only, limit))
        return self.hotels

    def find_hotels(self, hotel_name=None, enabled_only=True, limit=None):
        self.find_calls.append((hotel_name, enabled_only, limit))
        if not hotel_name:
            return self.hotels[: limit or None]
        filtered = [hotel for hotel in self.hotels if hotel_name in hotel.name]
        if limit is not None:
            filtered = filtered[:limit]
        return filtered

    def list_room_prices(
        self,
        hotel_name=None,
        checkin_date=None,
        checkout_date=None,
        enabled_only=True,
    ):
        self.room_calls.append((hotel_name, checkin_date, checkout_date, enabled_only))
        return self.rooms


class FailingHotelRepository:
    def __init__(self, error):
        self.error = error
        self.calls = []

    def list_hotels(self, enabled_only=True, limit=None):
        self.calls.append((enabled_only, limit))
        raise self.error


class RoomValidationErrorHotelRepository(RecordingHotelRepository):
    def list_room_prices(
        self,
        hotel_name=None,
        checkin_date=None,
        checkout_date=None,
        enabled_only=True,
    ):
        self.room_calls.append((hotel_name, checkin_date, checkout_date, enabled_only))
        raise InvalidRoomQueryError("离店日期必须晚于入住日期。")


class RoomBackendValueErrorHotelRepository(RecordingHotelRepository):
    def list_room_prices(
        self,
        hotel_name=None,
        checkin_date=None,
        checkout_date=None,
        enabled_only=True,
    ):
        self.room_calls.append((hotel_name, checkin_date, checkout_date, enabled_only))
        raise ValueError("price parse failed")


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
    llm = ToolCallingLLM(
        tool_calls=[
            {
                "name": "query_hotels",
                "args": {},
                "id": "call_hotel_error",
                "type": "tool_call",
            }
        ],
        final_reply="我这边查询酒店信息时出了点问题，可以帮你转人工继续看看。",
    )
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
    tool_messages = [message for message in llm.invocations[1] if isinstance(message, ToolMessage)]
    assert len(tool_messages) == 1
    assert "酒店目录查询失败" in tool_messages[0].content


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


def test_reply_agent_uses_room_query_tool_via_langchain_function_call():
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
    hotel_repository.rooms = [
        RoomPriceRecord(
            hotel_id=1,
            hotel_name="三亚天丽湾凯悦酒店",
            room_code="1VDK",
            room_name="豪华海景房（1张大床）",
            price=580.0,
            currency="CNY",
            description="适合偏好海景的情侣入住",
            snapshot_id=84,
            fetched_at="2026-04-11T13:35:19+00:00",
            nightly_prices=[580.0],
        )
    ]
    llm = ToolCallingLLM(
        tool_calls=[
            {
                "name": "query_room_prices",
                "args": {
                    "hotel_name": "凯悦",
                    "checkin_date": "2026-04-17",
                    "checkout_date": "2026-04-18",
                },
                "id": "call_room_1",
                "type": "tool_call",
            }
        ],
        final_reply="有一间更符合你需求的是三亚天丽湾凯悦酒店的豪华海景房，价格 580 元。",
    )
    agent = ReplyAgent(llm=llm, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="后天住一晚，想看海景房",
            history=[],
            sender_user_name="小王",
        )
    )

    assert reply == "有一间更符合你需求的是三亚天丽湾凯悦酒店的豪华海景房，价格 580 元。"
    assert llm.bound_tools is not None
    assert "query_hotels" in llm.bound_tools
    assert "query_room_prices" in llm.bound_tools
    assert hotel_repository.room_calls == [("凯悦", "2026-04-17", "2026-04-18", True)]
    assert len(llm.invocations) == 2
    assert "当前日期" in llm.invocations[0][0].content
    assert "YYYY-MM-DD" in llm.bound_tools["query_room_prices"].description
    tool_messages = [message for message in llm.invocations[1] if isinstance(message, ToolMessage)]
    assert len(tool_messages) == 1
    assert "豪华海景房（1张大床）" in tool_messages[0].content
    assert "适合偏好海景的情侣入住" in tool_messages[0].content
    assert '"total_price": 580.0' in tool_messages[0].content
    assert '"nightly_prices": [580.0]' in tool_messages[0].content


def test_reply_agent_can_chain_hotel_and_room_tools_in_one_run():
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
    hotel_repository.rooms = [
        RoomPriceRecord(
            hotel_id=1,
            hotel_name="三亚天丽湾凯悦酒店",
            room_code="KING",
            room_name="园景房（1张大床）",
            price=4514.0,
            currency="CNY",
            description="适合预算优先的入住需求",
            snapshot_id=103,
            fetched_at="2026-04-11T13:35:19+00:00",
            night_count=4,
            nightly_prices=[1188.0, 1188.0, 1188.0, 950.0],
        )
    ]
    llm = MultiStepToolCallingLLM(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "query_hotels",
                        "args": {},
                        "id": "call_hotel_chain",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "query_room_prices",
                        "args": {
                            "hotel_name": "三亚天丽湾凯悦酒店",
                            "checkin_date": "2026-05-01",
                            "checkout_date": "2026-05-05",
                        },
                        "id": "call_room_chain",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="三亚天丽湾凯悦酒店 5月1日入住、5月5日退房有园景房，总价4514元。"),
        ]
    )
    agent = ReplyAgent(llm=llm, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="你们有哪些酒店，五月一号入住，5号退房",
            history=[],
            sender_user_name="小王",
        )
    )

    assert reply == "三亚天丽湾凯悦酒店 5月1日入住、5月5日退房有园景房，总价4514元。"
    assert hotel_repository.calls == [(True, None)]
    assert hotel_repository.room_calls == [("三亚天丽湾凯悦酒店", "2026-05-01", "2026-05-05", True)]
    assert len(llm.invocations) == 3
    second_tool_messages = [message for message in llm.invocations[2] if isinstance(message, ToolMessage)]
    assert len(second_tool_messages) == 2
    assert "三亚天丽湾凯悦酒店" in second_tool_messages[0].content
    assert '"total_price": 4514.0' in second_tool_messages[1].content


def test_reply_agent_uses_hotel_catalog_tool_via_langchain_function_call():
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
    llm = ToolCallingLLM(
        tool_calls=[
            {
                "name": "query_hotels",
                "args": {},
                "id": "call_hotel_1",
                "type": "tool_call",
            }
        ],
        final_reply="目前可订酒店有 2 家：三亚天丽湾凯悦酒店、三亚海棠湾君悦酒店。",
    )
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

    assert reply == "目前可订酒店有 2 家：三亚天丽湾凯悦酒店、三亚海棠湾君悦酒店。"
    assert llm.bound_tools is not None
    assert "query_hotels" in llm.bound_tools
    assert "酒店列表" in llm.bound_tools["query_hotels"].description
    assert hotel_repository.calls == [(True, None)]
    assert hotel_repository.room_calls == []
    assert len(llm.invocations) == 2
    tool_messages = [message for message in llm.invocations[1] if isinstance(message, ToolMessage)]
    assert len(tool_messages) == 1
    assert "三亚天丽湾凯悦酒店" in tool_messages[0].content
    assert "三亚海棠湾君悦酒店" in tool_messages[0].content


def test_reply_agent_uses_room_query_tool_for_generic_have_question():
    hotel_repository = RecordingHotelRepository([])
    llm = ToolCallingLLM(
        tool_calls=[
            {
                "name": "query_room_prices",
                "args": {
                    "hotel_name": None,
                    "checkin_date": "2026-04-17",
                    "checkout_date": "2026-04-18",
                },
                "id": "call_room_2",
                "type": "tool_call",
            }
        ],
        final_reply="我先帮你查房型。",
    )
    agent = ReplyAgent(llm=llm, hotel_repository=hotel_repository)

    asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="海景房有吗？",
            history=[],
            sender_user_name="小王",
        )
    )

    assert hotel_repository.room_calls == [(None, "2026-04-17", "2026-04-18", True)]
    assert hotel_repository.calls == []


def test_reply_agent_validates_room_query_dates_before_repository_call():
    hotel_repository = RecordingHotelRepository([])
    llm = ToolCallingLLM(
        tool_calls=[
            {
                "name": "query_room_prices",
                "args": {
                    "hotel_name": None,
                    "checkin_date": "2026-04-18",
                    "checkout_date": "2026-04-17",
                },
                "id": "call_room_invalid",
                "type": "tool_call",
            }
        ],
        final_reply="请确认入住和离店日期。",
    )
    agent = ReplyAgent(llm=llm, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="我4月18号入住，17号退房",
            history=[],
            sender_user_name="小王",
        )
    )

    assert reply == "请确认入住和离店日期。"
    assert hotel_repository.room_calls == []
    tool_messages = [message for message in llm.invocations[1] if isinstance(message, ToolMessage)]
    assert len(tool_messages) == 1
    assert "离店日期必须晚于入住日期" in tool_messages[0].content


def test_reply_agent_rejects_malformed_room_query_dates_before_repository_call():
    hotel_repository = RecordingHotelRepository([])
    llm = ToolCallingLLM(
        tool_calls=[
            {
                "name": "query_room_prices",
                "args": {
                    "hotel_name": None,
                    "checkin_date": "2026/04/17",
                    "checkout_date": "2026-04-18",
                },
                "id": "call_room_bad_format",
                "type": "tool_call",
            }
        ],
        final_reply="请确认入住日期格式。",
    )
    agent = ReplyAgent(llm=llm, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="我想 2026/04/17 入住一晚",
            history=[],
            sender_user_name="小王",
        )
    )

    assert reply == "请确认入住日期格式。"
    assert hotel_repository.room_calls == []
    tool_messages = [message for message in llm.invocations[1] if isinstance(message, ToolMessage)]
    assert len(tool_messages) == 1
    assert "YYYY-MM-DD" in tool_messages[0].content


def test_reply_agent_translates_repository_value_error_to_tool_invalid_input():
    hotel_repository = RoomValidationErrorHotelRepository([])
    llm = ToolCallingLLM(
        tool_calls=[
            {
                "name": "query_room_prices",
                "args": {
                    "hotel_name": "凯悦",
                    "checkin_date": "2026-04-17",
                    "checkout_date": "2026-04-18",
                },
                "id": "call_room_repo_validation",
                "type": "tool_call",
            }
        ],
        final_reply="请确认入住和离店日期。",
    )
    agent = ReplyAgent(llm=llm, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="我想查房型",
            history=[],
            sender_user_name="小王",
        )
    )

    assert reply == "请确认入住和离店日期。"
    assert hotel_repository.room_calls == [("凯悦", "2026-04-17", "2026-04-18", True)]
    tool_messages = [message for message in llm.invocations[1] if isinstance(message, ToolMessage)]
    assert len(tool_messages) == 1
    assert '"status": "invalid_input"' in tool_messages[0].content
    assert "离店日期必须晚于入住日期" in tool_messages[0].content


def test_reply_agent_treats_generic_repository_value_error_as_tool_error():
    hotel_repository = RoomBackendValueErrorHotelRepository([])
    llm = ToolCallingLLM(
        tool_calls=[
            {
                "name": "query_room_prices",
                "args": {
                    "hotel_name": "凯悦",
                    "checkin_date": "2026-04-17",
                    "checkout_date": "2026-04-18",
                },
                "id": "call_room_repo_backend_error",
                "type": "tool_call",
            }
        ],
        final_reply="系统稍后再试。",
    )
    agent = ReplyAgent(llm=llm, hotel_repository=hotel_repository)

    reply = asyncio.run(
        agent.generate_reply(
            cid="cid-1",
            sender_user_id="user-1",
            current_message="我想查房型",
            history=[],
            sender_user_name="小王",
        )
    )

    assert reply == "系统稍后再试。"
    assert hotel_repository.room_calls == [("凯悦", "2026-04-17", "2026-04-18", True)]
    tool_messages = [message for message in llm.invocations[1] if isinstance(message, ToolMessage)]
    assert len(tool_messages) == 1
    assert '"status": "error"' in tool_messages[0].content
    assert "房间查询失败" in tool_messages[0].content
