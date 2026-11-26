"""Tests for the Qianwen Token Plan inference client (P2 Task 6).

All network is mocked. The endpoint gotchas below were measured against the live
service and are encoded here so a refactor cannot silently reintroduce them:

  * reasoning_effort="off" -> HTTP 400. Use enable_thinking=false or "none".
  * role="developer" -> HTTP 400. Only system/user/assistant are accepted.
  * max_tokens is SHARED between thinking and the answer, so structured output
    needs a generous budget (8192 was verified sufficient).
"""
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _ok_payload(content="{}", model="deepseek-v4.1-flash-1017"):
    return {
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 20},
    }


class RequestShapeTest(unittest.TestCase):
    def _capture(self, **kwargs):
        from core import qianwen_client

        seen = {}

        def fake_urlopen(req, timeout=None):
            seen["url"] = req.full_url
            seen["headers"] = dict(req.header_items())
            seen["body"] = json.loads(req.data.decode("utf-8"))
            seen["timeout"] = timeout
            return _FakeResponse(_ok_payload())

        with patch.object(qianwen_client.urllib.request, "urlopen", side_effect=fake_urlopen), \
             patch.object(qianwen_client, "load_api_key", return_value="test-key"):
            qianwen_client.complete([{"role": "user", "content": "hi"}], **kwargs)
        return seen

    def test_thinking_flag_is_top_level(self):
        seen = self._capture()
        self.assertIn("enable_thinking", seen["body"])
        self.assertIs(seen["body"]["enable_thinking"], True)

    def test_reasoning_effort_passed_through(self):
        seen = self._capture(reasoning_effort="high")
        self.assertEqual(seen["body"]["reasoning_effort"], "high")

    def test_off_effort_is_never_sent(self):
        """The endpoint rejects 'off' with 400; it must be translated."""
        seen = self._capture(reasoning_effort="off")
        self.assertNotEqual(seen["body"].get("reasoning_effort"), "off")
        self.assertIs(seen["body"]["enable_thinking"], False)

    def test_developer_role_is_never_sent(self):
        from core import qianwen_client

        seen = {}

        def fake_urlopen(req, timeout=None):
            seen["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResponse(_ok_payload())

        with patch.object(qianwen_client.urllib.request, "urlopen", side_effect=fake_urlopen), \
             patch.object(qianwen_client, "load_api_key", return_value="k"):
            qianwen_client.complete([{"role": "developer", "content": "sys"}])
        roles = {m["role"] for m in seen["body"]["messages"]}
        self.assertNotIn("developer", roles)
        self.assertTrue(roles <= {"system", "user", "assistant"})

    def test_max_tokens_defaults_generous(self):
        seen = self._capture()
        self.assertGreaterEqual(seen["body"]["max_tokens"], 8192)

    def test_model_defaults_to_verified_route(self):
        seen = self._capture()
        self.assertEqual(seen["body"]["model"], "deepseek-v4.1-flash-1017")

    def test_endpoint_url(self):
        seen = self._capture()
        self.assertIn("token-plan.maas.qianwenaiapi.com", seen["url"])
        self.assertTrue(seen["url"].endswith("/chat/completions"))

    def test_bearer_auth_header(self):
        seen = self._capture()
        auth = {k.lower(): v for k, v in seen["headers"].items()}.get("authorization")
        self.assertEqual(auth, "Bearer test-key")


class KeyHandlingTest(unittest.TestCase):
    def test_key_read_from_credentials_file(self):
        import tempfile

        from core import qianwen_client

        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
            f.write("refs:\n  DASHSCOPE_API_KEY: 'abc123'\n")
            path = f.name
        try:
            self.assertEqual(qianwen_client.load_api_key(path=path), "abc123")
        finally:
            os.remove(path)

    def test_missing_key_raises_typed_error(self):
        import tempfile

        from core import qianwen_client

        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
            f.write("refs: {}\n")
            path = f.name
        try:
            with self.assertRaises(qianwen_client.QianwenError):
                qianwen_client.load_api_key(path=path)
        finally:
            os.remove(path)

    def test_key_never_appears_in_error_text(self):
        from core import qianwen_client

        def boom(req, timeout=None):
            raise OSError("connection refused")

        with patch.object(qianwen_client.urllib.request, "urlopen", side_effect=boom), \
             patch.object(qianwen_client, "load_api_key", return_value="super-secret-key"):
            try:
                qianwen_client.complete([{"role": "user", "content": "x"}])
            except qianwen_client.QianwenError as e:
                self.assertNotIn("super-secret-key", str(e))
            else:
                self.fail("expected QianwenError")


class ResponseHandlingTest(unittest.TestCase):
    def test_returns_content_and_raw(self):
        from core import qianwen_client

        payload = _ok_payload('{"a":1}')
        with patch.object(qianwen_client.urllib.request, "urlopen",
                          return_value=_FakeResponse(payload)), \
             patch.object(qianwen_client, "load_api_key", return_value="k"):
            out = qianwen_client.complete([{"role": "user", "content": "x"}])
        self.assertEqual(out["content"], '{"a":1}')
        self.assertEqual(out["raw"], payload)
        self.assertEqual(out["model"], "deepseek-v4.1-flash-1017")

    def test_non_json_content_is_returned_not_parsed(self):
        """Parsing is the caller's job; the client must not swallow the text."""
        from core import qianwen_client

        with patch.object(qianwen_client.urllib.request, "urlopen",
                          return_value=_FakeResponse(_ok_payload("not json at all"))), \
             patch.object(qianwen_client, "load_api_key", return_value="k"):
            out = qianwen_client.complete([{"role": "user", "content": "x"}])
        self.assertEqual(out["content"], "not json at all")

    def test_http_error_raises_with_status(self):
        import urllib.error

        from core import qianwen_client

        err = urllib.error.HTTPError("u", 401, "Unauthorized", {}, None)
        with patch.object(qianwen_client.urllib.request, "urlopen", side_effect=err), \
             patch.object(qianwen_client, "load_api_key", return_value="k"):
            with self.assertRaises(qianwen_client.QianwenError) as ctx:
                qianwen_client.complete([{"role": "user", "content": "x"}])
        self.assertIn("401", str(ctx.exception))

    def test_transport_error_raises_typed(self):
        from core import qianwen_client

        with patch.object(qianwen_client.urllib.request, "urlopen",
                          side_effect=OSError("timeout")), \
             patch.object(qianwen_client, "load_api_key", return_value="k"):
            with self.assertRaises(qianwen_client.QianwenError):
                qianwen_client.complete([{"role": "user", "content": "x"}])

    def test_empty_choices_raises(self):
        from core import qianwen_client

        with patch.object(qianwen_client.urllib.request, "urlopen",
                          return_value=_FakeResponse({"model": "m", "choices": []})), \
             patch.object(qianwen_client, "load_api_key", return_value="k"):
            with self.assertRaises(qianwen_client.QianwenError):
                qianwen_client.complete([{"role": "user", "content": "x"}])


class JsonHelperTest(unittest.TestCase):
    def test_strips_markdown_fence(self):
        from core.qianwen_client import extract_json

        self.assertEqual(extract_json('```json\n{"a":1}\n```'), {"a": 1})

    def test_plain_json(self):
        from core.qianwen_client import extract_json

        self.assertEqual(extract_json('{"a":1}'), {"a": 1})

    def test_invalid_raises(self):
        from core.qianwen_client import QianwenError, extract_json

        with self.assertRaises(QianwenError):
            extract_json("this is prose, not json")


@unittest.skipUnless(os.environ.get("INTEL_LIVE_SMOKE") == "1",
                     "live inference smoke test; set INTEL_LIVE_SMOKE=1 to run")
class LiveRouteSmokeTest(unittest.TestCase):
    """One real call, kept out of the default suite so CI stays offline.

    Run with:
      INTEL_LIVE_SMOKE=1 HTTP_PROXY=http://127.0.0.1:7897 \
        venv/bin/python3 -m pytest tests/test_qianwen_client.py -k Live -q
    """

    def test_route_responds_as_expected_model(self):
        from core import qianwen_client

        out = qianwen_client.complete(
            [{"role": "user", "content": "只回复两个字：可用"}],
            max_tokens=2048, reasoning_effort="high", timeout=120,
        )
        self.assertEqual(out["model"], "deepseek-v4.1-flash-1017")
        self.assertTrue(out["content"].strip())


if __name__ == "__main__":
    unittest.main()