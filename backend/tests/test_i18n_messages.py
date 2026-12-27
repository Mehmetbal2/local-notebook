"""Every message the code asks for exists, in all three languages, with the same placeholders."""

import ast
import string
import unittest
from pathlib import Path

from utils.i18n import MESSAGES

ROOT = Path(__file__).resolve().parent.parent
SKIP = {"packages", "tests", "__pycache__"}


def placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def used_messages():
    """(file, line, key, keyword names) of each ui_msg("key", ...) call."""
    for path in ROOT.rglob("*.py"):
        if SKIP & set(path.relative_to(ROOT).parts):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ui_msg"
                    and node.args and isinstance(node.args[0], ast.Constant)):
                yield path.relative_to(ROOT), node.lineno, node.args[0].value, {k.arg for k in node.keywords}


class Messages(unittest.TestCase):
    def test_used_messages_exist_and_get_their_values(self):
        for path, line, key, given in used_messages():
            with self.subTest(f"{path}:{line} {key}"):
                self.assertIn(key, MESSAGES)
                self.assertLessEqual(placeholders(MESSAGES[key]["en"]), given)

    def test_languages_agree(self):
        for key, entry in MESSAGES.items():
            with self.subTest(key):
                self.assertEqual(set(entry), {"tr", "en", "zh"})
                self.assertEqual(placeholders(entry["tr"]), placeholders(entry["en"]))
                self.assertEqual(placeholders(entry["zh"]), placeholders(entry["en"]))


if __name__ == "__main__":
    unittest.main()
