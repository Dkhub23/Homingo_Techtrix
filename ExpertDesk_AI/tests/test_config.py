import os
import tempfile
import unittest
from unittest.mock import patch

import config


class SecretKeyTests(unittest.TestCase):
    def test_default_secret_key_is_reused_after_restart(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            key_path = os.path.join(temp_dir, "instance", "secret_key")
            with patch.dict(os.environ, {"SECRET_KEY": ""}):
                first_key = config._load_secret_key(key_path)
                second_key = config._load_secret_key(key_path)

            self.assertEqual(first_key, second_key)
            self.assertEqual(len(first_key), 64)

    def test_environment_secret_key_takes_precedence(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            key_path = os.path.join(temp_dir, "instance", "secret_key")
            with patch.dict(os.environ, {"SECRET_KEY": "configured-secret"}):
                secret_key = config._load_secret_key(key_path)

            self.assertEqual(secret_key, "configured-secret")
            self.assertFalse(os.path.exists(key_path))


if __name__ == "__main__":
    unittest.main()
