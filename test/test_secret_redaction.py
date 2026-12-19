import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from secret_redaction import redact_credentials, secret_variants  # noqa: E402


class SecretRedactionTest(unittest.TestCase):
    def test_raw_encoded_and_decoded_variants_are_redacted(self):
        secret = "abc+123%2F%3D"
        message = " | ".join(sorted(secret_variants(secret)))
        redacted = redact_credentials(message, secret)
        self.assertNotIn("abc", redacted)
        self.assertIn("[redacted]", redacted)

    def test_named_credentials_are_redacted_without_known_secret(self):
        message = "request failed: serviceKey=unknown-value&route=1 SEOUL_BUS_API_KEY: another"
        redacted = redact_credentials(message)
        self.assertNotIn("unknown-value", redacted)
        self.assertNotIn("another", redacted)
        self.assertIn("serviceKey=[redacted]", redacted)
        self.assertIn("SEOUL_BUS_API_KEY: [redacted]", redacted)


if __name__ == "__main__":
    unittest.main()
