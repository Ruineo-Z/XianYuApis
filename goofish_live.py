import base64
import json
import asyncio
import threading
import time

from loguru import logger
import websockets
from agent import ReplyAgent
from goofish_apis import XianyuApis
from storage.messages import MessageRepository

from utils.goofish_utils import generate_mid, generate_uuid, trans_cookies, generate_device_id, decrypt, \
    get_session_cookies_str, load_env_file, get_required_env
from message import Message, make_text, make_image


class XianyuLive:
    # 40000 是闲鱼同步推送里的“新消息”事件，其它常见值多为已读、撤回、会话变更等。
    MESSAGE_ADD_OBJECT_TYPE = 40000

    def __init__(self, cookies_str):
        self.base_url = 'wss://wss-goofish.dingtalk.com/'
        self.cookies_str = cookies_str
        self.cookies = trans_cookies(cookies_str)
        self.myid = self.cookies['unb']
        self.device_id = generate_device_id(self.myid)
        self.xianyu = XianyuApis(self.cookies, self.device_id)
        self.ws = None
        self.message_repository = MessageRepository.from_env()
        self.reply_agent = ReplyAgent.from_env()
        self.history_limit = 12

    async def list_all_conversations(self, cid):
        headers = {
            "Cookie": get_session_cookies_str(self.xianyu.session),
            "Host": "wss-goofish.dingtalk.com",
            "Connection": "Upgrade",
            "Pragma": "no-cache",
            "Cache-Control": "no-cache",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
            "Origin": "https://www.goofish.com",
            "Accept-Encoding": "gzip, deflate, br, zstd",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        async with websockets.connect(self.base_url, additional_headers=headers) as websocket:
            asyncio.create_task(self.init(websocket))
            send_mid = generate_mid()
            msg = {
                "lwp": "/r/MessageManager/listUserMessages",
                "headers": {
                    "mid": send_mid
                },
                "body": [
                    f"{cid}@goofish",
                    False,
                    9007199254740991,
                    20,
                    False
                ]
            }
            user_message_models = []
            async for message in websocket:
                try:
                    message = json.loads(message)
                    ack = {
                        "code": 200,
                        "headers": {
                            "mid": message["headers"]["mid"] if "mid" in message["headers"] else generate_mid(),
                            "sid": message["headers"]["sid"] if "sid" in message["headers"] else '',
                        }
                    }
                    if 'app-key' in message["headers"]:
                        ack["headers"]["app-key"] = message["headers"]["app-key"]
                    if 'ua' in message["headers"]:
                        ack["headers"]["ua"] = message["headers"]["ua"]
                    if 'dt' in message["headers"]:
                        ack["headers"]["dt"] = message["headers"]["dt"]
                    await websocket.send(json.dumps(ack))
                except Exception as e:
                    pass
                try:
                    if 'lwp' in message and message['lwp'] == "/s/vulcan":
                        await websocket.send(json.dumps(msg))
                    recv_mid = message["headers"]["mid"] if "mid" in message["headers"] else ''
                    if recv_mid == send_mid:
                        logger.info(f"user history message: {message}")
                        has_more = message["body"]["hasMore"] == 1
                        next_cursor = message["body"]["nextCursor"]
                        for user_message in message["body"]["userMessageModels"]:
                            send_user_name = user_message["message"]["extension"]["reminderTitle"]
                            send_user_id = user_message["message"]["extension"]["senderUserId"]
                            send_message_base64 = user_message["message"]["content"]["custom"]["data"]
                            send_message_json = json.loads(base64.b64decode(send_message_base64).decode('utf-8'))
                            user_message_models.insert(0, {
                                "send_user_id": send_user_id,
                                "send_user_name": send_user_name,
                                "message": send_message_json
                            })
                        if has_more:
                            logger.info(f"has more history messages, next cursor: {next_cursor}")
                            send_mid = generate_mid()
                            msg["headers"]["mid"] = send_mid
                            msg["body"][2] = next_cursor
                            await websocket.send(json.dumps(msg))
                        else:
                            return user_message_models
                except Exception as e:
                    return user_message_models

    async def create_chat(self, ws, toid, item_id='891198795482'):
        msg = {
            "lwp": "/r/SingleChatConversation/create",
            "headers": {
                "mid": generate_mid()
            },
            "body": [
                {
                    "pairFirst": f"{toid}@goofish",
                    "pairSecond": f"{self.myid}@goofish",
                    "bizType": "1",
                    "extension": {
                        "itemId": item_id
                    },
                    "ctx": {
                        "appVersion": "1.0",
                        "platform": "web"
                    }
                }
            ]
        }
        await ws.send(json.dumps(msg))

    async def send_msg(self, ws, cid, toid, message: Message):
        msg_type = message["type"]
        msg = {
            "lwp": "/r/MessageSend/sendByReceiverScope",
            "headers": {
                "mid": generate_mid()
            },
            "body": [
                {
                    "uuid": generate_uuid(),
                    "cid": f"{cid}@goofish",
                    "conversationType": 1,
                    "content": {
                        "contentType": 101,
                        "custom": {
                            "type": None,
                            "data": None
                        }
                    },
                    "redPointPolicy": 0,
                    "extension": {
                        "extJson": "{}"
                    },
                    "ctx": {
                        "appVersion": "1.0",
                        "platform": "web"
                    },
                    "mtags": {},
                    "msgReadStatusSetting": 1
                },
                {
                    "actualReceivers": [
                        f"{toid}@goofish",
                        f"{self.myid}@goofish"
                    ]
                }
            ]
        }
        if msg_type == "text":
            payload = {
                "contentType": 1,
                "text": {
                    "text": message["text"]
                }
            }
            text_base64 = str(base64.b64encode(json.dumps(payload).encode('utf-8')), 'utf-8')
            msg["body"][0]["content"]["custom"]["type"] = 1
            msg["body"][0]["content"]["custom"]["data"] = text_base64
        elif msg_type == "image":
            payload = {
                "contentType": 2,
                "image": {
                    "pics": [
                        {
                            "type": 0,
                            "url": message["image_url"],
                            "width": message["width"],
                            "height": message["height"]
                        }
                    ]
                }
            }
            image_base64 = str(base64.b64encode(json.dumps(payload).encode('utf-8')), 'utf-8')
            msg["body"][0]["content"]["custom"]["type"] = 2
            msg["body"][0]["content"]["custom"]["data"] = image_base64
        elif msg_type == "audio":
            # TODO: handle audio message
            logger.error(f"不支持的消息类型: {msg_type}")
            return
        else:
            logger.error(f"不支持的消息类型: {msg_type}")
            return
        await ws.send(json.dumps(msg))

    async def init(self, ws):
        data = self.xianyu.get_token()
        token = data['data']['accessToken'] if 'data' in data and 'accessToken' in data['data'] else ''
        if not token:
            logger.error('获取token失败')
            exit(0)
        msg = {
            "lwp": "/reg",
            "headers": {
                "cache-header": "app-key token ua wv",
                "app-key": "444e9908a51d1cb236a27862abc769c9",
                "token": token,
                "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36 DingTalk(2.1.5) OS(Windows/10) Browser(Chrome/133.0.0.0) DingWeb/2.1.5 IMPaaS DingWeb/2.1.5",
                "dt": "j",
                "wv": "im:3,au:3,sy:6",
                "sync": "0,0;0;0;",
                "did": self.device_id,
                "mid": generate_mid()
            }
        }
        await ws.send(json.dumps(msg))
        current_time = int(time.time() * 1000)
        msg = {
            "lwp": "/r/SyncStatus/ackDiff",
            "headers": {"mid": generate_mid()},
            "body": [
                {
                    "pipeline": "sync",
                    "tooLong2Tag": "PNM,1",
                    "channel": "sync",
                    "topic": "sync",
                    "highPts": 0,
                    "pts": current_time * 1000,
                    "seq": 0,
                    "timestamp": current_time
                }
            ]
        }
        await ws.send(json.dumps(msg))
        logger.info('init')

    async def heart_beat(self, ws):
        while True:
            msg = {
                "lwp": "/!",
                "headers": {
                    "mid": generate_mid()
                 }
            }
            await ws.send(json.dumps(msg))
            await asyncio.sleep(15)

    def user_alive(self):
        while True:
            time.sleep(600)
            self.xianyu.refresh_token()

    async def main(self):
        headers = {
            "Cookie": get_session_cookies_str(self.xianyu.session),
            "Host": "wss-goofish.dingtalk.com",
            "Connection": "Upgrade",
            "Pragma": "no-cache",
            "Cache-Control": "no-cache",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
            "Origin": "https://www.goofish.com",
            "Accept-Encoding": "gzip, deflate, br, zstd",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        threading.Thread(target=self.user_alive, daemon=True).start()
        async with websockets.connect(self.base_url, additional_headers=headers) as websocket:
            asyncio.create_task(self.init(websocket))
            asyncio.create_task(self.heart_beat(websocket))
            async for message in websocket:
                # logger.info(f"message: {message}")
                message = json.loads(message)
                ack = {
                    "code": 200,
                    "headers": {
                        "mid": message["headers"]["mid"] if "mid" in message["headers"] else generate_mid(),
                        "sid": message["headers"]["sid"] if "sid" in message["headers"] else '',
                    }
                }
                if 'app-key' in message["headers"]:
                    ack["headers"]["app-key"] = message["headers"]["app-key"]
                if 'ua' in message["headers"]:
                    ack["headers"]["ua"] = message["headers"]["ua"]
                if 'dt' in message["headers"]:
                    ack["headers"]["dt"] = message["headers"]["dt"]
                await websocket.send(json.dumps(ack))

                await self.handle_message(message, websocket)

    async def handle_message(self, message, websocket):
        sync_events = (
            message.get("body", {})
            .get("syncPushPackage", {})
            .get("data", [])
        )
        if isinstance(sync_events, dict):
            sync_events = [sync_events]
        if not isinstance(sync_events, list):
            return

        for sync_event in sync_events:
            customer_message = self._parse_customer_message_event(sync_event)
            if customer_message is None:
                continue

            try:
                object_type = self._sync_event_object_type(sync_event)
                data_preview = self._preview_sync_event_data(sync_event)
                display_name = customer_message["send_user_name"] or customer_message["send_user_id"]
                logger.info(
                    f"sync event handled: objectType={object_type}, cid={customer_message['cid']}, "
                    f"sender={customer_message['send_user_id']}, handled=True, data_preview={data_preview}"
                )
                logger.info(
                    f"user: {display_name}, 发送给我的信息 message: {customer_message['send_message']}"
                )
                await self._reply_to_customer(
                    websocket,
                    customer_message["cid"],
                    customer_message["send_user_id"],
                    customer_message["send_user_name"],
                    customer_message["send_message"],
                    customer_message["item_id"],
                )
            except Exception:
                logger.exception("处理闲鱼消息失败")

    def _sync_event_object_type(self, sync_event):
        if not isinstance(sync_event, dict):
            return None

        try:
            return int(sync_event.get("objectType"))
        except (TypeError, ValueError):
            return None

    def _preview_sync_event_data(self, sync_event, max_length=160):
        if not isinstance(sync_event, dict):
            return "None"

        raw_data = sync_event.get("data")
        if raw_data is None:
            return "None"

        if isinstance(raw_data, bytes):
            try:
                preview = raw_data.decode("utf-8", errors="replace")
            except Exception:
                preview = repr(raw_data)
        elif isinstance(raw_data, (dict, list, tuple)):
            try:
                preview = json.dumps(raw_data, ensure_ascii=False)
            except Exception:
                preview = str(raw_data)
        else:
            preview = str(raw_data)

        preview = preview.replace("\n", " ").strip()
        if len(preview) > max_length:
            return preview[:max_length] + "..."
        return preview

    def _parse_customer_message_event(self, sync_event):
        if not isinstance(sync_event, dict):
            return None

        try:
            object_type = int(sync_event.get("objectType"))
        except (TypeError, ValueError):
            return None
        if object_type != self.MESSAGE_ADD_OBJECT_TYPE:
            return None

        raw_data = sync_event.get("data")
        if raw_data is None:
            return None

        payload = None
        if isinstance(raw_data, dict):
            payload = raw_data
        else:
            try:
                payload = json.loads(raw_data)
            except Exception:
                try:
                    payload = json.loads(decrypt(raw_data))
                except Exception:
                    return None

        if not isinstance(payload, dict):
            return None

        message_block = payload.get("1")
        if not isinstance(message_block, dict):
            return None

        message_extension = message_block.get("10")
        if not isinstance(message_extension, dict):
            return None

        send_user_id = message_extension.get("senderUserId")
        send_message = message_extension.get("reminderContent")
        cid = message_block.get("2")
        if not isinstance(send_user_id, str) or not isinstance(send_message, str) or not isinstance(cid, str):
            return None

        send_user_name = message_extension.get("reminderTitle")
        if self._is_system_message(message_extension, send_message):
            return None

        send_user_id = send_user_id.strip()
        send_message = send_message.strip()
        cid = cid.split("@")[0].strip()
        if not send_user_id or not send_message or not cid:
            return None

        return {
            "send_user_name": send_user_name.strip() if isinstance(send_user_name, str) else None,
            "send_user_id": send_user_id,
            "send_message": send_message,
            "cid": cid,
            "item_id": self._extract_item_id(payload),
        }

    def _coerce_int(self, value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _is_system_message(self, message_extension, send_message):
        sender_user_type = self._coerce_int(message_extension.get("senderUserType"))
        if sender_user_type == 2:
            return True

        normalized_message = (send_message or "").strip()
        if normalized_message.startswith("[") and normalized_message.endswith("]"):
            inner_message = normalized_message[1:-1].strip()
            if any(keyword in inner_message for keyword in ("设置", "系统", "提示", "回复")):
                return True

        return False

    def _extract_item_id(self, payload):
        candidate_paths = [
            ("1", "10", "itemId"),
            ("1", "10", "item_id"),
            ("1", "10", "itemID"),
            ("1", "10", "itemid"),
            ("1", "10", "itemInfo", "itemId"),
        ]
        for path in candidate_paths:
            current = payload
            for key in path:
                if not isinstance(current, dict) or key not in current:
                    current = None
                    break
                current = current[key]
            if current not in (None, ""):
                return str(current)
        return None

    async def _store_message(self, cid, sender_user_id, role, content, item_id):
        if self.message_repository is None:
            return False
        try:
            await asyncio.to_thread(
                self.message_repository.insert_message,
                cid,
                sender_user_id,
                role,
                content,
                item_id,
            )
            return True
        except Exception as exc:
            logger.warning(f"保存消息失败，已降级继续运行: {exc}")
            return False

    async def _load_history(self, sender_user_id):
        if self.message_repository is None:
            return []
        try:
            return await asyncio.to_thread(
                self.message_repository.get_recent_messages,
                sender_user_id,
                self.history_limit + 1,
            )
        except Exception as exc:
            logger.warning(f"读取历史消息失败，已降级只用当前消息: {exc}")
            return []

    async def _reply_to_customer(self, websocket, cid, sender_user_id, sender_user_name, send_message, item_id):
        user_saved = await self._store_message(cid, sender_user_id, "user", send_message, item_id)
        history = await self._load_history(sender_user_id)
        prior_history = history[:-1] if user_saved and history else history

        reply = await self.reply_agent.generate_reply(
            cid=cid,
            sender_user_id=sender_user_id,
            current_message=send_message,
            history=prior_history,
            sender_user_name=sender_user_name,
            item_id=item_id,
        )

        await self.send_msg(websocket, cid, sender_user_id, make_text(reply))
        await self._store_message(cid, sender_user_id, "assistant", reply, item_id)


if __name__ == '__main__':
    load_env_file()
    cookies_str = get_required_env("XIANYU_COOKIES")
    xianyuLive = XianyuLive(cookies_str)

    # 1 获取全部聊天记录
    # cid = '47812870000'
    # all_messages = asyncio.run(xianyuLive.list_all_conversations(cid))
    # for message in all_messages:
    #     print(message)

    # 2 常驻进程 用于接收消息和自动回复
    asyncio.run(xianyuLive.main())
