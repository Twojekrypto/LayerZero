import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import utils
from scripts import check_public, check_writer


class PublicationTests(unittest.TestCase):
    def test_writer_retries_timeouts_but_never_skips_remote_verification(self):
        timeout = subprocess.TimeoutExpired("git", 30)
        with patch.object(check_writer.time, "sleep"), \
             patch.object(check_writer.subprocess, "check_output", side_effect=[timeout, "abc\trefs/heads/master\n"]):
            self.assertEqual(check_writer.remote_head(), "abc")
        with patch.object(check_writer.time, "sleep"), \
             patch.object(check_writer.subprocess, "check_output", side_effect=timeout) as command:
            with self.assertRaises(SystemExit):
                check_writer.remote_head()
            self.assertEqual(command.call_count, 3)

    def test_refuse_sensitive_content_without_printing_it(self):
        examples = [
            "A1" * 17,
            "api_key = " + repr("test" * 8),
            "https://eth-mainnet.g.alchemy.com/v2/" + "sample" * 5,
            "https://discord.com/api/webhooks/123/" + "sample" * 6,
            "ghp_" + "X" * 36,
            "-----BEGIN " + "PRIVATE KEY-----",
            "personal" + "@example.net",
            "/Users" + "/somebody/Desktop/data",
        ]
        for value in examples:
            with self.subTest(length=len(value)):
                error = check_public.check_file("input.txt", value.encode())
                self.assertTrue(error)
                self.assertNotIn(value, error)

    def test_sensitive_filenames_and_public_wallet_data(self):
        for name in [".env", "sub/.env.live", "creds.pem", "id_ed25519", "credentials.json", "wallet.key"]:
            self.assertTrue(check_public.check_file(name, b"any content"))
        for value in ["0x" + "0" * 40, "0x" + "1" * 64, "${{ secrets.ETHERSCAN_API_KEY }}",
                      "github-actions[bot]" + "@users.noreply.github.com"]:
            self.assertIsNone(check_public.check_file("data.json", value.encode()))

    def test_pages_artifact_contains_only_dashboard_assets(self):
        with tempfile.TemporaryDirectory() as output:
            target = Path(output) / "site"
            check_public.build_pages(target)
            self.assertEqual({p.name for p in target.iterdir()},
                             {"index.html", "style.css", "app.js", "logo-layerzero.png", "lz-icon.svg", "zro_data.json"})
            with self.assertRaises(FileExistsError):
                check_public.build_pages(target)

    def test_errors_do_not_echo_request_urls(self):
        marker = "fake-test-value"
        stream = io.StringIO()
        with patch.object(utils, "urlopen", side_effect=OSError("invalid URL " + marker)), \
             patch.object(utils.time, "sleep"), contextlib.redirect_stdout(stream):
            self.assertIsNone(utils.fetch_json("https://example.test/"))
        self.assertNotIn(marker, stream.getvalue())
