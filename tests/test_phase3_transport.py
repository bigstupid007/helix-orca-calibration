from hashlib import sha256
import json
import unittest
from unittest.mock import Mock

from integration.phase3.moonraker import MoonrakerError, Voron


CONTENT = b"; retained native G-code fixture\n"
DIGEST = sha256(CONTENT).hexdigest()
FILE = f"phase3-{'1' * 32}-1-{DIGEST}.gcode"


class UploadOnlyTests(unittest.TestCase):
    def setUp(self):
        self.printer = Voron("192.168.1.20", "fixture", "d5ee171")
        self.printer._get = Mock(return_value=[])
        self.reply = {
            "item": {"path": FILE, "root": "gcodes", "size": len(CONTENT)},
            "print_started": False,
            "print_queued": False,
        }
        self.printer._request = Mock(side_effect=lambda *a, **k: json.dumps({"result": self.reply}).encode())

    def test_only_file_upload_with_explicit_print_false(self):
        self.assertEqual(self.printer.upload_only(FILE, CONTENT), self.reply)
        method, endpoint, _, body, _ = self.printer._request.call_args.args
        self.assertEqual((method, endpoint), ("POST", "/server/files/upload"))
        self.assertIn(b'name="print"\r\n\r\nfalse\r\n', body)
        self.assertIn(b'name="checksum"\r\n\r\n' + DIGEST.encode(), body)
        self.assertIn(CONTENT, body)

    def test_preexisting_name_or_wrong_bytes_do_not_write(self):
        self.printer._get.return_value = [{"path": FILE}]
        with self.assertRaisesRegex(MoonrakerError, "already exists"):
            self.printer.upload_only(FILE, CONTENT)
        with self.assertRaises(ValueError):
            self.printer.upload_only(FILE, b"something else")
        self.printer._request.assert_not_called()

    def test_negative_upload_receipt_cannot_make_artifact_ready(self):
        for key in ("print_started", "print_queued"):
            self.reply[key] = True
            with self.assertRaisesRegex(MoonrakerError, "upload-only"):
                self.printer.upload_only(FILE, CONTENT)
            self.reply[key] = False
