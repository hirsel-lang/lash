import io
from pathlib import Path
import runpy
import struct
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


check_policy = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                 "deployment/retain-session-history.py"))["check_policy"]


class HistoryPolicy(unittest.TestCase):
    def setUp(self):
        self.signer = Ed25519PrivateKey.generate()
        self.fleet = self.signer.public_key().public_bytes(serialization.Encoding.Raw,
                                                          serialization.PublicFormat.Raw)

    def policy(self, revision=1, scope=b"scope", signer=None):
        body = struct.pack("<QI32sI", 87, 32, self.fleet, len(scope)) + scope + struct.pack("<QIQ", revision, 7, 45)
        signature = (signer or self.signer).sign(b"hirsel fleet horizon policy v1\0" + body)
        return body + struct.pack("<I64s", 64, signature)

    def check(self, *rows):
        frame = struct.pack("<II", 21, len(rows)) + b"".join(rows)
        return check_policy(io.BytesIO(frame), self.fleet.hex(), b"scope", 7, "host", "op", 1, 2**64 - 1)

    def test_committed_revision(self):
        result = self.check(self.policy(), self.policy(2))
        self.assertEqual((result["revision"], result["days"]), (2, 7))

    def test_noop_preserves_original_policy_request_and_current_submission(self):
        result = self.check(self.policy())
        self.assertEqual(result["policy_request"], "87")
        self.assertEqual(result["request_id"], "18446744073709551615")
        self.assertEqual(result["receipt"], "signed_policy_prefix")

    def test_wrong_fleet_scope_or_chain(self):
        for row in (self.policy(signer=Ed25519PrivateKey.generate()), self.policy(scope=b"other"), self.policy(2)):
            with self.assertRaises(RuntimeError):
                self.check(row)

    def test_forged_earlier_policy_invalidates_the_chain(self):
        row = bytearray(self.policy())
        row[-1] ^= 1
        with self.assertRaisesRegex(RuntimeError, "signature"):
            self.check(row, self.policy(2))


if __name__ == "__main__":
    unittest.main()
