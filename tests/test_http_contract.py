"""Exercise real Ollama SDK serialization against deterministic HTTP fixtures."""

import contextlib
import io
import json
import unittest
from unittest.mock import patch

import httpx
import ollama

from stagelens import cli as checker
from stagelens.config import Settings
from stagelens.gitdiff import StagedFile
from stagelens.hardware import Device, GIB


class HTTPContractTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.remote = False
        self.content = json.dumps({"has_critical_issues": False, "summary": "HTTP review completed", "findings": []})
        self.transport = httpx.MockTransport(self.handle)
        self.http = httpx.Client(transport=self.transport)
        self.addCleanup(self.http.close)
        self.api = ollama.Client(host="http://127.0.0.1:11434", transport=self.transport, trust_env=False)
        self.addCleanup(self.api._client.close)

    def handle(self, request):
        self.requests.append(request)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"model": "qwen2.5-coder:3b", "size": GIB}]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"model_info": {},
                **({"remote_host": "https://example.invalid", "remote_model": "cloud-model"}
                   if self.remote else {})})
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"model": "qwen2.5-coder:3b", "done": True,
                "done_reason": "stop", "message": {"role": "assistant", "content": self.content}})
        return httpx.Response(404, json={"error": "not found"})

    def post(self, url, **kwargs):
        kwargs.pop("trust_env", None)
        return self.http.post(url, **kwargs)

    def invoke(self, *args):
        staged = [StagedFile("example.py", "@@ -0,0 +1 @@\n+answer = 42\n", b"answer = 42\n")]
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch("stagelens.cli.collect_staged", return_value=staged))
            stack.enter_context(patch("stagelens.cli.load_settings", return_value=Settings(model="qwen2.5-coder:3b")))
            stack.enter_context(patch("stagelens.model.client", return_value=self.api))
            stack.enter_context(patch("stagelens.hardware.client", return_value=self.api))
            stack.enter_context(patch("stagelens.hardware.detect_device", return_value=Device(16 * GIB, 12 * GIB, 8)))
            stack.enter_context(patch("stagelens.model.httpx.post", side_effect=self.post))
            output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            code = checker.main(["review", *args, "--format", "json"])
        return code, json.loads(output.getvalue())

    def test_real_sdk_and_raw_metadata_complete_review(self):
        code, report = self.invoke()
        self.assertEqual(code, 0)
        self.assertEqual(report["ai_status"], "completed")
        self.assertEqual(report["hardware"]["source"], "installed model size")
        chat = next(request for request in self.requests if request.url.path == "/api/chat")
        body = json.loads(chat.content)
        self.assertEqual(body["model"], "qwen2.5-coder:3b")
        self.assertEqual(body["format"]["type"], "object")

    def test_remote_metadata_survives_sdk_field_filtering(self):
        self.remote = True
        for args in ((), ("--skip-hardware-check",)):
            with self.subTest(args=args):
                self.requests.clear()
                code, report = self.invoke(*args)
                self.assertEqual(code, 2)
                self.assertIn("Cloud-backed", report["error"])
                self.assertFalse(any(r.url.path == "/api/chat" for r in self.requests))

    def test_invalid_json_is_a_failed_review_over_real_sdk(self):
        self.content = "not JSON"
        code, report = self.invoke()
        self.assertEqual(code, 2)
        self.assertEqual(report["ai_status"], "failed")
