"""HTTP regression tests for strict standard-library request parsing."""

import json

from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application

from app.classes.web.base_api_handler import BaseApiHandler


class ParseHandler(BaseApiHandler):
    def post(self):
        success, data = self.parse_json_body()
        if success:
            self.finish_json(200, {"status": "ok", "data": data})


class ValidateHandler(BaseApiHandler):
    def post(self):
        data = self.load_and_validate(
            {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
                "additionalProperties": False,
            }
        )
        if data is not None:
            self.finish_json(200, {"status": "ok", "data": data})


class TestJsonRequestParsing(AsyncHTTPTestCase):
    def get_app(self):
        return Application([(r"/parse", ParseHandler), (r"/validate", ValidateHandler)])

    def test_rejects_invalid_input(self):
        cases = {
            "empty": b"",
            "truncated": b'{"name":',
            "trailing_comma": b'{"name":"x",}',
            "extra_document": b"{} {}",
            "invalid_utf8": b'{"name":"\xff"}',
            "utf16": '{"name":"x"}'.encode("utf-16"),
            "surrogate_value": b'{"name":"\\ud800"}',
            "surrogate_key": b'{"\\udfff":"x"}',
            "nested_surrogate": b'{"data":[{"name":"\\ud800"}]}',
            "nan": b'{"name":NaN}',
            "infinity": b'{"name":Infinity}',
            "negative_infinity": b'{"name":-Infinity}',
            "float_overflow": b'{"value":1e400}',
            "negative_float_overflow": b'{"value":-1e400}',
            "integer_overflow": b'{"value":' + b"9" * 400 + b"}",
            "depth_limit": b"[" * 129 + b"0" + b"]" * 129,
            "decoder_recursion": b"[" * 1100 + b"0" + b"]" * 1100,
        }
        for path in ["/parse", "/validate"]:
            for case, body in cases.items():
                with self.subTest(path=path, case=case):
                    response = self.fetch(path, method="POST", body=body)
                    self.assertEqual(response.code, 400)
                    self.assertEqual(
                        response.headers["Content-Type"], "application/json"
                    )
                    result = json.loads(response.body)
                    self.assertEqual(result["status"], "error")
                    self.assertEqual(result["error"], "INVALID_JSON")
                    self.assertIsInstance(result["error_data"], str)
                    self.assertTrue(result["error_data"])

    def test_preserves_valid_json_types(self):
        cases = [
            (b"null", None),
            (b"false", False),
            (b"0", 0),
            (b"[]", []),
            (b"{}", {}),
            (b'{"name":"first","name":"second"}', {"name": "second"}),
            (b'{"name":"Caf\\u00e9 \\ud83d\\udc09"}', {"name": "Caf\u00e9 \U0001f409"}),
            (
                b'{"integer":18446744073709551615,"float":1.25,"items":[true,null]}',
                {"integer": 18446744073709551615, "float": 1.25, "items": [True, None]},
            ),
            (b"18446744073709551616", float(18446744073709551616)),
            (b"-9223372036854775808", -9223372036854775808),
        ]
        for body, expected in cases:
            with self.subTest(body=body):
                response = self.fetch("/parse", method="POST", body=body)
                self.assertEqual(response.code, 200)
                result = json.loads(response.body)["data"]
                self.assertEqual(result, expected)
                self.assertIs(type(result), type(expected))

    def test_allows_nesting_at_limit(self):
        body = b"[" * 128 + b"0" + b"]" * 128
        response = self.fetch("/parse", method="POST", body=body)
        self.assertEqual(response.code, 200)
        result = json.loads(response.body)["data"]
        for _ in range(128):
            self.assertEqual(len(result), 1)
            result = result[0]
        self.assertEqual(result, 0)

    def test_schema_validation_still_runs_for_valid_json(self):
        for body in [
            b"null",
            b"false",
            b"0",
            b"[]",
            b"{}",
            b'{"name":12}',
            b'{"name":"x","extra":true}',
        ]:
            with self.subTest(body=body):
                response = self.fetch("/validate", method="POST", body=body)
                self.assertEqual(response.code, 400)
                self.assertEqual(
                    json.loads(response.body)["error"], "INVALID_JSON_SCHEMA"
                )
        response = self.fetch("/validate", method="POST", body=b'{"name":"ok"}')
        self.assertEqual(response.code, 200)
        self.assertEqual(
            json.loads(response.body), {"status": "ok", "data": {"name": "ok"}}
        )
