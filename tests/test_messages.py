from storage.messages import MessageRepository


class FakeResult:
    def __init__(self, data):
        self.data = data


class FakeTableQuery:
    def __init__(self, rows):
        self.rows = rows
        self.insert_payload = None
        self.filters = {}
        self.limit_value = None

    def insert(self, payload):
        self.insert_payload = dict(payload)
        return self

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
        if self.insert_payload is not None:
            payload = dict(self.insert_payload)
            payload["created_at"] = payload.get("created_at") or f"2026-04-13T10:00:0{len(self.rows)}+08:00"
            self.rows.append(payload)
            return FakeResult([payload])

        data = [
            row
            for row in self.rows
            if all(row.get(key) == value for key, value in self.filters.items())
        ]
        if self.limit_value is not None:
            data = data[: self.limit_value]
        return FakeResult(data)


class FakeSupabaseClient:
    def __init__(self):
        self.rows = []

    def table(self, _name):
        return FakeTableQuery(self.rows)


def test_message_repository_returns_chronological_history():
    repo = MessageRepository(FakeSupabaseClient())

    repo.insert_message("cid-1", "user-1", "user", "你好", "item-1")
    repo.insert_message("cid-1", "user-1", "assistant", "你好，我在", "item-1")

    history = repo.get_recent_messages("user-1", limit=10)

    assert [message.role for message in history] == ["user", "assistant"]
    assert [message.content for message in history] == ["你好", "你好，我在"]
