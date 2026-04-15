from storage.hotels import HotelRepository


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
