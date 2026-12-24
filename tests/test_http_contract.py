"""Exercise the Ollama HTTP contract without a running service."""

import contextlib
import io
import json
import unittest
from unittest.mock import patch

import httpx

from stagelens import cli as checker
from stagelens.config import Settings
from stagelens.gitdiff import StagedFile
from stagelens.hardware import Device, GIB
from stagelens.ollama import OllamaClient
from stagelens.ollama import ModelError


class HTTPContractTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.remote = False
        self.failure = None
        self.http_status = 200
        self.content = json.dumps({"has_critical_issues": False, "summary": "HTTP review completed", "findings": []})
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request):
        self.requests.append(request)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"model": "qwen2.5-coder:3b", "size": GIB}]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if request.url.path == "/api/show":
            if self.failure:
                raise self.failure
            if self.http_status != 200:
                return httpx.Response(self.http_status, json={"error": "Do not echo response details"})
            return httpx.Response(200, json={"model_info": {},
                **({"remote_host": "https://example.invalid", "remote_model": "cloud-model"}
                   if self.remote else {})})
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"model": "qwen2.5-coder:3b", "done": True,
                "done_reason": "stop", "message": {"role": "assistant", "content": self.content}})
        return httpx.Response(404, json={"error": "not found"})

    def invoke(self, *args):
        staged = [StagedFile("example.py", "@@ -0,0 +1 @@\n+answer = 42\n", b"answer = 42\n")]
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch("stagelens.cli.collect_staged", return_value=staged))
            stack.enter_context(patch("stagelens.cli.load_settings", return_value=Settings(model="qwen2.5-coder:3b")))
            stack.enter_context(patch("stagelens.cli.OllamaClient", side_effect=lambda timeout:
                                      OllamaClient(timeout, transport=self.transport)))
            stack.enter_context(patch("stagelens.hardware.detect_device", return_value=Device(16 * GIB, 12 * GIB, 8)))
            output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            code = checker.main(["review", *args, "--format", "json"])
        return code, json.loads(output.getvalue())

    def test_shared_client_completes_review_without_duplicate_metadata(self):
        code, report = self.invoke()
        self.assertEqual(code, 0)
        self.assertEqual(report["ai_status"], "completed")
        self.assertEqual(report["hardware"]["source"], "installed model size")
        chat = next(request for request in self.requests if request.url.path == "/api/chat")
        body = json.loads(chat.content)
        self.assertEqual(body["model"], "qwen2.5-coder:3b")
        self.assertEqual(body["format"]["type"], "object")
        self.assertEqual(sum(r.url.path == "/api/show" for r in self.requests), 1)

    def test_remote_metadata_blocks_inference_with_or_without_preflight(self):
        self.remote = True
        for args in ((), ("--skip-hardware-check",)):
            with self.subTest(args=args):
                self.requests.clear()
                code, report = self.invoke(*args)
                self.assertEqual(code, 2)
                self.assertIn("Cloud-backed", report["error"])
                self.assertFalse(any(r.url.path == "/api/chat" for r in self.requests))

    def test_invalid_review_json_is_a_failed_review(self):
        self.content = "not JSON"
        code, report = self.invoke()
        self.assertEqual(code, 2)
        self.assertEqual(report["ai_status"], "failed")

    def test_connection_and_timeout_errors_are_actionable(self):
        for error, text in ((httpx.ReadTimeout("slow"), "timed out"),
                            (httpx.ConnectError("offline"), "Cannot reach")):
            with self.subTest(error=error):
                self.failure = error
                code, report = self.invoke("--skip-hardware-check")
                self.assertEqual(code, 2)
                self.assertIn(text, report["error"])

    def test_http_errors_do_not_echo_untrusted_server_details(self):
        for status, text in ((404, "ollama pull"), (500, "HTTP 500")):
            with self.subTest(status=status):
                self.http_status = status
                code, report = self.invoke("--skip-hardware-check")
                self.assertEqual(code, 2)
                self.assertIn(text, report["error"])
                self.assertNotIn("Do not echo", report["error"])


class TransportTests(unittest.TestCase):
    def test_equivalent_model_names_share_request_scoped_metadata(self):
        requests = []
        def handle(request):
            requests.append(request)
            return httpx.Response(200, json={"model_info": {}})
        with OllamaClient(transport=httpx.MockTransport(handle)) as api:
            self.assertEqual(api.show("local-model"), api.show("local-model:latest"))
        self.assertEqual(len(requests), 1)

    def test_malformed_metadata_and_lists_are_rejected(self):
        cases = (
            ("show", {"model_info": []}),
            ("show", []),
            ("models", {"models": ["bad entry"]}),
            ("models", {"models": [{"model": "test", "size": True}]}),
            ("models", {"models": [{"size": 1}]}),
        )
        for method, payload in cases:
            with self.subTest(payload=payload):
                transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
                with OllamaClient(transport=transport) as api, self.assertRaises(ModelError):
                    api.show("test") if method == "show" else api.models()

    def test_oversized_service_response_is_bounded(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"x" * 2_000_001))
        with OllamaClient(transport=transport) as api, self.assertRaisesRegex(ModelError, "2 MB"):
            api.show("test")

    def test_cloud_tags_are_rejected_before_contacting_the_service(self):
        requests = []
        transport = httpx.MockTransport(lambda request: requests.append(request))
        with OllamaClient(transport=transport) as api:
            for name in ("model:cloud", "model:3b-cloud"):
                with self.subTest(name=name), self.assertRaisesRegex(ModelError, "Cloud-backed"):
                    api.show(name)
        self.assertEqual(requests, [])
