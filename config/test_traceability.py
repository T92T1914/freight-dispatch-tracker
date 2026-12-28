"""Keeps docs/traceability.md honest (NFR10)."""

import re

from django.conf import settings
from django.test import SimpleTestCase


class TraceabilityTests(SimpleTestCase):
    def setUp(self):
        self.document = (settings.BASE_DIR / "docs" / "traceability.md").read_text(encoding="utf-8")

    def test_every_test_it_names_exists(self):
        folders = ("accounts", "config", "shipments")
        files = [path for folder in folders for path in (settings.BASE_DIR / folder).glob("test*.py")]
        source = "\n".join(path.read_text(encoding="utf-8") for path in files)
        real = set(re.findall(r"^\s*(?:def|class) (\w+)", source, re.MULTILINE)) | {path.stem for path in files}
        named = set(re.findall(r"\b(?:test_\w+|\w+Tests?)\b", self.document))
        self.assertGreater(len(named), 50)
        self.assertEqual(named - real, set())

    def test_every_functional_requirement_has_a_test(self):
        rows = dict(re.findall(r"^\| (FR\d+) \|(.*)$", self.document, re.MULTILINE))
        self.assertEqual(list(rows), [f"FR{number}" for number in range(1, 21)])
        for number, row in rows.items():
            with self.subTest(requirement=number):
                self.assertRegex(row, r"\b(test_\w+|\w+Tests?)\b")
