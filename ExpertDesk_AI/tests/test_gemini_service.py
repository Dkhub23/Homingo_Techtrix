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

    @patch("services.gemini_service.requests.post")
    def test_instructions_are_sent_in_prompt_not_as_developer_instruction(self, post):
        response = Mock()
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": "Hello"}]}}]}
        post.return_value = response

        gemini_service.generate("question", system="Be concise.")
        body = post.call_args.kwargs["json"]
        prompt = body["contents"][0]["parts"][0]["text"]
        self.assertNotIn("systemInstruction", body)
        self.assertIn("Be concise.", prompt)
        self.assertIn(gemini_service.SAFETY, prompt)
        self.assertIn("question", prompt)

    @patch("services.gemini_service.requests.post")
    def test_json_mode_does_not_override_model_temperature(self, post):
        response = Mock()
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}
        post.return_value = response

        self.assertEqual(gemini_service.generate("prompt", as_json=True), "{}")
        generation_config = post.call_args.kwargs["json"]["generationConfig"]
        self.assertEqual(generation_config, {"responseMimeType": "application/json"})

    def test_request_failure_is_explicit(self):
        with patch("services.gemini_service.requests.post", side_effect=requests.Timeout):
            with self.assertRaisesRegex(gemini_service.GeminiError, "Could not connect to Gemini \\(Timeout\\)"):
                gemini_service.generate("prompt")

    @patch("services.gemini_service.requests.post")
    def test_model_not_found_is_explicit(self, post):
        response = Mock()
        response.status_code = 404
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        post.return_value = response

        with self.assertRaisesRegex(gemini_service.GeminiError, "model .* was not found \\(HTTP 404\\)"):
            gemini_service.generate("prompt")

    @patch("services.gemini_service.requests.post")
    def test_bad_request_includes_provider_detail(self, post):
        response = Mock()
        response.status_code = 400
        response.json.return_value = {"error": {"message": "Invalid request configuration."}}
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        post.return_value = response

        with self.assertRaisesRegex(gemini_service.GeminiError, "Provider detail: Invalid request configuration"):
            gemini_service.generate("prompt")

    @patch("services.gemini_service.requests.post")
    def test_rate_limit_is_explicit(self, post):
        response = Mock()
        response.status_code = 429
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        post.return_value = response

        with self.assertRaisesRegex(gemini_service.GeminiError, "quota or request limit reached \\(HTTP 429\\)"):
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
