import json
import unittest
from unittest.mock import patch

import httpx
import ollama

from stagelens.model import ModelError, review_code


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.mock = patch("stagelens.model.client")
        self.api = self.mock.start().return_value
        self.addCleanup(self.mock.stop)
        self.show_patch = patch("stagelens.model.show_model", return_value={})
        self.show = self.show_patch.start()
        self.addCleanup(self.show_patch.stop)
        self.valid = {"has_critical_issues": False, "summary": "No issues", "findings": []}
        self.api.chat.return_value = {"message": {"content": json.dumps(self.valid)}}

    def test_selected_model_schema_and_limits_are_used(self):
        result = review_code("diff", "chosen:3b", timeout=12, context=8192)
        self.assertEqual(result.summary, "No issues")
        call = self.api.chat.call_args.kwargs
        self.assertEqual(call["model"], "chosen:3b")
        self.assertIsInstance(call["format"], dict)
        self.assertEqual(call["options"]["num_ctx"], 8192)

    def test_invalid_responses_are_rejected(self):
        for value in ("not json", "{}", json.dumps({**self.valid, "has_critical_issues": "false"}),
                      json.dumps({**self.valid, "has_critical_issues": True}),
                      json.dumps({**self.valid, "unexpected": "data"})):
            with self.subTest(value=value):
                self.api.chat.return_value = {"message": {"content": value}}
                with self.assertRaises(ModelError):
                    review_code("diff", "test:tag")

    def test_no_raw_invalid_response_in_error(self):
        self.api.chat.return_value = {"message": {"content": "secret-value"}}
        with self.assertRaises(ModelError) as caught:
            review_code("diff", "test:tag")
        self.assertNotIn("secret-value", str(caught.exception))

    def test_timeout_and_connection_failures(self):
        for error in (httpx.ReadTimeout("slow"), ConnectionError("offline"),
                      ollama.ResponseError("missing", status_code=404)):
            self.api.chat.side_effect = error
            with self.assertRaises(ModelError):
                review_code("diff", "test:tag")

    def test_oversized_diff_does_not_contact_ollama(self):
        with self.assertRaisesRegex(ModelError, "context budget"):
            review_code("x" * 20_000, "test:tag")
        self.api.chat.assert_not_called()

    def test_truncated_output_is_rejected(self):
        self.api.chat.return_value = {"done_reason": "length"}
        with self.assertRaisesRegex(ModelError, "truncated"):
            review_code("diff", "test:tag")

    def test_remote_model_is_rejected_even_without_hardware_preflight(self):
        self.show.side_effect = ModelError("Cloud-backed model")
        with self.assertRaisesRegex(ModelError, "Cloud-backed"):
            review_code("diff", "test:tag")
        self.api.chat.assert_not_called()

    def test_model_context_limit_is_enforced(self):
        self.show.return_value = {"model_info": {
            "general.architecture": "test", "test.context_length": 4096}}
        with self.assertRaisesRegex(ModelError, "context exceeds"):
            review_code("diff", "test:tag", context=8192)
        self.api.chat.assert_not_called()
