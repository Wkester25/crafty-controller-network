"""Response compatibility tests independent of the former JSON backend."""

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path
from uuid import UUID

import pytest
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application

from app.classes.helpers.json_helpers import encode_json_response
from app.classes.web.base_api_handler import BaseApiHandler


class ResponseHandler(BaseApiHandler):
    def get(self):
        self.finish_json(201, self.settings["payload"])


class Permission(Enum):
    READ = "read"


@dataclass
class ResponseRecord:
    created: datetime
    permission: Permission
    _private: str = "not exposed"


class TestJsonResponses(AsyncHTTPTestCase):
    def get_app(self):
        return Application([(r"/", ResponseHandler)], payload={})

    def test_response_structure_unicode_and_headers(self):
        payload = {
            "status": "ok",
            "data": {
                "name": "Caf\u00e9 \U0001f409",
                "enabled": True,
                "manager": None,
                "players": 3,
                "load": 0.25,
                "message": 'line one\n"quoted"\\path',
            },
        }
        self._app.settings["payload"] = payload
        response = self.fetch("/")
        assert response.code == 201
        assert response.headers["Content-Type"] == "application/json"
        assert json.loads(response.body) == payload
        assert "Caf\u00e9 \U0001f409".encode("utf-8") in response.body
        assert b'": ' not in response.body
        assert int(response.headers["Content-Length"]) == len(response.body)

    def test_supported_types_through_finish_json(self):
        self._app.settings["payload"] = {
            "data": {
                "naive": datetime(2026, 12, 13, 10, 20, 30),
                "micros": datetime(2026, 12, 13, 10, 20, 30, 123000),
                "utc": datetime(2026, 12, 13, 10, 20, 30, tzinfo=timezone.utc),
                "offset": datetime(
                    2026,
                    12,
                    13,
                    10,
                    20,
                    30,
                    tzinfo=timezone(timedelta(hours=5, minutes=30)),
                ),
                "date": date(2026, 12, 13),
                "time": time(10, 20, 30, 123000),
                "uuid": UUID("3a71b14c-cfe5-4b38-a8ad-5b174b228acb"),
                "tuple": (1, Permission.READ, None),
                "record": ResponseRecord(datetime(2026, 12, 13), Permission.READ),
                "floats": [float("nan"), {"infinite": float("inf")}, -float("inf")],
                "integer_limits": [-(1 << 63), (1 << 64) - 1],
            },
        }
        response = self.fetch("/")
        assert response.code == 201
        assert json.loads(response.body) == {
            "data": {
                "naive": "2026-12-13T10:20:30",
                "micros": "2026-12-13T10:20:30.123000",
                "utc": "2026-12-13T10:20:30+00:00",
                "offset": "2026-12-13T10:20:30+05:30",
                "date": "2026-12-13",
                "time": "10:20:30.123000",
                "uuid": "3a71b14c-cfe5-4b38-a8ad-5b174b228acb",
                "tuple": [1, "read", None],
                "record": {"created": "2026-12-13T00:00:00", "permission": "read"},
                "floats": [None, {"infinite": None}, None],
                "integer_limits": [-9223372036854775808, 18446744073709551615],
            }
        }


@pytest.mark.parametrize(
    "value",
    [
        b"secret",
        Decimal("1.25"),
        Path("private"),
        {1, 2},
        object(),
        {1: "value"},
        1 << 64,
        -(1 << 63) - 1,
        time(10, tzinfo=timezone.utc),
    ],
)
def test_unsupported_response_values_are_not_stringified(value):
    with pytest.raises(TypeError):
        encode_json_response({"data": value})


def test_shared_containers_are_not_cycles_and_input_is_unchanged():
    shared = [datetime(2026, 12, 13), float("inf")]
    payload = {"first": shared, "second": shared}
    assert json.loads(encode_json_response(payload)) == {
        "first": ["2026-12-13T00:00:00", None],
        "second": ["2026-12-13T00:00:00", None],
    }
    assert payload["first"] is payload["second"] is shared
    assert isinstance(shared[0], datetime)
    assert shared[1] == float("inf")


def test_circular_response_is_rejected():
    payload = []
    payload.append(payload)
    with pytest.raises(ValueError, match="Circular"):
        encode_json_response(payload)


def test_lone_surrogate_is_not_sent_as_invalid_utf8():
    with pytest.raises(UnicodeEncodeError):
        encode_json_response({"data": "\ud800"})
