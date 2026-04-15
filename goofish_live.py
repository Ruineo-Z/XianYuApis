import base64
import json
import asyncio
import threading
import time
import sys

from loguru import logger
import websockets
from agent import ReplyAgent
from goofish_apis import XianyuApis
from storage.hotels import HotelRepository
from storage.messages import MessageRepository

from utils.goofish_utils import generate_mid, generate_uuid, trans_cookies, generate_device_id, decrypt, \
    get_session_cookies_str, load_env_file, get_required_env, get_optional_env
from message import Message, make_text, make_image


def configure_logging(level=None, sink=None):
    resolved_level = (level or get_optional_env("LOG_LEVEL", "INFO")).upper()
    logger.remove()
    logger.add(sink or sys.stderr, level=resolved_level)
    return resolved_level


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
        self.hotel_repository = HotelRepository.from_env()
        self.reply_agent = ReplyAgent.from_env(hotel_repository=self.hotel_repository)
        self.history_limit = 12
        self.item_context_cache = {}
        self.cid_item_id_cache = {}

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
            object_type = self._sync_event_object_type(sync_event)
            if object_type != self.MESSAGE_ADD_OBJECT_TYPE:
                continue

            message_fields = self._extract_sync_event_fields(sync_event)
            customer_message = self._parse_customer_message_event(sync_event, message_fields)
            event_summary = self._format_sync_event_summary(sync_event, message_fields)
            if customer_message is None:
                logger.debug(f"sync event ignored: {event_summary}, handled=False")
                continue

            try:
                is_link_preview = customer_message.get("_is_link_preview", False)
                display_name = customer_message["send_user_name"] or customer_message["send_user_id"]
                logger.info(
                    f"[message] received user={display_name}, cid={customer_message['cid']}, "
                    f"item_id={customer_message['item_id'] or '未知'}, "
                    f"text={self._preview_text(customer_message['send_message'])}"
                )

                # 收到商品卡片/链接预览时，缓存商品上下文（无需调 HTTP）
                item_id = customer_message["item_id"]
                item_hint = customer_message.get("item_hint")
                if item_id and item_hint:
                    item_context = {
                        "item_id": item_id,
                        "title": "",
                        "price": "",
                        "main_pic": "",
                        "desc": "",
                        "summary": f"商品ID: {item_id}, 商品信息: {item_hint}",
                    }
                    self.item_context_cache[item_id] = item_context
                    self.cid_item_id_cache[customer_message["cid"]] = item_id
                    logger.info(f"[item_context] cid={customer_message['cid']}, item_id={item_id}, 来源=链接预览, hint={repr(item_hint[:50])}")

                # 链接预览消息(contentType=7)不自动回复，只提取/缓存上下文
                if is_link_preview:
                    continue

                await self._reply_to_customer(
                    websocket,
                    customer_message["cid"],
                    customer_message["send_user_id"],
                    customer_message["send_user_name"],
                    customer_message["send_message"],
                    customer_message["item_id"],
                    item_hint=customer_message.get("item_hint"),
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

    def _decode_sync_event_payload(self, raw_data):
        if raw_data is None:
            return None

        if isinstance(raw_data, dict):
            return raw_data

        if isinstance(raw_data, bytes):
            try:
                raw_data = raw_data.decode("utf-8")
            except Exception:
                raw_data = raw_data.decode("utf-8", errors="ignore")

        if not isinstance(raw_data, str):
            return None

        try:
            return json.loads(raw_data)
        except Exception:
            try:
                return json.loads(decrypt(raw_data))
            except Exception:
                return None

    def _extract_sync_event_fields(self, sync_event):
        if not isinstance(sync_event, dict):
            return None

        object_type = self._sync_event_object_type(sync_event)
        if object_type != self.MESSAGE_ADD_OBJECT_TYPE:
            return None

        payload = self._decode_sync_event_payload(sync_event.get("data"))
        if not isinstance(payload, dict):
            return None

        message_block = payload.get("1")
        if not isinstance(message_block, dict):
            return None

        message_extension = message_block.get("10")
        if not isinstance(message_extension, dict):
            return None

        # contentType 在 message_block["6"]["3"]["4"]
        content_type = None
        try:
            content_type = int(message_block.get("6", {}).get("3", {}).get("4", 0))
        except (TypeError, ValueError):
            pass

        return {
            "object_type": object_type,
            "payload": payload,
            "message_block": message_block,
            "message_extension": message_extension,
            "content_type": content_type,
            "item_card": self._extract_item_card(payload) if content_type == 7 else None,
        }

    def _preview_text(self, value, max_length=80):
        if value is None:
            return "None"

        if not isinstance(value, str):
            value = str(value)

        preview = value.replace("\n", " ").strip()
        if len(preview) > max_length:
            return preview[:max_length] + "..."
        return preview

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

    def _format_sync_event_summary(self, sync_event, message_fields=None):
        object_type = self._sync_event_object_type(sync_event)
        if message_fields is None:
            message_fields = self._extract_sync_event_fields(sync_event)

        if not message_fields:
            return f"objectType={object_type}, data_preview={self._preview_sync_event_data(sync_event)}"

        message_block = message_fields["message_block"]
        message_extension = message_fields["message_extension"]
        cid = message_block.get("2")
        return (
            f"objectType={object_type}, cid={cid}, "
            f"senderUserType={message_extension.get('senderUserType')}, "
            f"reminderType={message_extension.get('reminderType')}, "
            f"senderUserId={message_extension.get('senderUserId')}, "
            f"reminderTitle={self._preview_text(message_extension.get('reminderTitle'))}, "
            f"reminderContent_preview={self._preview_text(message_extension.get('reminderContent'))}"
        )

    def _parse_customer_message_event(self, sync_event, message_fields=None):
        if message_fields is None:
            message_fields = self._extract_sync_event_fields(sync_event)

        if not message_fields:
            return None

        # contentType=7 链接预览消息：提取 item_id 和商品信息，但不走 AI 自动回复
        # contentType=1 文字消息：走完整 AI 回复流程
        content_type = message_fields.get("content_type")
        logger.debug(f"[parse] contentType={content_type}, objectType={message_fields.get('object_type')}")

        message_block = message_fields["message_block"]
        message_extension = message_fields["message_extension"]

        send_user_id = message_extension.get("senderUserId")
        send_message = message_extension.get("reminderContent")
        cid = message_block.get("2")

        # 处理链接预览消息(contentType=7)：提取商品上下文但不自动回复
        if content_type == 7:
            payload = message_fields.get("payload", {})
            field_10 = payload.get("1", {}).get("10", {})
            reminder_url = field_10.get("reminderUrl", "")
            detail_notice = field_10.get("detailNotice", "") or send_message or ""
            # reminderContent 通常是 "[链接]xxx"，去掉前缀
            link_text = detail_notice.strip()
            if link_text.startswith("[链接]"):
                link_text = link_text[4:].strip()
            # 从 URL 提取 item_id
            item_id = None
            if "itemId=" in reminder_url:
                try:
                    item_id = reminder_url.split("itemId=")[1].split("&")[0]
                except Exception:
                    pass
            logger.info(f"[parse] contentType=7 link preview: item_id={item_id}, link_text={repr(link_text[:100])}")
            # 返回特殊标记，由 handle_message 决定是否回复
            return {
                "_is_link_preview": True,
                "send_user_name": message_extension.get("reminderTitle", ""),
                "send_user_id": str(send_user_id) if send_user_id else None,
                "send_message": link_text,
                "cid": str(cid).split("@")[0].strip() if cid else None,
                "item_id": item_id,
                "item_hint": link_text,
            }

        # 非文字消息（商品卡片/合约/位置等）不回复
        if content_type != 1:
            return None

        send_user_id_raw = send_user_id
        send_message_raw = send_message
        logger.debug(
            f"[parse] reminderContent type={type(send_message).__name__}, "
            f"value={repr(send_message)[:200] if send_message else 'None'}, "
            f"reminderType={message_extension.get('reminderType')}"
        )
        if not isinstance(send_user_id_raw, str) or not isinstance(send_message_raw, str) or not isinstance(cid, str):
            return None

        send_user_name = message_extension.get("reminderTitle")
        if self._is_system_message(message_extension, send_user_id_raw):
            return None

        send_user_id = send_user_id_raw.strip()
        send_message = send_message_raw.strip()
        cid = cid.split("@")[0].strip()
        if not send_user_id or not send_message or not cid:
            return None

        return {
            "send_user_name": send_user_name.strip() if isinstance(send_user_name, str) else None,
            "send_user_id": send_user_id,
            "send_message": send_message,
            "cid": cid,
            "item_id": self._extract_item_id(message_fields["payload"]),
        }

    def _coerce_int(self, value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    # 不需要 AI 回复的业务通知类型（基于 bizTag.taskId 判断，更稳定）
    SYSTEM_BIZ_TASK_IDS = {
        "TR3OTCk2QGnv",   # 退款成功_卖家
        # "rLUNwkVpbHN5",   # 神奇鱼塘-蚂蚁森林能量  # 可选，通常不需要回复
    }

    def _is_system_message(self, message_extension, send_user_id=None):
        # 自己的消息不回复
        if isinstance(send_user_id, str) and send_user_id.strip() == self.myid:
            return True

        # senderUserType 为系统级别
        sender_user_type = self._coerce_int(message_extension.get("senderUserType"))
        if sender_user_type in (2, 3):
            return True

        # 通过 bizTag.taskId 判断业务通知（senderUserType=0 也可能是业务卡片）
        biz_tag_raw = message_extension.get("bizTag", "")
        if biz_tag_raw:
            try:
                biz_tag = json.loads(biz_tag_raw) if isinstance(biz_tag_raw, str) else biz_tag_raw
                if isinstance(biz_tag, dict):
                    task_id = biz_tag.get("taskId", "") or biz_tag.get("materialId", "")
                    if task_id in self.SYSTEM_BIZ_TASK_IDS:
                        return True
            except Exception:
                pass

        return False

    def _extract_item_id(self, payload):
        # 优先：从 payload 已知路径查找
        candidate_paths = [
            ("1", "10", "itemId"),
            ("1", "10", "item_id"),
            ("1", "10", "itemID"),
            ("1", "10", "itemid"),
            ("1", "10", "itemInfo", "itemId"),
            ("itemInfo", "itemId"),
            ("sessionInfo", "itemInfo", "itemId"),
            ("sessionInfo", "itemId"),
            ("1", "sessionInfo", "itemInfo", "itemId"),
            ("1", "sessionInfo", "itemId"),
            ("message", "sessionInfo", "itemInfo", "itemId"),
            ("message", "itemInfo", "itemId"),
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

        # 兜底：从 reminderUrl 里解析 itemId
        try:
            message_block = payload.get("1", {})
            extension = message_block.get("10", {})
            reminder_url = extension.get("reminderUrl", "")
            if "itemId=" in reminder_url:
                item_id = reminder_url.split("itemId=")[1].split("&")[0]
                if item_id:
                    return str(item_id)
        except Exception:
            pass

        # 兜底：从消息文本中的商品链接解析 itemId（如 https://www.goofish.com/item/xxx）
        try:
            message_block = payload.get("1", {})
            extension = message_block.get("10", {})
            reminder_content = extension.get("reminderContent", "")
            for segment in str(reminder_content).split():
                if "/item/" in segment:
                    part = segment.split("/item/")[-1]
                    item_id = part.strip("/?&：\u4e00-\u9fff（）()，。！？;：")
                    if item_id and item_id.isdigit() and len(item_id) >= 10:
                        return item_id
        except Exception:
            pass

        return None

    def _extract_item_card(self, payload):
        """从商品卡片消息( contentType=7)中提取 title、price、pic"""
        try:
            message_block = payload.get("1", {})
            ext = message_block.get("10", {})
            item_card = ext.get("itemCard", {})
            if not item_card:
                # 打印 field 10 全貌，帮助诊断数据结构
                logger.info(f"[item_card] field 10 keys={list(ext.keys()) if isinstance(ext, dict) else type(ext)}")
                return None
            item = item_card.get("item", {})
            if not item:
                return None
            title = item.get("title") or item.get("itemTitle") or ""
            price = item.get("price") or item.get("salePrice") or ""
            pic = item.get("mainPic") or item.get("picUrl") or item.get("image") or ""
            if title or price:
                return {
                    "title": str(title).strip() if title else "",
                    "price": str(price).strip() if price else "",
                    "main_pic": str(pic).strip() if pic else "",
                }
        except Exception:
            pass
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

    async def _load_history(self, sender_user_id, cid=None):
        if self.message_repository is None:
            return []
        try:
            return await asyncio.to_thread(
                self.message_repository.get_recent_messages,
                sender_user_id,
                cid=cid,
                limit=self.history_limit + 1,
            )
        except Exception as exc:
            logger.warning(f"读取历史消息失败，已降级只用当前消息: {exc}")
            return []

    def _resolve_item_id(self, cid, item_id):
        if isinstance(item_id, str) and item_id.strip():
            return item_id.strip()
        cached_item_id = self.cid_item_id_cache.get(cid)
        if isinstance(cached_item_id, str) and cached_item_id.strip():
            return cached_item_id.strip()
        return None

    def _find_first_value(self, data, keys):
        if isinstance(data, dict):
            for key in keys:
                value = data.get(key)
                if value not in (None, "", [], {}):
                    return value
            for value in data.values():
                found = self._find_first_value(value, keys)
                if found not in (None, "", [], {}):
                    return found
        elif isinstance(data, list):
            for value in data:
                found = self._find_first_value(value, keys)
                if found not in (None, "", [], {}):
                    return found
        return None

    def _stringify_item_value(self, value):
        if value in (None, "", [], {}):
            return ""
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, (int, float, bool)):
            return str(value)
        try:
            return json.dumps(value, ensure_ascii=False)
        except Exception:
            return str(value)

    def _build_item_context(self, item_info, item_id):
        if not isinstance(item_info, dict):
            return {
                "item_id": item_id,
                "summary": f"商品ID: {item_id}",
            }

        title = self._stringify_item_value(self._find_first_value(item_info, ("title", "itemTitle", "name")))
        price = self._stringify_item_value(
            self._find_first_value(item_info, ("currentPrice", "salePrice", "price", "origPrice", "originalPrice", "priceInCent"))
        )
        desc = self._stringify_item_value(self._find_first_value(item_info, ("desc", "description", "detail", "content")))
        main_pic = self._stringify_item_value(
            self._find_first_value(item_info, ("mainPic", "mainImage", "picUrl", "imageUrl", "image"))
        )

        summary_lines = [f"商品ID: {item_id}"]
        if title:
            summary_lines.append(f"标题: {title}")
        if price:
            summary_lines.append(f"价格: {price}")
        if desc:
            summary_lines.append(f"描述: {desc}")
        if main_pic:
            summary_lines.append(f"主图: {main_pic}")

        return {
            "item_id": item_id,
            "title": title or None,
            "price": price or None,
            "desc": desc or None,
            "main_pic": main_pic or None,
            "summary": "\n".join(summary_lines),
        }

    async def _load_item_context(self, cid, item_id, allow_http_lookup=False):
        resolved_item_id = self._resolve_item_id(cid, item_id)
        if not resolved_item_id:
            logger.info(f"[item_context] cid={cid}, item_id=未解析到，跳过商品上下文")
            return None

        cached_context = self.item_context_cache.get(resolved_item_id)
        if cached_context is not None:
            self.cid_item_id_cache[cid] = resolved_item_id
            logger.info(f"[item_context] cid={cid}, item_id={resolved_item_id}, 来源=缓存, title={cached_context.get('title', 'N/A')}")
            return cached_context

        if not allow_http_lookup:
            logger.debug(f"[item_context] cid={cid}, item_id={resolved_item_id}, 默认禁用HTTP查询，跳过商品详情拉取")
            return None

        logger.info(f"[item_context] cid={cid}, item_id={resolved_item_id}, 来源=HTTP查询")
        item_info = None
        for attempt in range(2):
            try:
                item_info = await asyncio.to_thread(self.xianyu.get_item_info, resolved_item_id)
            except Exception as exc:
                logger.warning(f"读取商品详情失败，已降级继续运行: {exc}")
                return None

            # 检查是否被限流，如果是则重试一次
            if isinstance(item_info, dict):
                ret = item_info.get("ret", [])
                ret_str = json.dumps(ret, ensure_ascii=False)
                if "RGV587_ERROR" in ret_str or "FAIL_SYS_USER_VALIDATE" in ret_str:
                    if attempt == 0:
                        logger.info(f"[item_context] cid={cid}, item_id={resolved_item_id}, 限流重试中...")
                        await asyncio.sleep(2)
                        continue
            break

        logger.debug(f"[item_context] 原始响应: {json.dumps(item_info, ensure_ascii=False)[:500]}")
        item_context = self._build_item_context(item_info, resolved_item_id)
        if item_context:
            self.item_context_cache[resolved_item_id] = item_context
            self.cid_item_id_cache[cid] = resolved_item_id
            logger.info(f"[item_context] cid={cid}, item_id={resolved_item_id}, HTTP成功, title={item_context.get('title', 'N/A')}")
        return item_context

    async def _reply_to_customer(self, websocket, cid, sender_user_id, sender_user_name, send_message, item_id, item_hint=None):
        user_saved = await self._store_message(cid, sender_user_id, "user", send_message, item_id)
        item_context = await self._load_item_context(cid, item_id, allow_http_lookup=False)
        # 当 item_context 为空但有 item_hint 时，用 hint 构建兜底上下文
        if item_context is None and item_hint:
            item_hint_clean = item_hint.strip()
            if item_hint_clean.startswith("[链接]"):
                item_hint_clean = item_hint_clean[4:]
            item_context = {
                "item_id": item_id or "",
                "title": "",
                "price": "",
                "main_pic": "",
                "desc": "",
                "summary": f"商品ID: {item_id}, 商品信息: {item_hint_clean}" if item_id else f"商品信息: {item_hint_clean}",
            }
        history = await self._load_history(sender_user_id, cid=cid)
        prior_history = history[:-1] if user_saved and history else history

        logger.info(
            f"[llm] start cid={cid}, user={sender_user_name or sender_user_id}, "
            f"item_id={item_id or '未知'}, text={self._preview_text(send_message)}"
        )
        reply = await self.reply_agent.generate_reply(
            cid=cid,
            sender_user_id=sender_user_id,
            current_message=send_message,
            history=prior_history,
            sender_user_name=sender_user_name,
            item_id=item_id,
            item_context=item_context,
        )
        logger.info(f"[llm] output cid={cid}, text={self._preview_text(reply)}")

        await self.send_msg(websocket, cid, sender_user_id, make_text(reply))
        await self._store_message(cid, sender_user_id, "assistant", reply, item_id)


if __name__ == '__main__':
    load_env_file()
    configure_logging()
    cookies_str = get_required_env("XIANYU_COOKIES")
    xianyuLive = XianyuLive(cookies_str)

    # 1 获取全部聊天记录
    # cid = '47812870000'
    # all_messages = asyncio.run(xianyuLive.list_all_conversations(cid))
    # for message in all_messages:
    #     print(message)

    # 2 常驻进程 用于接收消息和自动回复
    asyncio.run(xianyuLive.main())
