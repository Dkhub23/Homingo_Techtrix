import unittest
from unittest.mock import Mock, patch

import requests

from services import gemini_service


class GeminiGenerateTests(unittest.TestCase):
    def setUp(self):
        self.api_key = gemini_service.config.GEMINI_API_KEY
        gemini_service.config.GEMINI_API_KEY = "test-key"

    def tearDown(self):
        gemini_service.config.GEMINI_API_KEY = self.api_key

    @patch("services.gemini_service.requests.post")
    def test_returns_generated_text(self, post):
        response = Mock()
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": "Hello"}]}}]}
        post.return_value = response

        self.assertEqual(gemini_service.generate("prompt"), "Hello")

    def test_request_failure_is_explicit(self):
        with patch("services.gemini_service.requests.post", side_effect=requests.Timeout):
            with self.assertRaisesRegex(gemini_service.GeminiError, "request failed"):
                gemini_service.generate("prompt")

    @patch("services.gemini_service.requests.post")
    def test_invalid_provider_payload_is_explicit(self, post):
        response = Mock()
        response.json.return_value = {"candidates": []}
        post.return_value = response

        with self.assertRaisesRegex(gemini_service.GeminiError, "invalid response"):
            gemini_service.generate("prompt")

    @patch("services.gemini_service.requests.post")
    def test_invalid_json_is_reported_as_invalid_response(self, post):
        response = Mock()
        response.json.side_effect = ValueError("not JSON")
        post.return_value = response

        with self.assertRaisesRegex(gemini_service.GeminiError, "invalid response"):
            gemini_service.generate("prompt")


if __name__ == "__main__":
    unittest.main()
