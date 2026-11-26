import re
import unittest

from linkedin_scheduler.little_text import (
    RESERVED_CHARS,
    PostValidationError,
    escape_little_text,
    linkedin_length,
    validate_post_text,
)


class EscapeLittleTextTests(unittest.TestCase):
    def test_reserved_set_matches_linkedin_docs(self):
        self.assertEqual(set(RESERVED_CHARS), set("\\|{}@[]()<>#*_~"))

    def test_each_reserved_char_is_escaped(self):
        for ch in RESERVED_CHARS:
            with self.subTest(ch=ch):
                self.assertEqual(escape_little_text(ch), "\\" + ch)

    def test_all_reserved_chars_together(self):
        self.assertEqual(
            escape_little_text("\\|{}@[]()<>#*_~"),
            "\\\\\\|\\{\\}\\@\\[\\]\\(\\)\\<\\>\\#\\*\\_\\~",
        )

    def test_backslash_is_escaped_exactly_once(self):
        self.assertEqual(escape_little_text("C:\\temp"), "C:\\\\temp")
        # An already-"escaped" sequence is treated as literal text: both chars get escaped.
        self.assertEqual(escape_little_text("\\("), "\\\\\\(")

    def test_realistic_sentence(self):
        self.assertEqual(
            escape_little_text("Launching v2 (finally!) #buildinpublic @team ~ 50% off_today"),
            "Launching v2 \\(finally!\\) \\#buildinpublic \\@team \\~ 50% off\\_today",
        )

    def test_markdown_and_link_syntax_is_neutralised(self):
        self.assertEqual(
            escape_little_text("**bold** [link](https://x.y) <b>"),
            "\\*\\*bold\\*\\* \\[link\\]\\(https://x.y\\) \\<b\\>",
        )

    def test_unreserved_text_unchanged(self):
        text = "Plain: !$%^&-+=:;'\",.?/` 123\nSecond line\twith tab, émojis 🚀 and 中文"
        self.assertEqual(escape_little_text(text), text)

    def test_empty_string(self):
        self.assertEqual(escape_little_text(""), "")

    def test_escaping_is_lossless(self):
        original = "a\\b|c{d}e@f[g]h(i)j<k>l#m*n_o~p \\\\ ((("
        unescaped = re.sub(r"\\(.)", r"\1", escape_little_text(original), flags=re.S)
        self.assertEqual(unescaped, original)

    def test_no_unescaped_reserved_char_survives(self):
        escaped = escape_little_text("x" + RESERVED_CHARS * 3 + "y")
        # Walk the output: every reserved char must be preceded by an escaping backslash.
        i = 0
        while i < len(escaped):
            if escaped[i] == "\\":
                self.assertIn(escaped[i + 1], RESERVED_CHARS)
                i += 2
                continue
            self.assertNotIn(escaped[i], RESERVED_CHARS)
            i += 1


class ValidatePostTextTests(unittest.TestCase):
    def test_exactly_3000_is_accepted(self):
        validate_post_text("a" * 3000)

    def test_3001_is_rejected_with_overage(self):
        with self.assertRaises(PostValidationError) as ctx:
            validate_post_text("a" * 3001)
        self.assertIn("1 over", str(ctx.exception))

    def test_emoji_count_as_two(self):
        self.assertEqual(linkedin_length("🚀"), 2)
        validate_post_text("🚀" * 1500)
        with self.assertRaises(PostValidationError):
            validate_post_text("🚀" * 1501)

    def test_limit_is_measured_before_escaping(self):
        validate_post_text("(" * 3000)  # escapes to 6000 chars on the wire

    def test_empty_and_whitespace_rejected(self):
        for text in ("", "   ", "\n\t"):
            with self.subTest(text=repr(text)), self.assertRaises(PostValidationError):
                validate_post_text(text)


if __name__ == "__main__":
    unittest.main()
