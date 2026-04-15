from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from loguru import logger
from supabase import Client, create_client

from utils.goofish_utils import get_optional_env


@dataclass
class HotelRecord:
    id: int
    brand: Optional[str]
    hotel_code: Optional[str]
    name: str
    entry_url: Optional[str]
    enabled: bool
    config_json: Optional[Dict[str, Any]] = None


class HotelRepository:
    def __init__(self, client: Client):
        self.client = client

    @classmethod
    def from_env(cls) -> Optional["HotelRepository"]:
        supabase_url = get_optional_env("SUPABASE_URL")
        service_role_key = get_optional_env("SUPABASE_SERVICE_ROLE_KEY")
        if not supabase_url or not service_role_key:
            logger.warning("Supabase env is incomplete, hotel catalog will be disabled.")
            return None

        try:
            client = create_client(supabase_url, service_role_key)
        except Exception as exc:
            logger.warning(f"Failed to initialize Supabase client for hotels, hotel catalog will be disabled: {exc}")
            return None

        return cls(client)

    def list_hotels(self, enabled_only: bool = True, limit: Optional[int] = None) -> List[HotelRecord]:
        query = self.client.table("hotels").select(
            "id,brand,hotel_code,name,entry_url,enabled,config_json"
        )
        if enabled_only:
            query = query.eq("enabled", True)
        query = query.order("id")
        if limit is not None:
            query = query.limit(limit)
        response = query.execute()
        rows = list(getattr(response, "data", []) or [])
        rows.sort(key=lambda row: row.get("id") or 0)
        return [
            HotelRecord(
                id=int(row.get("id") or 0),
                brand=row.get("brand"),
                hotel_code=row.get("hotel_code"),
                name=row.get("name", ""),
                entry_url=row.get("entry_url"),
                enabled=bool(row.get("enabled")),
                config_json=row.get("config_json"),
            )
            for row in rows
            if row.get("name")
        ]
