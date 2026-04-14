from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from loguru import logger
from supabase import Client, create_client

from utils.goofish_utils import get_optional_env


@dataclass
class MessageRecord:
    cid: str
    sender_user_id: str
    role: str
    content: str
    item_id: Optional[str] = None
    created_at: Optional[str] = None


class MessageRepository:
    def __init__(self, client: Client):
        self.client = client

    @classmethod
    def from_env(cls) -> Optional["MessageRepository"]:
        supabase_url = get_optional_env("SUPABASE_URL")
        service_role_key = get_optional_env("SUPABASE_SERVICE_ROLE_KEY")
        if not supabase_url or not service_role_key:
            logger.warning("Supabase env is incomplete, conversation history will be disabled.")
            return None

        try:
            client = create_client(supabase_url, service_role_key)
        except Exception as exc:
            logger.warning(f"Failed to initialize Supabase client, conversation history will be disabled: {exc}")
            return None

        return cls(client)

    def insert_message(self, cid, sender_user_id, role, content, item_id=None):
        payload = {
            "cid": cid,
            "sender_user_id": sender_user_id,
            "role": role,
            "content": content,
            "item_id": item_id or None,
        }
        self.client.table("messages").insert(payload).execute()

    def get_recent_messages(self, sender_user_id, cid=None, limit=12):
        query = (
            self.client.table("messages")
            .select("cid,sender_user_id,role,content,item_id,created_at")
            .eq("sender_user_id", sender_user_id)
            .order("created_at", desc=True)
            .limit(limit)
        )
        if cid:
            query = query.eq("cid", cid)
        response = query.execute()
        rows = list(getattr(response, "data", []) or [])
        rows.sort(key=lambda row: row.get("created_at") or "")
        return [
            MessageRecord(
                cid=row.get("cid", ""),
                sender_user_id=row.get("sender_user_id", ""),
                role=row.get("role", ""),
                content=row.get("content", ""),
                item_id=row.get("item_id"),
                created_at=row.get("created_at"),
            )
            for row in rows
        ]
