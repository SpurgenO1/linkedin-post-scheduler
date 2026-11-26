import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from linkedin_scheduler.cli import UsageError, build_parser, cmd_add, read_post_file
from linkedin_scheduler.little_text import PostValidationError
from linkedin_scheduler.storage import Store

from .helpers import make_config


class AddFromFileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = make_config(self.tmp)
        self.store = Store(self.cfg.db_path)

    def tearDown(self):
        self.store.close()
        self._tmp.cleanup()

    def add(self, *argv):
        args = build_parser().parse_args(["add", *argv])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cmd_add(args, self.cfg, self.store)
        return out.getvalue()

    def test_file_text_survives_quotes_newlines_emoji_and_bom(self):
        raw = 'Completed "Python for Everybody" 🎉\r\n\r\nThanks! #Python\r\n'
        f = self.tmp / "post.txt"
        f.write_bytes(b"\xef\xbb\xbf" + raw.encode("utf-8"))  # Notepad-style BOM + CRLF

        output = self.add("--file", str(f), "--at", "+1h")

        post = self.store.list_posts()[0]
        self.assertEqual(post.text, 'Completed "Python for Everybody" 🎉\n\nThanks! #Python')
        self.assertIn('| Completed "Python for Everybody"', output)  # echoed back for checking

    def test_file_with_image_and_alt(self):
        f = self.tmp / "cert.txt"
        f.write_text("Got certified", encoding="utf-8")
        img = self.tmp / "cert.png"
        img.write_bytes(b"\x89PNG")
        self.add("--file", str(f), "--at", "+1h", "--image", str(img), "--alt", "AWS certificate")
        post = self.store.list_posts()[0]
        self.assertEqual((post.image_path, post.alt_text), (str(img.resolve()), "AWS certificate"))

    def test_text_and_file_together_rejected(self):
        f = self.tmp / "p.txt"
        f.write_text("x", encoding="utf-8")
        with self.assertRaises(UsageError):
            self.add("inline", "--file", str(f), "--at", "+1h")

    def test_neither_text_nor_file_rejected(self):
        with self.assertRaises(UsageError):
            self.add("--at", "+1h")

    def test_missing_file(self):
        with self.assertRaisesRegex(UsageError, "not found"):
            self.add("--file", str(self.tmp / "nope.txt"), "--at", "+1h")

    def test_non_utf8_file_explains_fix(self):
        f = self.tmp / "ansi.txt"
        f.write_bytes("caf\xe9 \x93quoted\x94".encode("latin-1"))
        with self.assertRaisesRegex(UsageError, "UTF-8"):
            read_post_file(str(f))

    def test_file_over_limit_not_queued(self):
        f = self.tmp / "long.txt"
        f.write_text("a" * 3001, encoding="utf-8")
        with self.assertRaises(PostValidationError):
            self.add("--file", str(f), "--at", "+1h")
        self.assertEqual(self.store.list_posts(), [])


if __name__ == "__main__":
    unittest.main()
