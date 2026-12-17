import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from clipforge import runtime


class ReadJsonRetryTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "state.json"
        self.path.write_text(json.dumps({"ok": True}), encoding="utf-8")

    def tearDown(self):
        self.dir.cleanup()

    def test_retries_while_windows_holds_the_file(self):
        real = Path.read_text
        calls = {"n": 0}

        def flaky(self, *a, **k):
            calls["n"] += 1
            if calls["n"] <= 3:
                raise PermissionError("arquivo em uso")
            return real(self, *a, **k)

        with mock.patch.object(Path, "read_text", flaky), mock.patch.object(runtime.time, "sleep"):
            self.assertEqual(runtime.read_json(self.path), {"ok": True})
        self.assertEqual(calls["n"], 4)

    def test_gives_up_after_the_last_attempt(self):
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("travado")), \
                mock.patch.object(runtime.time, "sleep") as sleep:
            with self.assertRaises(PermissionError):
                runtime.read_json(self.path)
        self.assertEqual(sleep.call_count, 19)


if __name__ == "__main__":
    unittest.main()
