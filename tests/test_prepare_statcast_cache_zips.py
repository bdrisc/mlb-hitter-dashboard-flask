"""Standard-library archive safety tests (no Flask installation required)."""
import csv
import gzip
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from tools.prepare_statcast_cache_zips import CORE, HITTER, prepare


def sample_gz(rows, *, omitted=()):
    columns = sorted((CORE | HITTER) - set(omitted))
    buff = io.StringIO()
    writer = csv.DictWriter(buff, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for date, game, pa, pitch in rows:
        row = {k: "" for k in columns}
        for key, val in {"game_date": date, "game_pk": game, "at_bat_number": pa,
                         "pitch_number": pitch, "game_type": "R", "pitch_type": "FF"}.items():
            if key in columns:
                row[key] = val
        writer.writerow(row)
    return gzip.compress(buff.getvalue().encode())


class PrepareStatcastCacheTests(unittest.TestCase):
    def test_verified_subset_prefers_later_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "2026.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("2026/statcast_2026-09-11_2026-09-14.csv.gz",
                           sample_gz([("2026-09-11", 11, 1, 1)]))
                z.writestr("2026/statcast_2026-09-11_2026-09-15.csv.gz",
                           sample_gz([("2026-09-11", 11, 1, 1), ("2026-09-15", 15, 1, 1)]))
            output = root / "cache"
            scan = prepare([archive], output, check_only=True)
            self.assertEqual(scan["archive_reports"][0]["selected_chunks"], 1)
            self.assertFalse(output.exists())
            result = prepare([archive], output)
            self.assertEqual(len(list((output / "2026").glob("*.csv.gz"))), 1)
            self.assertEqual(result["archive_reports"][0]["skipped_overlaps"][0]["overlap_pitch_keys"], 1)
            # Existing unchanged cache is idempotently reused.
            prepare([archive], output)

    def test_reject_subset_that_is_not_contained(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "2026.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("2026/statcast_2026-09-11_2026-09-14.csv.gz",
                           sample_gz([("2026-09-11", 11, 1, 1)]))
                z.writestr("2026/statcast_2026-09-11_2026-09-15.csv.gz",
                           sample_gz([("2026-09-15", 15, 1, 1)]))
            with self.assertRaisesRegex(ValueError, "manual reconciliation required"):
                prepare([archive], root / "cache", check_only=True)

    def test_reject_missing_hitter_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "2025.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("2025/statcast_2025-03-15_2025-03-19.csv.gz",
                           sample_gz([], omitted={"hc_x"}))
            with self.assertRaisesRegex(ValueError, "Incomplete Statcast columns"):
                prepare([archive], root / "cache", check_only=True)

    def test_reject_unknown_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "2025.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("2025/../evil.txt", "bad")
            with self.assertRaisesRegex(ValueError, "Unexpected archive entry"):
                prepare([archive], root / "cache", check_only=True)


if __name__ == "__main__":
    unittest.main()
