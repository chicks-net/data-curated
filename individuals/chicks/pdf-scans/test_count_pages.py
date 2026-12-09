#!/usr/bin/env python3
"""Unit tests for count-pages.py.

Run with: uv run --with pypdf python -m unittest test_count_pages
(or: just pdf-scans-test, which also runs test_fetch_pdfs)

count-pages.py has a dash in its name, so it cannot be imported as a
regular module; it is loaded via importlib instead (same pattern as
test_fetch_pdfs.py).
"""

# /// script
# dependencies = ["pypdf"]
# ///

import importlib.util
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SCRIPT_PATH = Path(__file__).parent / "count-pages.py"
_spec = importlib.util.spec_from_file_location("count_pages", _SCRIPT_PATH)
count_pages = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(count_pages)

try:
    import pypdf  # noqa: F401  pylint: disable=unused-import

    HAS_PYPDF = True
except ImportError:
    HAS_PYPDF = False


def build_minimal_pdf(num_pages: int) -> bytes:
    """Build a minimal valid PDF with the given number of blank pages.

    Object layout: 1 = Catalog, 2 = Pages tree, 3.. = page objects.
    Byte offsets are computed while serializing so the xref table is
    exact — pypdf (or any conforming reader) can count pages from it.
    """
    out = bytearray()
    offsets = {}

    def add_object(num: int, body: bytes) -> None:
        offsets[num] = len(out)
        out.extend(f"{num} 0 obj\n".encode())
        out.extend(body)
        out.extend(b"\nendobj\n")

    out.extend(b"%PDF-1.4\n")

    add_object(1, b"<</Type/Catalog/Pages 2 0 R>>")
    kids = " ".join(f"{3 + i} 0 R" for i in range(num_pages))
    add_object(2, f"<</Type/Pages/Kids[{kids}]/Count {num_pages}>>".encode())
    for i in range(num_pages):
        add_object(3 + i, b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]>>")

    xref_offset = len(out)
    total_objects = 2 + num_pages
    out.extend(f"xref\n0 {total_objects + 1}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for num in range(1, total_objects + 1):
        out.extend(f"{offsets[num]:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<</Size {total_objects + 1}/Root 1 0 R>>\n".encode())
    out.extend(f"startxref\n{xref_offset}\n%%EOF\n".encode())
    return bytes(out)


class TempDbTestCase(unittest.TestCase):
    """Base class that points DB_PATH at a throwaway database."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._tmp.cleanup)
        db_path = Path(self._tmp.name) / "test.db"
        patcher = mock.patch.object(count_pages, "DB_PATH", db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        with sqlite3.connect(db_path) as conn:
            # Minimal files table: just the columns files_needing_counts reads.
            conn.execute(
                """
                CREATE TABLE files (
                    id TEXT PRIMARY KEY,
                    md5_checksum TEXT,
                    size_bytes INTEGER,
                    created_time TEXT,
                    trashed INTEGER
                )
                """
            )
            conn.commit()
        count_pages.create_page_counts_table()

    def add_file(
        self,
        file_id: str,
        *,
        md5: str = "cafe",
        size: int = 1000,
        created: str = "2024-05-01T00:00:00Z",
        trashed: int = 0,
    ) -> None:
        with sqlite3.connect(count_pages.DB_PATH) as conn:
            conn.execute(
                """
                INSERT INTO files (
                    id, md5_checksum, size_bytes, created_time, trashed
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (file_id, md5, size, created, trashed),
            )
            conn.commit()

    def add_count(
        self,
        file_id: str,
        *,
        page_count=None,
        status: str = "ok",
        md5: str = None,
    ) -> None:
        with sqlite3.connect(count_pages.DB_PATH) as conn:
            conn.execute(
                """
                INSERT INTO page_counts (
                    file_id, page_count, status, error, md5_checksum, counted_at
                ) VALUES (?, ?, ?, NULL, ?, '2026-01-01T00:00:00Z')
                """,
                (file_id, page_count, status, md5),
            )
            conn.commit()

    def ids(self, rows) -> set:
        return {row["id"] for row in rows}


class NeedsCountsTest(TempDbTestCase):
    """files_needing_counts picks exactly the rows that need re-counting."""

    def test_new_file_needs_count(self) -> None:
        self.add_file("fileA")
        self.assertEqual(self.ids(count_pages.files_needing_counts(False)), {"fileA"})

    def test_ok_row_with_unchanged_md5_is_skipped(self) -> None:
        self.add_file("fileA", md5="cafe")
        self.add_count("fileA", page_count=3, md5="cafe")
        self.assertEqual(count_pages.files_needing_counts(False), [])

    def test_ok_row_with_changed_md5_is_recounted(self) -> None:
        self.add_file("fileA", md5="beef")
        self.add_count("fileA", page_count=3, md5="cafe")
        self.assertEqual(self.ids(count_pages.files_needing_counts(False)), {"fileA"})

    def test_error_row_retries_automatically(self) -> None:
        # Error rows store NULL md5, so they always re-qualify without
        # --retry-errors: transient failures self-heal on the next run.
        self.add_file("fileA", md5="cafe")
        self.add_count("fileA", status="error", md5=None)
        self.assertEqual(self.ids(count_pages.files_needing_counts(False)), {"fileA"})

    def test_encrypted_row_needs_retry_errors(self) -> None:
        self.add_file("fileA", md5="cafe")
        self.add_count("fileA", page_count=None, status="encrypted", md5="cafe")
        self.assertEqual(count_pages.files_needing_counts(False), [])
        self.assertEqual(self.ids(count_pages.files_needing_counts(True)), {"fileA"})

    def test_unparseable_row_needs_retry_errors(self) -> None:
        # Unparseable rows record their checksum, so like encrypted ones
        # they are only re-attempted with --retry-errors (or a checksum
        # change) — a corrupt PDF is not re-downloaded on every run.
        self.add_file("fileA", md5="cafe")
        self.add_count("fileA", page_count=None, status="unparseable", md5="cafe")
        self.assertEqual(count_pages.files_needing_counts(False), [])
        self.assertEqual(self.ids(count_pages.files_needing_counts(True)), {"fileA"})

    def test_trashed_files_are_skipped(self) -> None:
        self.add_file("fileA", trashed=1)
        self.assertEqual(count_pages.files_needing_counts(False), [])

    def test_results_ordered_by_created_time(self) -> None:
        self.add_file("newest", created="2026-01-01T00:00:00Z")
        self.add_file("oldest", created="2024-01-01T00:00:00Z")
        self.add_file("middle", created="2025-01-01T00:00:00Z")
        self.assertEqual(
            [row["id"] for row in count_pages.files_needing_counts(False)],
            ["oldest", "middle", "newest"],
        )


class CountPdfPagesTest(unittest.TestCase):
    """count_pdf_pages against real (tiny) PDFs."""

    @unittest.skipUnless(HAS_PYPDF, "pypdf not installed")
    def test_counts_single_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "one.pdf"
            path.write_bytes(build_minimal_pdf(1))
            self.assertEqual(
                count_pages.count_pdf_pages(path), (1, count_pages.STATUS_OK, None)
            )

    @unittest.skipUnless(HAS_PYPDF, "pypdf not installed")
    def test_counts_multiple_pages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "three.pdf"
            path.write_bytes(build_minimal_pdf(3))
            self.assertEqual(
                count_pages.count_pdf_pages(path), (3, count_pages.STATUS_OK, None)
            )

    @unittest.skipUnless(HAS_PYPDF, "pypdf not installed")
    def test_garbage_is_unparseable_not_a_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "garbage.pdf"
            path.write_bytes(b"this is not a pdf")
            page_count, status, error = count_pages.count_pdf_pages(path)
            self.assertIsNone(page_count)
            self.assertEqual(status, count_pages.STATUS_UNPARSEABLE)
            self.assertTrue(error)


class ProcessFileTest(TempDbTestCase):
    """process_file end-to-end with gog_download mocked."""

    def setUp(self) -> None:
        super().setUp()
        self.add_file("fileA", md5="cafe", size=123)
        self._tmpdir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._tmpdir.cleanup)
        self.workdir = Path(self._tmpdir.name)

    def fake_download(self, num_pages: int):
        """gog_download mock that writes a fixture PDF instead of downloading."""

        def _download(file_id: str, dest: Path) -> None:
            dest.write_bytes(build_minimal_pdf(num_pages))

        return _download

    def test_success_records_count_and_md5(self) -> None:
        row = {"id": "fileA", "md5_checksum": "cafe", "size_bytes": 123}
        with mock.patch.object(count_pages, "gog_download", self.fake_download(5)):
            pages, status, _ = count_pages.process_file(
                row, self.workdir, "2026-01-01T00:00:00Z"
            )
        self.assertEqual((pages, status), (5, count_pages.STATUS_OK))
        with sqlite3.connect(count_pages.DB_PATH) as conn:
            stored = conn.execute(
                "SELECT page_count, status, md5_checksum FROM page_counts"
            ).fetchone()
        self.assertEqual(stored, (5, "ok", "cafe"))

    def test_download_failure_records_error_with_null_md5(self) -> None:
        row = {"id": "fileA", "md5_checksum": "cafe", "size_bytes": 123}

        def _fail(file_id: str, dest: Path) -> None:
            raise count_pages.GogError("boom")

        with mock.patch.object(count_pages, "gog_download", _fail):
            pages, status, _ = count_pages.process_file(
                row, self.workdir, "2026-01-01T00:00:00Z"
            )
        self.assertEqual((pages, status), (0, count_pages.STATUS_ERROR))
        with sqlite3.connect(count_pages.DB_PATH) as conn:
            stored = conn.execute(
                "SELECT page_count, status, md5_checksum, error FROM page_counts"
            ).fetchone()
        self.assertEqual(stored[0], None)
        self.assertEqual(stored[1], "error")
        self.assertEqual(stored[2], None)  # NULL md5 → retried next run
        self.assertIn("boom", stored[3])

    @unittest.skipUnless(HAS_PYPDF, "pypdf not installed")
    def test_unparseable_records_md5_for_skip(self) -> None:
        # Parse failures are a condition of the file's checksum: the md5
        # is recorded so the file is not re-downloaded on every run.
        row = {"id": "fileA", "md5_checksum": "cafe", "size_bytes": 123}

        def _garbage(file_id: str, dest: Path) -> None:
            dest.write_bytes(b"this is not a pdf")

        with mock.patch.object(count_pages, "gog_download", _garbage):
            pages, status, _ = count_pages.process_file(
                row, self.workdir, "2026-01-01T00:00:00Z"
            )
        self.assertEqual((pages, status), (0, count_pages.STATUS_UNPARSEABLE))
        with sqlite3.connect(count_pages.DB_PATH) as conn:
            stored = conn.execute(
                "SELECT page_count, status, md5_checksum FROM page_counts"
            ).fetchone()
        self.assertEqual(stored, (None, "unparseable", "cafe"))

    @unittest.skipUnless(HAS_PYPDF, "pypdf not installed")
    def test_temp_download_is_deleted(self) -> None:
        row = {"id": "fileA", "md5_checksum": "cafe", "size_bytes": 123}
        with mock.patch.object(count_pages, "gog_download", self.fake_download(1)):
            count_pages.process_file(row, self.workdir, "2026-01-01T00:00:00Z")
        self.assertFalse((self.workdir / "fileA.pdf").exists())


class StorePageCountTest(TempDbTestCase):
    """store_page_count upsert semantics."""

    def test_round_trip(self) -> None:
        count_pages.store_page_count("f1", 7, "ok", None, "cafe", "2026-01-01T00:00:00Z")
        with sqlite3.connect(count_pages.DB_PATH) as conn:
            row = conn.execute(
                "SELECT file_id, page_count, status, md5_checksum FROM page_counts"
            ).fetchone()
        self.assertEqual(row, ("f1", 7, "ok", "cafe"))

    def test_upsert_replaces_previous_row(self) -> None:
        count_pages.store_page_count("f1", 7, "ok", None, "cafe", "2026-01-01T00:00:00Z")
        count_pages.store_page_count("f1", 9, "ok", None, "beef", "2026-02-01T00:00:00Z")
        with sqlite3.connect(count_pages.DB_PATH) as conn:
            rows = conn.execute(
                "SELECT page_count, md5_checksum FROM page_counts"
            ).fetchall()
        self.assertEqual(rows, [(9, "beef")])


class EnsurePypdfTest(unittest.TestCase):
    """ensure_pypdf_available fails fast when pypdf is missing."""

    def test_exits_when_pypdf_missing(self) -> None:
        # A None entry in sys.modules makes 'import pypdf' raise ImportError.
        with mock.patch.dict(sys.modules, {"pypdf": None}):
            with self.assertRaises(SystemExit) as ctx:
                count_pages.ensure_pypdf_available()
        self.assertEqual(ctx.exception.code, 1)

    @unittest.skipUnless(HAS_PYPDF, "pypdf not installed")
    def test_passes_when_pypdf_available(self) -> None:
        count_pages.ensure_pypdf_available()  # must not raise


class ShortenErrorTest(unittest.TestCase):
    def test_collapses_newlines(self) -> None:
        result = count_pages.shorten_error(ValueError("line one\nline two"))
        self.assertEqual(result, "line one line two")

    def test_truncates_long_messages(self) -> None:
        result = count_pages.shorten_error(ValueError("x" * 500))
        self.assertEqual(len(result), count_pages.MAX_ERROR_LEN)
        self.assertTrue(result.endswith("..."))


if __name__ == "__main__":
    unittest.main()
