#!/usr/bin/env python3
"""Unit tests for fetch-pdfs.py.

Run with: uv run python -m unittest test_fetch_pdfs
(or: just pdf-scans-test)

fetch-pdfs.py has a dash in its name, so it cannot be imported as a
regular module; it is loaded via importlib instead.
"""

import hashlib
import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SCRIPT_PATH = Path(__file__).parent / "fetch-pdfs.py"
_spec = importlib.util.spec_from_file_location("fetch_pdfs", _SCRIPT_PATH)
fetch_pdfs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch_pdfs)

FOLDER_MIME = "application/vnd.google-apps.folder"

FILE_FIXTURE = {
    "id": "1abcDEF_notrealfileid000000000000000",
    "name": "2023-09-14 Tax Return - Acme Corp.pdf",
    "mimeType": "application/pdf",
    "size": "123456",
    "createdTime": "2023-09-14T12:00:00.000Z",
    "modifiedTime": "2023-09-14T12:00:00.000Z",
    "trashed": False,
    "parents": ["1foldernotrealfolderid0000000000000"],
    "lastModifyingUser": {"displayName": "Test User", "emailAddress": "t@example.com"},
    "webViewLink": "https://drive.google.com/file/d/1abc/view",
    "webContentLink": "https://drive.google.com/uc?id=1abc",
    "md5Checksum": "0123456789abcdef0123456789abcdef",
    "starred": False,
}


class TempDbTestCase(unittest.TestCase):
    """Base class that points DB_PATH at a throwaway database."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._tmp.cleanup)
        db_path = Path(self._tmp.name) / "test.db"
        patcher = mock.patch.object(fetch_pdfs, "DB_PATH", db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        fetch_pdfs.create_database()


class HashNameTest(unittest.TestCase):
    def test_matches_sha256(self) -> None:
        self.assertEqual(
            fetch_pdfs.hash_name("invoice.pdf"),
            hashlib.sha256(b"invoice.pdf").hexdigest(),
        )

    def test_none_passthrough(self) -> None:
        self.assertIsNone(fetch_pdfs.hash_name(None))

    def test_unicode(self) -> None:
        name = "résumé 2023.pdf"
        self.assertEqual(
            fetch_pdfs.hash_name(name),
            hashlib.sha256(name.encode("utf-8")).hexdigest(),
        )


class ResolveRecurseTest(unittest.TestCase):
    def test_flag_overrides_config(self) -> None:
        self.assertFalse(fetch_pdfs.resolve_recurse(True, {"recurse": True}))

    def test_config_false(self) -> None:
        self.assertFalse(fetch_pdfs.resolve_recurse(False, {"recurse": False}))

    def test_config_true(self) -> None:
        self.assertTrue(fetch_pdfs.resolve_recurse(False, {"recurse": True}))

    def test_defaults_to_true(self) -> None:
        self.assertTrue(fetch_pdfs.resolve_recurse(False, {}))


class GogListAllTest(unittest.TestCase):
    def test_follows_pagination(self) -> None:
        pages = [
            {
                "files": [{"id": "a"}, {"id": "b"}],
                "has_more": True,
                "nextPageToken": "token-1",
            },
            {
                "files": [{"id": "c"}],
                "has_more": False,
                "nextPageToken": "",
            },
        ]
        seen_tokens = []

        def fake_ls(*, page_token="", **kwargs):  # noqa: ARG001
            seen_tokens.append(page_token)
            return pages[len(seen_tokens) - 1]

        with mock.patch.object(fetch_pdfs, "gog_drive_ls", fake_ls):
            files = fetch_pdfs.gog_list_all(query="q", fields="f")

        self.assertEqual([f["id"] for f in files], ["a", "b", "c"])
        self.assertEqual(seen_tokens, ["", "token-1"])

    def test_stops_without_token(self) -> None:
        def fake_ls(*, page_token="", **kwargs):  # noqa: ARG001
            return {"files": [{"id": "a"}], "has_more": True, "nextPageToken": ""}

        with mock.patch.object(fetch_pdfs, "gog_drive_ls", fake_ls):
            files = fetch_pdfs.gog_list_all(query="q", fields="f")

        self.assertEqual(len(files), 1)

    def test_max_pages_abort(self) -> None:
        def fake_ls(*, page_token="", **kwargs):  # noqa: ARG001
            return {"files": [{"id": "a"}], "has_more": True,
                    "nextPageToken": "t"}

        with mock.patch.object(fetch_pdfs, "gog_drive_ls", fake_ls), \
                mock.patch.object(fetch_pdfs, "MAX_PAGES", 3):
            with self.assertRaises(fetch_pdfs.GogError):
                fetch_pdfs.gog_list_all(query="q", fields="f")


class ListChildFoldersTest(unittest.TestCase):
    """list_child_folders must not rely on indexed mimeType queries."""

    def test_filters_to_folders_client_side(self) -> None:
        children = [
            {"id": "sub-1", "name": "Taxes", "mimeType": FOLDER_MIME},
            {"id": "file-1", "name": "doc.pdf", "mimeType": "application/pdf"},
        ]
        calls = []

        def fake_gog_list_all(**kwargs):  # noqa: ARG001
            calls.append(kwargs)
            return children

        with mock.patch.object(fetch_pdfs, "gog_list_all", fake_gog_list_all):
            kids = fetch_pdfs.list_child_folders("scan-root")

        self.assertEqual([k["id"] for k in kids], ["sub-1"])
        self.assertEqual(calls[0]["parent"], "scan-root")
        # The query must stay unfiltered: Drive's search index can omit
        # folders that structural parent listings still return.
        self.assertEqual(calls[0]["query"], "trashed = false")
        self.assertNotIn("mimeType", calls[0]["query"])

    def test_empty_children(self) -> None:
        with mock.patch.object(fetch_pdfs, "gog_list_all", return_value=[]):
            self.assertEqual(fetch_pdfs.list_child_folders("scan-root"), [])


class CollectFoldersTest(unittest.TestCase):
    """collect_folders: root name via the Drive-wide sweep, subtree via
    structural discovery — the sweep's index can miss subfolders."""

    # Drive-wide folder sweep: resolves the root's name/parent, but (like
    # the real Drive index quirk) misses the scan-root subfolders below.
    DRIVE_FOLDERS = [
        {"id": "drive-root", "name": "My Drive", "parents": ["0AA5"]},
        {"id": "scan-root", "name": "Scans", "parents": ["drive-root"]},
        {"id": "elsewhere", "name": "Unrelated", "parents": ["drive-root"]},
    ]

    # Structural children per folder, by parent id.
    CHILDREN = {
        "scan-root": [
            {"id": "sub-1", "name": "Taxes 2023", "mimeType": FOLDER_MIME},
            {"id": "file-1", "name": "doc.pdf", "mimeType": "application/pdf"},
            {"id": "sub-2", "name": "Medical", "mimeType": FOLDER_MIME},
        ],
        "sub-1": [
            {"id": "sub-1-1", "name": "State", "mimeType": FOLDER_MIME},
        ],
        "sub-2": [],
        "sub-1-1": [],
    }

    def _collect(self, recurse, sweep=None, children=None):
        sweep = self.DRIVE_FOLDERS if sweep is None else sweep
        children = self.CHILDREN if children is None else children

        def fake_gog_list_all(*, parent=None, **kwargs):  # noqa: ARG001
            if parent is None:
                return sweep
            return children.get(parent, [])

        with mock.patch.object(fetch_pdfs, "gog_list_all", fake_gog_list_all):
            return fetch_pdfs.collect_folders("scan-root", recurse)

    def test_recursive_bfs_discovers_subtree_missed_by_sweep(self) -> None:
        collected = self._collect(recurse=True)
        # sub-1, sub-2, and sub-1-1 are absent from DRIVE_FOLDERS;
        # only structural discovery finds them.
        self.assertEqual(
            [f["id"] for f in collected],
            ["scan-root", "sub-1", "sub-2", "sub-1-1"],
        )
        self.assertEqual(collected[0]["name"], "Scans")
        self.assertEqual(collected[0]["parent_folder_id"], "drive-root")
        self.assertEqual(collected[1]["name"], "Taxes 2023")
        self.assertEqual(collected[1]["parent_folder_id"], "scan-root")
        self.assertEqual(collected[3]["name"], "State")
        self.assertEqual(collected[3]["parent_folder_id"], "sub-1")

    def test_files_are_not_collected_as_folders(self) -> None:
        collected = self._collect(recurse=True)
        self.assertNotIn("file-1", [f["id"] for f in collected])

    def test_folders_outside_subtree_excluded(self) -> None:
        collected = self._collect(recurse=True)
        self.assertNotIn("elsewhere", [f["id"] for f in collected])
        self.assertNotIn("drive-root", [f["id"] for f in collected])

    def test_no_recurse_returns_root_only(self) -> None:
        collected = self._collect(recurse=False)
        self.assertEqual([f["id"] for f in collected], ["scan-root"])

    def test_missing_root_keeps_placeholder(self) -> None:
        collected = self._collect(recurse=True, sweep=[], children={})
        self.assertEqual(len(collected), 1)
        self.assertEqual(collected[0]["id"], "scan-root")
        self.assertIsNone(collected[0]["name"])
        self.assertIsNone(collected[0]["parent_folder_id"])

    def test_duplicate_or_idless_children_ignored(self) -> None:
        children = {
            "scan-root": [
                {"id": "sub-1", "name": "Taxes", "mimeType": FOLDER_MIME},
                {"id": "sub-1", "name": "Taxes", "mimeType": FOLDER_MIME},
                {"id": None, "name": "broken", "mimeType": FOLDER_MIME},
            ],
            "sub-1": [],
        }
        collected = self._collect(recurse=True, children=children)
        self.assertEqual([f["id"] for f in collected], ["scan-root", "sub-1"])

    def test_cycle_does_not_loop_forever(self) -> None:
        children = {
            "scan-root": [
                {"id": "sub-1", "name": "A", "mimeType": FOLDER_MIME},
            ],
            "sub-1": [
                {"id": "scan-root", "name": "Back", "mimeType": FOLDER_MIME},
            ],
        }
        collected = self._collect(recurse=True, children=children)
        self.assertEqual([f["id"] for f in collected], ["scan-root", "sub-1"])


class StoreFilesPrivacyTest(TempDbTestCase):
    def test_name_stored_as_hash_not_cleartext(self) -> None:
        stored = fetch_pdfs.store_files([FILE_FIXTURE], "2026-12-06T00:00:00Z")
        self.assertEqual(stored, 1)
        with sqlite3.connect(fetch_pdfs.DB_PATH) as conn:
            row = conn.execute(
                "SELECT name_hash, size_bytes, parent_folder_id, "
                "last_modifying_user_name_hash, "
                "last_modifying_user_email_hash FROM files WHERE id = ?",
                (FILE_FIXTURE["id"],),
            ).fetchone()
        self.assertEqual(
            row[0],
            hashlib.sha256(FILE_FIXTURE["name"].encode("utf-8")).hexdigest(),
        )
        self.assertEqual(row[1], 123456)
        self.assertEqual(row[2], FILE_FIXTURE["parents"][0])
        self.assertEqual(
            row[3],
            hashlib.sha256(b"Test User").hexdigest(),
        )
        self.assertEqual(
            row[4],
            hashlib.sha256(b"t@example.com").hexdigest(),
        )

    def test_files_table_has_no_cleartext_columns(self) -> None:
        with sqlite3.connect(fetch_pdfs.DB_PATH) as conn:
            columns = [r[1] for r in conn.execute("PRAGMA table_info(files)")]
        for cleartext_col in (
            "name",
            "description",
            "last_modifying_user_name",
            "last_modifying_user_email",
        ):
            self.assertNotIn(cleartext_col, columns)
        for hashed_col in (
            "name_hash",
            "last_modifying_user_name_hash",
            "last_modifying_user_email_hash",
        ):
            self.assertIn(hashed_col, columns)

    def test_trashed_flag_recorded(self) -> None:
        trashed = dict(
            FILE_FIXTURE, id="trashed-1", trashed=True,
            trashedTime="2026-01-01T00:00:00.000Z",
        )
        fetch_pdfs.store_files([trashed], "2026-12-06T00:00:00Z")
        with sqlite3.connect(fetch_pdfs.DB_PATH) as conn:
            row = conn.execute(
                "SELECT trashed, trashed_time FROM files WHERE id = 'trashed-1'"
            ).fetchone()
        self.assertEqual(row, (1, "2026-01-01T00:00:00.000Z"))

    def test_no_cleartext_pii_in_database(self) -> None:
        fetch_pdfs.store_files([FILE_FIXTURE], "2026-12-06T00:00:00Z")
        with sqlite3.connect(fetch_pdfs.DB_PATH) as conn:
            dump = "\n".join(
                " ".join(str(value) for value in row)
                for row in conn.execute("SELECT * FROM files")
            )
        self.assertNotIn(FILE_FIXTURE["name"], dump)
        self.assertNotIn("Test User", dump)
        self.assertNotIn("t@example.com", dump)


class StoreFoldersPrivacyTest(TempDbTestCase):
    def test_folder_name_stored_as_hash(self) -> None:
        folders = [{"id": "sub-1", "name": "Taxes 2023",
                    "parent_folder_id": "scan-root"}]
        stored = fetch_pdfs.store_folders(folders, "2026-12-06T00:00:00Z")
        self.assertEqual(stored, 1)
        with sqlite3.connect(fetch_pdfs.DB_PATH) as conn:
            row = conn.execute(
                "SELECT name_hash FROM folders WHERE id = 'sub-1'"
            ).fetchone()
        self.assertEqual(
            row[0],
            hashlib.sha256(b"Taxes 2023").hexdigest(),
        )

    def test_folders_table_has_no_cleartext_name_column(self) -> None:
        with sqlite3.connect(fetch_pdfs.DB_PATH) as conn:
            columns = [r[1] for r in conn.execute("PRAGMA table_info(folders)")]
        self.assertNotIn("name", columns)
        self.assertIn("name_hash", columns)


class FetchHistoryTest(TempDbTestCase):
    def test_records_run(self) -> None:
        fetch_pdfs.record_fetch_history(
            fetched_at="2026-12-06T00:00:00Z",
            files_count=42,
            success=1,
            folder_id="scan-root",
        )
        with sqlite3.connect(fetch_pdfs.DB_PATH) as conn:
            row = conn.execute(
                "SELECT fetched_at, files_count, success, folder_id, notes "
                "FROM fetch_history"
            ).fetchone()
        self.assertEqual(
            row, ("2026-12-06T00:00:00Z", 42, 1, "scan-root", "")
        )


if __name__ == "__main__":
    unittest.main()
