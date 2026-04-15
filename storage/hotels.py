from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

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


@dataclass
class RoomPriceRecord:
    hotel_id: int
    hotel_name: str
    room_code: Optional[str]
    room_name: str
    price: float
    currency: Optional[str]
    description: Optional[str]
    snapshot_id: int
    fetched_at: Optional[str]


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

    def find_hotels(
        self,
        hotel_name: Optional[str] = None,
        enabled_only: bool = True,
        limit: Optional[int] = None,
    ) -> List[HotelRecord]:
        hotels = self.list_hotels(enabled_only=enabled_only, limit=None)
        normalized = (hotel_name or "").strip().lower()
        if normalized:
            hotels = [
                hotel
                for hotel in hotels
                if normalized in (hotel.name or "").lower()
                or normalized in (hotel.hotel_code or "").lower()
                or normalized in (hotel.brand or "").lower()
            ]
        if limit is not None:
            hotels = hotels[:limit]
        return hotels

    def list_room_prices(
        self,
        hotel_name: Optional[str],
        checkin_date: str,
        checkout_date: str,
        enabled_only: bool = True,
    ) -> List[RoomPriceRecord]:
        hotels = self.find_hotels(hotel_name=hotel_name, enabled_only=enabled_only)
        if not hotels:
            return []

        hotels_by_id = {hotel.id: hotel for hotel in hotels}
        hotel_ids = list(hotels_by_id.keys())

        snapshot_rows = list(
            getattr(
                self.client.table("price_snapshots")
                .select("id,hotel_id,checkin_date,checkout_date,fetched_at,status")
                .in_("hotel_id", hotel_ids)
                .eq("checkin_date", checkin_date)
                .eq("checkout_date", checkout_date)
                .eq("status", "available")
                .order("hotel_id")
                .order("id", desc=True)
                .execute(),
                "data",
                [],
            )
            or []
        )
        if not snapshot_rows:
            return []

        latest_snapshots: Dict[int, Dict[str, Any]] = {}
        for row in snapshot_rows:
            hotel_id = int(row.get("hotel_id") or 0)
            existing = latest_snapshots.get(hotel_id)
            if existing is None:
                latest_snapshots[hotel_id] = row
                continue
            if (row.get("fetched_at") or "", row.get("id") or 0) > (
                existing.get("fetched_at") or "",
                existing.get("id") or 0,
            ):
                latest_snapshots[hotel_id] = row

        snapshot_ids = [int(row.get("id") or 0) for row in latest_snapshots.values() if row.get("id")]
        if not snapshot_ids:
            return []

        room_rows = list(
            getattr(
                self.client.table("snapshot_room_prices")
                .select("id,snapshot_id,source_room_code,source_room_name,price,currency")
                .in_("snapshot_id", snapshot_ids)
                .order("price")
                .order("id")
                .execute(),
                "data",
                [],
            )
            or []
        )
        if not room_rows:
            return []

        descriptions = self._load_room_descriptions(hotel_ids)
        snapshot_to_hotel: Dict[int, Tuple[int, Optional[str]]] = {
            int(snapshot.get("id") or 0): (
                int(snapshot.get("hotel_id") or 0),
                snapshot.get("fetched_at"),
            )
            for snapshot in latest_snapshots.values()
            if snapshot.get("id")
        }

        results: List[RoomPriceRecord] = []
        for row in room_rows:
            snapshot_id = int(row.get("snapshot_id") or 0)
            hotel_id, fetched_at = snapshot_to_hotel.get(snapshot_id, (0, None))
            hotel = hotels_by_id.get(hotel_id)
            room_name = row.get("source_room_name") or ""
            if hotel is None or not room_name:
                continue
            room_code = row.get("source_room_code")
            description = descriptions.get((hotel_id, room_code))
            results.append(
                RoomPriceRecord(
                    hotel_id=hotel_id,
                    hotel_name=hotel.name,
                    room_code=room_code,
                    room_name=room_name,
                    price=float(row.get("price") or 0),
                    currency=row.get("currency"),
                    description=description,
                    snapshot_id=snapshot_id,
                    fetched_at=fetched_at,
                )
            )

        results.sort(key=lambda room: (room.hotel_id, room.price, room.room_name))
        return results

    def _load_room_descriptions(self, hotel_ids: List[int]) -> Dict[Tuple[int, Optional[str]], Optional[str]]:
        if not hotel_ids:
            return {}

        rows = list(
            getattr(
                self.client.table("hotel_base_room_rules")
                .select("hotel_id,source_room_code,description,priority,enabled")
                .in_("hotel_id", hotel_ids)
                .eq("enabled", True)
                .order("priority")
                .order("id")
                .execute(),
                "data",
                [],
            )
            or []
        )

        descriptions: Dict[Tuple[int, Optional[str]], Optional[str]] = {}
        for row in rows:
            key = (int(row.get("hotel_id") or 0), row.get("source_room_code"))
            if key not in descriptions:
                descriptions[key] = row.get("description")
        return descriptions
