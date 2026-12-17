import tempfile
import unittest
from pathlib import Path

from parity import differences, save


class Comparison(unittest.TestCase):
    def test_changes_additions_removals_and_matching_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old, new = Path(tmp, "old"), Path(tmp, "new")
            old.mkdir()
            new.mkdir()
            save(old / "comparison.json", {"screenshots": {"a": "1", "b": "2"}})
            save(new / "comparison.json", {"screenshots": {"a": "2", "c": "3"}})
            self.assertEqual(differences(old, old), [])
            self.assertEqual(
                differences(new, old),
                ["screenshots/a", "screenshots/b", "screenshots/c"],
            )
