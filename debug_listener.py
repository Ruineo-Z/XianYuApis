"""
闲鱼消息调试监听器
启动后记录所有收到的 WebSocket 事件，不做回复，用于摸清消息协议结构。

用法:
    uv run python debug_listener.py
"""
import asyncio
import json
import time
import threading
from datetime import datetime

from loguru import logger
import websockets

from goofish_apis import XianyuApis
from utils.goofish_utils import (
    generate_mid,
    generate_device_id,
    trans_cookies,
    decrypt,
    get_session_cookies_str,
    load_env_file,
    get_required_env,
)


class DebugListener:
    # 常见的 objectType 枚举（来自闲鱼协议）
    OBJECT_TYPE_NAMES = {
        40000: "MESSAGE_ADD_OBJECT_TYPE (新消息)",
        1: "会话变更/创建",
        2: "消息已读",
        3: "消息撤回",
        4: "用户上下线",
        5: "会话置顶",
        6: "会话删除",
        10001: "强扰推送",
        10002: "营销消息",
        10003: "系统通知",
    }

    # senderUserType 枚举（推测）
    SENDER_USER_TYPE_NAMES = {
        1: "普通用户",
        2: "系统消息/平台通知",
        3: "机器人/平台消息",
        4: "商家自播/官方",
    }

    def __init__(self, cookies_str):
        self.base_url = "wss://wss-goofish.dingtalk.com/"
        self.cookies = trans_cookies(cookies_str)
        self.myid = self.cookies["unb"]
        self.device_id = generate_device_id(self.myid)
        self.xianyu = XianyuApis(self.cookies, self.device_id)
        self.ws = None
        self._logged_cookie_warning = False

    def _now(self):
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    def _log_separator(self, label):
        logger.info("")
        logger.info("=" * 80)
        logger.info(f"  [{label}] {self._now()}")
        logger.info("=" * 80)

    def _log_field(self, label, value, indent=2):
        prefix = "  " * indent
        if isinstance(value, dict):
            logger.info(f"{prefix}{label}:")
            for k, v in value.items():
                self._log_field(k, v, indent + 1)
        elif isinstance(value, list):
            logger.info(f"{prefix}{label}: [{len(value)} items]")
            for i, item in enumerate(value[:5]):
                self._log_field(f"[{i}]", item, indent + 1)
            if len(value) > 5:
                logger.info(f"{prefix}  ... and {len(value) - 5} more")
        else:
            display = repr(value) if len(str(value)) > 200 else value
            logger.info(f"{prefix}{label}: {display}")

    def _log_raw_message(self, raw_message):
        """打印原始消息体"""
        self._log_separator("原始 WebSocket 消息")
        try:
            parsed = json.loads(raw_message)
            self._log_field("lwp", parsed.get("lwp", "N/A"))
            self._log_field("objectType", parsed.get("objectType", "N/A"))
            self._log_field("data (类型)", type(parsed.get("data")).__name__)

            # data 可能是 bytes、str 或 dict
            raw_data = parsed.get("data")
            if isinstance(raw_data, bytes):
                logger.info("  data 是 bytes，尝试解码...")
                try:
                    decoded = raw_data.decode("utf-8")
                    logger.info(f"  data (utf-8): {decoded[:500]}")
                except Exception as e:
                    logger.info(f"  data 字节解码失败: {e}")

                # 尝试 decrypt
                try:
                    decrypted = decrypt(raw_data.decode("utf-8") if isinstance(raw_data, bytes) else raw_data)
                    logger.info(f"  data (decrypt): {decrypted[:500]}")
                except Exception as e:
                    logger.info(f"  data decrypt 失败: {e}")
            elif isinstance(raw_data, str):
                logger.info(f"  data (str): {raw_data[:500]}")
                try:
                    decrypted = decrypt(raw_data)
                    logger.info(f"  data (decrypt): {decrypted[:500]}")
                except Exception:
                    pass
            elif isinstance(raw_data, dict):
                logger.info("  data (dict):")
                self._log_field("data", raw_data, 2)
        except Exception as e:
            logger.error(f"解析原始消息失败: {e}")
            logger.info(f"原始内容: {raw_message[:500]}")

    def _log_sync_event(self, sync_event):
        """打印 SyncPushPackage 里的单个事件"""
        self._log_separator("SyncPushPackage 事件")

        object_type = sync_event.get("objectType", "N/A")
        type_name = self.OBJECT_TYPE_NAMES.get(object_type, "未知类型")
        logger.info(f"  objectType: {object_type} ({type_name})")

        self._log_field("sync_event 全貌", sync_event, 1)

        # 尝试解析 data
        raw_data = sync_event.get("data")
        if raw_data:
            logger.info("  --- data 深度解析 ---")
            if isinstance(raw_data, bytes):
                try:
                    raw_str = raw_data.decode("utf-8")
                    logger.info(f"  data as utf-8: {raw_str[:300]}")
                except Exception as e:
                    logger.info(f"  decode utf-8 失败: {e}")

                try:
                    decrypted = decrypt(raw_str)
                    logger.info(f"  data decrypted: {decrypted[:500]}")
                    # 尝试解析为 JSON
                    try:
                        parsed_json = json.loads(decrypted)
                        logger.info("  decrypted 是有效 JSON:")
                        self._log_field("decrypted_json", parsed_json, 2)
                    except Exception:
                        pass
                except Exception as e:
                    logger.info(f"  decrypt 失败: {e}")
            elif isinstance(raw_data, str):
                logger.info(f"  data as str: {raw_data[:300]}")
                try:
                    parsed_json = json.loads(raw_data)
                    logger.info("  data 是有效 JSON:")
                    self._log_field("data_json", parsed_json, 2)
                except Exception:
                    pass
                try:
                    decrypted = decrypt(raw_data)
                    logger.info(f"  data decrypted: {decrypted[:500]}")
                    try:
                        parsed_json = json.loads(decrypted)
                        logger.info("  decrypted_json:")
                        self._log_field("decrypted_json", parsed_json, 2)
                    except Exception:
                        pass
                except Exception:
                    pass
            elif isinstance(raw_data, dict):
                logger.info("  data 是 dict:")
                self._log_field("data", raw_data, 2)

                # 尝试提取关键字段
                payload = raw_data
                message_block = payload.get("1")
                if message_block:
                    logger.info("  --- message_block (field 1) ---")
                    self._log_field("message_block", message_block, 2)

                    cid = message_block.get("2")
                    logger.info(f"  cid (field 2): {cid}")

                    # extension 字段
                    if isinstance(message_block, dict):
                        for key in ["10", "extension", "ext"]:
                            if key in message_block:
                                ext = message_block[key]
                                logger.info(f"  --- extension (field {key}) ---")
                                self._log_field("extension", ext, 2)
                                if isinstance(ext, dict):
                                    sender_user_type = ext.get("senderUserType")
                                    type_name = self.SENDER_USER_TYPE_NAMES.get(sender_user_type, "未知")
                                    logger.info(f"  senderUserType: {sender_user_type} ({type_name})")
                                    logger.info(f"  senderUserId: {ext.get('senderUserId')}")
                                    logger.info(f"  reminderTitle (用户昵称): {ext.get('reminderTitle')}")
                                    logger.info(f"  reminderContent (消息内容): {str(ext.get('reminderContent', ''))[:200]}")

    async def init(self, ws):
        if "_m_h5_tk" not in self.xianyu.session.cookies.get_dict():
            raise RuntimeError("Cookie 中缺少 _m_h5_tk，无法获取 token。请确认 .env 里的 XIANYU_COOKIES 是完整登录态。")

        data = self.xianyu.get_token()
        token = data["data"]["accessToken"] if "data" in data and "accessToken" in data["data"] else ""
        if not token:
            logger.error("获取 token 失败，接口返回如下：")
            if isinstance(data, dict):
                logger.error(f"ret: {data.get('ret')}")
                logger.error(f"data keys: {list(data.get('data', {}).keys()) if isinstance(data.get('data'), dict) else type(data.get('data')).__name__}")
                logger.error(f"raw response: {json.dumps(data, ensure_ascii=False, default=str)}")
            else:
                logger.error(f"raw response type: {type(data).__name__}, value: {data}")
            raise RuntimeError("获取 token 失败，无法注册 WebSocket")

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
                "mid": generate_mid(),
            }
        }
        await ws.send(json.dumps(msg))
        logger.info("已发送 /reg 初始化消息")

        current_time = int(time.time() * 1000)
        msg2 = {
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
                    "timestamp": current_time,
                }
            ]
        }
        await ws.send(json.dumps(msg2))
        logger.info("已发送 /r/SyncStatus/ackDiff")

    async def heart_beat(self, ws):
        while True:
            msg = {"lwp": "/!", "headers": {"mid": generate_mid()}}
            await ws.send(json.dumps(msg))
            await asyncio.sleep(15)

    def user_alive(self):
        while True:
            time.sleep(600)
            try:
                self.xianyu.refresh_token()
                logger.info("Token 已刷新")
            except Exception as exc:
                if not self._logged_cookie_warning:
                    logger.warning(f"Token 刷新失败，调试监听器将继续运行: {exc}")
                    self._logged_cookie_warning = True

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

        logger.info("")
        logger.info("=" * 80)
        logger.info("  🔍 闲鱼消息调试监听器已启动")
        logger.info(f"  登录用户 ID: {self.myid}")
        logger.info("  等待接收消息... 请在闲鱼上进行操作触发事件")
        logger.info("=" * 80)

        async with websockets.connect(self.base_url, additional_headers=headers, ping_interval=None) as websocket:
            await self.init(websocket)
            asyncio.create_task(self.heart_beat(websocket))

            async for raw_message in websocket:
                try:
                    message = json.loads(raw_message)
                except Exception as e:
                    logger.warning(f"JSON 解析失败: {e}, 原始内容: {raw_message[:200]}")
                    continue

                # 构造 ACK
                ack = {
                    "code": 200,
                    "headers": {
                        "mid": message.get("headers", {}).get("mid", generate_mid()),
                        "sid": message.get("headers", {}).get("sid", ""),
                    }
                }
                for key in ("app-key", "ua", "dt"):
                    val = message.get("headers", {}).get(key)
                    if val:
                        ack["headers"][key] = val
                await websocket.send(json.dumps(ack))

                # 路由分发
                await self._route_message(message, raw_message)

    async def _route_message(self, message, raw_message):
        """根据 lwp 路由打印日志"""
        lwp = message.get("lwp", "")

        # 1. 普通消息推送
        sync_package = message.get("body", {}).get("syncPushPackage")
        if sync_package:
            data = sync_package.get("data", [])
            if isinstance(data, dict):
                data = [data]
            if isinstance(data, list):
                for sync_event in data:
                    self._log_sync_event(sync_event)
            return

        # 2. 聊天历史响应
        if lwp == "/s/vulcan":
            self._log_separator("聊天历史响应 (lwp=/s/vulcan)")
            body = message.get("body", {})
            self._log_field("body", body, 1)
            return

        # 3. 未知类型
        if lwp:
            self._log_separator(f"其他 lwp 消息: {lwp}")
            self._log_field("message", message, 1)
        else:
            # 可能只有 body 没有 lwp
            self._log_raw_message(raw_message)


if __name__ == "__main__":
    # 只打印 INFO 级别，去掉 DEBUG 太啰嗦
    logger.configure(
        handlers=[
            {"sink": __import__("sys").stderr, "level": "INFO", "format": "<green>{time:HH:mm:ss}</green> | <level>{message}</level>"}
        ]
    )

    load_env_file()
    cookies_str = get_required_env("XIANYU_COOKIES")
    listener = DebugListener(cookies_str)
    asyncio.run(listener.main())
