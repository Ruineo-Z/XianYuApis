from storage.hotels import HotelRepository, InvalidRoomQueryError, RoomPriceRecord
import pytest


class FakeResult:
    def __init__(self, data):
        self.data = data


class FakeTableQuery:
    def __init__(self, rows):
        self.rows = rows
        self.filters = {}
        self.limit_value = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, value):
        self.limit_value = value
        return self

    def execute(self):
        data = [
            row
            for row in self.rows
            if all(row.get(key) == value for key, value in self.filters.items())
        ]
        data = sorted(data, key=lambda row: row.get("id", 0))
        if self.limit_value is not None:
            data = data[: self.limit_value]
        return FakeResult(data)


class FakeSupabaseClient:
    def __init__(self, rows):
        self.rows = rows

    def table(self, _name):
        return FakeTableQuery(self.rows)


class FakeMultiTableQuery:
    def __init__(self, rows):
        self.rows = rows
        self.filters = {}
        self.in_filters = {}
        self.orders = []
        self.limit_value = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def in_(self, key, values):
        self.in_filters[key] = list(values)
        return self

    def order(self, key, desc=False):
        self.orders.append((key, desc))
        return self

    def limit(self, value):
        self.limit_value = value
        return self

    def execute(self):
        data = [
            row
            for row in self.rows
            if all(row.get(key) == value for key, value in self.filters.items())
            and all(row.get(key) in values for key, values in self.in_filters.items())
        ]
        for key, desc in reversed(self.orders):
            data = sorted(data, key=lambda row: row.get(key) or 0, reverse=desc)
        if self.limit_value is not None:
            data = data[: self.limit_value]
        return FakeResult(data)


class FakeMultiTableSupabaseClient:
    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        return FakeMultiTableQuery(self.tables.get(name, []))


def test_hotel_repository_lists_enabled_hotels_in_order():
    repo = HotelRepository(
        FakeSupabaseClient(
            [
                {
                    "id": 3,
                    "brand": "hyatt",
                    "hotel_code": "syxrs",
                    "name": "三亚天丽湾凯悦酒店",
                    "entry_url": "https://example.com/1",
                    "enabled": True,
                    "config_json": {},
                },
                {
                    "id": 2,
                    "brand": "hyatt",
                    "hotel_code": "syxgh",
                    "name": "三亚海棠湾君悦酒店",
                    "entry_url": "https://example.com/2",
                    "enabled": False,
                    "config_json": {},
                },
                {
                    "id": 1,
                    "brand": "hyatt",
                    "hotel_code": "syxpy",
                    "name": "三亚海棠湾柏悦酒店",
                    "entry_url": "https://example.com/3",
                    "enabled": True,
                    "config_json": {},
                },
            ]
        )
    )

    hotels = repo.list_hotels()

    assert [hotel.id for hotel in hotels] == [1, 3]
    assert [hotel.name for hotel in hotels] == ["三亚海棠湾柏悦酒店", "三亚天丽湾凯悦酒店"]


def test_hotel_repository_lists_all_enabled_hotels_by_default():
    rows = [
        {
            "id": index,
            "brand": "hyatt",
            "hotel_code": f"hotel-{index}",
            "name": f"酒店{index}",
            "entry_url": f"https://example.com/{index}",
            "enabled": True,
            "config_json": {},
        }
        for index in range(1, 13)
    ]
    repo = HotelRepository(FakeSupabaseClient(rows))

    hotels = repo.list_hotels()

    assert len(hotels) == 12
    assert hotels[0].name == "酒店1"
    assert hotels[-1].name == "酒店12"


def test_hotel_repository_lists_room_prices_with_descriptions():
    repo = HotelRepository(
        FakeMultiTableSupabaseClient(
            {
                "hotels": [
                    {
                        "id": 3,
                        "brand": "hyatt",
                        "hotel_code": "syxrs",
                        "name": "三亚天丽湾凯悦酒店",
                        "entry_url": "https://example.com/1",
                        "enabled": True,
                        "config_json": {},
                    }
                ],
                "price_snapshots": [
                    {
                        "id": 84,
                        "hotel_id": 3,
                        "checkin_date": "2026-04-15",
                        "checkout_date": "2026-04-16",
                        "fetched_at": "2026-04-11T13:35:19+00:00",
                        "status": "available",
                    }
                ],
                "snapshot_room_prices": [
                    {
                        "id": 2,
                        "snapshot_id": 84,
                        "source_room_code": "1VDK",
                        "source_room_name": "豪华海景房（1张大床）",
                        "price": 580,
                        "currency": "CNY",
                    },
                    {
                        "id": 1,
                        "snapshot_id": 84,
                        "source_room_code": "KING",
                        "source_room_name": "园景房（1张大床）",
                        "price": 504,
                        "currency": "CNY",
                    },
                ],
                "hotel_base_room_rules": [
                    {
                        "id": 1,
                        "hotel_id": 3,
                        "source_room_code": "1VDK",
                        "source_room_name": "豪华海景房（1张大床）",
                        "description": "适合偏好海景的情侣入住",
                        "priority": 10,
                        "enabled": True,
                    }
                ],
            }
        )
    )

    rooms = repo.list_room_prices(
        hotel_name="凯悦",
        checkin_date="2026-04-15",
        checkout_date="2026-04-16",
    )

    assert rooms == [
        RoomPriceRecord(
            hotel_id=3,
            hotel_name="三亚天丽湾凯悦酒店",
            room_code="KING",
            room_name="园景房（1张大床）",
            price=504.0,
            currency="CNY",
            description=None,
            snapshot_id=84,
            fetched_at="2026-04-11T13:35:19+00:00",
            nightly_prices=[504.0],
        ),
        RoomPriceRecord(
            hotel_id=3,
            hotel_name="三亚天丽湾凯悦酒店",
            room_code="1VDK",
            room_name="豪华海景房（1张大床）",
            price=580.0,
            currency="CNY",
            description="适合偏好海景的情侣入住",
            snapshot_id=84,
            fetched_at="2026-04-11T13:35:19+00:00",
            nightly_prices=[580.0],
        ),
    ]


def test_hotel_repository_aggregates_multi_night_room_prices_from_single_night_snapshots():
    repo = HotelRepository(
        FakeMultiTableSupabaseClient(
            {
                "hotels": [
                    {
                        "id": 3,
                        "brand": "hyatt",
                        "hotel_code": "syxrs",
                        "name": "三亚天丽湾凯悦酒店",
                        "entry_url": "https://example.com/1",
                        "enabled": True,
                        "config_json": {},
                    }
                ],
                "price_snapshots": [
                    {
                        "id": 84,
                        "hotel_id": 3,
                        "checkin_date": "2026-04-15",
                        "checkout_date": "2026-04-16",
                        "fetched_at": "2026-04-11T13:35:19+00:00",
                        "status": "available",
                    },
                    {
                        "id": 85,
                        "hotel_id": 3,
                        "checkin_date": "2026-04-16",
                        "checkout_date": "2026-04-17",
                        "fetched_at": "2026-04-11T13:36:19+00:00",
                        "status": "available",
                    },
                ],
                "snapshot_room_prices": [
                    {
                        "id": 1,
                        "snapshot_id": 84,
                        "source_room_code": "KING",
                        "source_room_name": "园景房（1张大床）",
                        "price": 504,
                        "currency": "CNY",
                    },
                    {
                        "id": 2,
                        "snapshot_id": 84,
                        "source_room_code": "SEA",
                        "source_room_name": "豪华海景房（1张大床）",
                        "price": 580,
                        "currency": "CNY",
                    },
                    {
                        "id": 3,
                        "snapshot_id": 85,
                        "source_room_code": "KING",
                        "source_room_name": "园景房（1张大床）",
                        "price": 520,
                        "currency": "CNY",
                    },
                ],
                "hotel_base_room_rules": [
                    {
                        "id": 1,
                        "hotel_id": 3,
                        "source_room_code": "KING",
                        "source_room_name": "园景房（1张大床）",
                        "description": "适合预算优先的入住需求",
                        "priority": 10,
                        "enabled": True,
                    }
                ],
            }
        )
    )

    rooms = repo.list_room_prices(
        hotel_name="凯悦",
        checkin_date="2026-04-15",
        checkout_date="2026-04-17",
    )

    assert rooms == [
        RoomPriceRecord(
            hotel_id=3,
            hotel_name="三亚天丽湾凯悦酒店",
            room_code="KING",
            room_name="园景房（1张大床）",
            price=1024.0,
            currency="CNY",
            description="适合预算优先的入住需求",
            snapshot_id=85,
            fetched_at="2026-04-11T13:36:19+00:00",
            night_count=2,
            nightly_prices=[504.0, 520.0],
        ),
    ]


def test_hotel_repository_rejects_empty_stay_ranges():
    repo = HotelRepository(
        FakeMultiTableSupabaseClient(
            {
                "hotels": [
                    {
                        "id": 3,
                        "brand": "hyatt",
                        "hotel_code": "syxrs",
                        "name": "三亚天丽湾凯悦酒店",
                        "entry_url": "https://example.com/1",
                        "enabled": True,
                        "config_json": {},
                    }
                ]
            }
        )
    )

    with pytest.raises(InvalidRoomQueryError, match="离店日期必须晚于入住日期"):
        repo.list_room_prices(
            hotel_name="凯悦",
            checkin_date="2026-04-15",
            checkout_date="2026-04-15",
        )


def test_hotel_repository_rejects_malformed_stay_dates():
    repo = HotelRepository(
        FakeMultiTableSupabaseClient(
            {
                "hotels": [
                    {
                        "id": 3,
                        "brand": "hyatt",
                        "hotel_code": "syxrs",
                        "name": "三亚天丽湾凯悦酒店",
                        "entry_url": "https://example.com/1",
                        "enabled": True,
                        "config_json": {},
                    }
                ]
            }
        )
    )

    with pytest.raises(InvalidRoomQueryError, match="YYYY-MM-DD"):
        repo.list_room_prices(
            hotel_name="凯悦",
            checkin_date="2026/04/15",
            checkout_date="2026-04-16",
        )
