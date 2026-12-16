#!/usr/bin/env python3
"""
Create and keep updated a private Spotify playlist per detected language.

Reads the lyrics-based language detection results in lyrics.db (see
fetch-lyrics.py and detect-languages.py) and syncs one Spotify playlist
per language bucket, following the guidance in
https://github.com/chicks-net/chicks-projects/issues/127:

- playlists are named `Lang: <code> (<Language>)` (e.g. `Lang: fr (French)`), a stable `Lang: ` prefix the script can find again; bare `Lang: <code>` playlists from earlier runs are renamed automatically
- playlists are created private
- only languages with at least --min-tracks tracks get a playlist
- `en` is skipped by default (it is the baseline bucket, ~560 tracks); --include-english opts in
- low-confidence detections are skipped by default (the "New Soul" -> Catalan kind of error); --include-low-confidence opts in
- `unknown`, `instrumental` and `undetectable` never get `Lang:` playlists: they have no language value, so the SQL only sees non-NULL languages (instrumentals get the `Instrumental Songs` playlist below instead)
- re-runs are idempotent: existing `Lang: *` playlists are diffed against the database and only the adds/removes are applied
- one extra non-language playlist, `Instrumental Songs`, collects the tracks LRCLIB flags as instrumental (lyrics status `instrumental`; `not_found` misses are not included since many of them have vocals); --skip-instrumental opts out, --instrumental-only syncs just that one

Spotify credentials are read from SPOTIPY_CLIENT_ID / _SECRET / _REDIRECT_URI
environment variables, or from a `.env` file found next to this script or in
any parent directory (only SPOTIPY_* keys are honored; the repo root works).
The OAuth token is cached in .spotify-token-cache next to this script, so
the browser consent prompt only appears on the first run (and after adding
scopes).

This app was registered under Spotify's February 2026 Development Mode
rules, so the script uses spotipy >= 2.26, whose playlist methods target the
new `/playlists/{id}/items` endpoints and `POST /me/playlists`.
"""

# /// script
# dependencies = ["spotipy>=2.26"]
# ///

import argparse
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import requests  # spotipy's HTTP layer; its network errors surface as this
import spotipy
from spotipy.cache_handler import CacheFileHandler
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOAuth

DEFAULT_DB = Path(__file__).parent / "lyrics.db"
TOKEN_CACHE = Path(__file__).parent / ".spotify-token-cache"

# Listing existing playlists (playlist-read-private) plus creating and
# modifying private and public ones (in case a Lang: playlist is flipped
# public by hand later)
SCOPE = (
    "playlist-read-private playlist-modify-private playlist-modify-public"
)

PLAYLIST_PREFIX = "Lang: "
# Links appended to each playlist's description, pointing at the reason
# the playlist exists
LANGUAGE_PLAYLIST_LINK = "https://github.com/chicks-net/chicks-projects/issues/127"
INSTRUMENTAL_PLAYLIST_LINK = (
    "https://github.com/chicks-net/data-curated/tree/main/"
    "individuals/chicks/music/spotify"
)
# The one non-language playlist, matched by exact name (it has no code)
INSTRUMENTAL_PLAYLIST_NAME = "Instrumental Songs"
# Spotify accepts at most 100 items per playlist write request
BATCH_SIZE = 100

# English names for langdetect's language codes (langdetect is a fixed
# set; detect-languages.py groups zh-cn/zh-tw as zh). A code outside this
# table keeps its bare `Lang: <code>` name instead of a wrong guess.
LANGUAGE_NAMES = {
    "af": "Afrikaans",
    "ar": "Arabic",
    "bg": "Bulgarian",
    "bn": "Bengali",
    "ca": "Catalan",
    "cs": "Czech",
    "cy": "Welsh",
    "da": "Danish",
    "de": "German",
    "el": "Greek",
    "en": "English",
    "es": "Spanish",
    "et": "Estonian",
    "fa": "Persian",
    "fi": "Finnish",
    "fr": "French",
    "gu": "Gujarati",
    "he": "Hebrew",
    "hi": "Hindi",
    "hr": "Croatian",
    "hu": "Hungarian",
    "id": "Indonesian",
    "it": "Italian",
    "ja": "Japanese",
    "kn": "Kannada",
    "ko": "Korean",
    "lt": "Lithuanian",
    "lv": "Latvian",
    "mk": "Macedonian",
    "ml": "Malayalam",
    "mr": "Marathi",
    "ne": "Nepali",
    "nl": "Dutch",
    "no": "Norwegian",
    "pa": "Punjabi",
    "pl": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "ru": "Russian",
    "sk": "Slovak",
    "sl": "Slovenian",
    "so": "Somali",
    "sq": "Albanian",
    "sv": "Swedish",
    "sw": "Swahili",
    "ta": "Tamil",
    "te": "Telugu",
    "th": "Thai",
    "tl": "Tagalog",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "ur": "Urdu",
    "vi": "Vietnamese",
    "zh": "Chinese",
}

# Managed playlist names: 'Lang: fr (French)', legacy 'Lang: fr', or an
# unknown-code 'Lang: zz'. The code is 2-3 lowercase letters (optionally
# with a region suffix, e.g. zh-cn), and anything after it must be a
# single parenthesized display name. A hand-renamed 'Lang: fr my
# favourites' does not match, so the script leaves it alone.
PLAYLIST_NAME_RE = re.compile(
    rf"^{re.escape(PLAYLIST_PREFIX)}([a-z]{{2,3}}(?:-[a-z]+)?)(?: \([^)]*\))?$"
)

REQUIRED_ENV = ("SPOTIPY_CLIENT_ID", "SPOTIPY_CLIENT_SECRET", "SPOTIPY_REDIRECT_URI")


def env_search_dirs(start: Path) -> List[Path]:
    """Return directories from start upward, stopping at the repo root.

    The nearest directory containing .git ends the walk (and is itself
    included), so the search cannot keep reading dotfiles all the way to
    the filesystem root; outside a git repository the full chain is kept.

    Args:
        start: Directory to start from.

    Returns:
        List of directories to check for a .env file, nearest first.
    """
    dirs = [start, *start.parents]
    for i, directory in enumerate(dirs):
        if (directory / ".git").exists():
            return dirs[: i + 1]
    return dirs


def find_env_file() -> Optional[Path]:
    """Find a .env file, searching up from this script's directory, then
    up from the CWD, each walk stopping at the repo root.

    Returns:
        Path to the first .env file found, or None.
    """
    # The script's own tree first (the documented .env lives at the repo
    # root), then the CWD, so running from an unrelated directory cannot
    # shadow the credentials with some other project's .env
    seen: Set[Path] = set()
    for start in [Path(__file__).resolve().parent, Path.cwd()]:
        for directory in env_search_dirs(start):
            if directory in seen:
                continue
            seen.add(directory)
            candidate = directory / ".env"
            if candidate.is_file():
                return candidate
    return None


def load_env_file() -> Optional[Path]:
    """Export missing SPOTIPY_* variables from a .env file.

    Only `SPOTIPY_`-prefixed keys are honored, so an unrelated .env found
    up a parent directory cannot inject other variables (proxy or TLS
    settings) into this credentials-handling process. Only simple
    KEY=VALUE lines are supported (no `export` prefix, no inline
    comments; blank lines and # comments are skipped). Existing
    environment variables win, so a real env var can override the file.
    Values may be quoted ("http://..." style); one layer of matching
    quotes is stripped.

    Returns:
        The .env path that was loaded, or None if there isn't one.
    """
    env_path = find_env_file()
    if env_path is None:
        return None

    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key.startswith("SPOTIPY_") and key not in os.environ:
            os.environ[key] = value
    return env_path


def build_language_groups(
    conn: sqlite3.Connection,
    min_tracks: int,
    include_english: bool,
    include_low_confidence: bool,
    languages_filter: Optional[Set[str]],
) -> Dict[str, Dict[str, Any]]:
    """Group detected track URIs by language, applying the default filters.

    Args:
        conn: SQLite connection to lyrics.db.
        min_tracks: Languages with fewer tracks than this are skipped.
        include_english: Also group `en` (the baseline bucket).
        include_low_confidence: Also include low-confidence detections.
        languages_filter: If set, only these language codes pass.

    Returns:
        Dict of language code -> {"uris": [...], "excluded_low": int},
        largest bucket first. Tracks are ordered by added_at.
    """
    rows = conn.execute(
        """
        SELECT tl.language, tl.confidence, t.track_id
        FROM track_languages tl
        JOIN tracks t USING(track_id)
        WHERE tl.language IS NOT NULL
        ORDER BY t.added_at
        """
    ).fetchall()

    groups: Dict[str, List[str]] = {}
    excluded_low: Dict[str, int] = {}
    for language, confidence, track_id in rows:
        if not include_low_confidence and confidence == "low":
            excluded_low[language] = excluded_low.get(language, 0) + 1
            continue
        groups.setdefault(language, []).append(f"spotify:track:{track_id}")

    if languages_filter is not None:
        groups = {
            code: uris for code, uris in groups.items() if code in languages_filter
        }
    if not include_english:
        groups.pop("en", None)

    # Keep buckets above the minimum, biggest bucket first (dicts preserve
    # insertion order on modern Python)
    planned = {
        code: uris
        for code, uris in sorted(
            groups.items(), key=lambda item: (-len(item[1]), item[0])
        )
        if len(uris) >= min_tracks
    }
    return {
        code: {"uris": uris, "excluded_low": excluded_low.get(code, 0)}
        for code, uris in planned.items()
    }


def build_instrumental_uris(conn: sqlite3.Connection) -> List[str]:
    """Return URIs of tracks LRCLIB marked instrumental, ordered by added_at.

    Only status 'instrumental' counts: 'not_found' just means LRCLIB had
    no match, and plenty of those tracks have vocals.

    Args:
        conn: SQLite connection to lyrics.db.

    Returns:
        List of `spotify:track:` URIs.
    """
    rows = conn.execute(
        """
        SELECT t.track_id
        FROM lyrics l
        JOIN tracks t USING(track_id)
        WHERE l.status = 'instrumental'
        ORDER BY t.added_at
        """
    ).fetchall()
    return [f"spotify:track:{track_id}" for (track_id,) in rows]


def find_instrumental_playlist(
    own: List[Tuple[str, str]],
) -> Optional[Tuple[str, str]]:
    """Return (playlist id, name) of the owned Instrumental Songs playlist.

    Args:
        own: (name, id) pairs from fetch_own_playlists().

    Returns:
        The last matching playlist (warning on duplicates), or None.
    """
    matches = [
        (playlist_id, name)
        for name, playlist_id in own
        if name == INSTRUMENTAL_PLAYLIST_NAME
    ]
    if len(matches) > 1:
        print(
            f"Warning: multiple '{INSTRUMENTAL_PLAYLIST_NAME}' playlists; "
            f"managing the last one listed",
            file=sys.stderr,
        )
    return matches[-1] if matches else None


def playlist_name(language: str) -> str:
    """Return the playlist name for a language code.

    Args:
        language: Language code, e.g. 'fr'.

    Returns:
        `Lang: fr (French)` for a known code, `Lang: xx` for an unknown
        one (no parenthetical beats a wrong guess).
    """
    display = LANGUAGE_NAMES.get(language)
    if display:
        return f"{PLAYLIST_PREFIX}{language} ({display})"
    return f"{PLAYLIST_PREFIX}{language}"


def extract_language_code(name: str) -> Optional[str]:
    """Extract the language code from a managed playlist name.

    Args:
        name: Playlist name, e.g. 'Lang: fr (French)' or legacy 'Lang: fr'.

    Returns:
        The code ('fr'), or None when the name is not a `Lang: ` playlist
        in this script's format - a hand-renamed 'Lang: fr my favourites'
        is left alone, not captured.
    """
    match = PLAYLIST_NAME_RE.match(name)
    if match:
        return match.group(1)
    return None


def fetch_own_playlists(sp: spotipy.Spotify, user_id: str) -> List[Tuple[str, str]]:
    """Return (name, id) pairs for the current user's OWN playlists.

    Followed playlists appear in GET /me/playlists too; they are excluded
    so the script never tries to modify someone else's playlist that
    happens to be named `Lang: fr`.

    Args:
        sp: Authenticated Spotify client.
        user_id: Current user's Spotify ID.

    Returns:
        List of (playlist name, playlist id) pairs.
    """
    own: List[Tuple[str, str]] = []
    page = sp.current_user_playlists(limit=50)
    while True:
        for playlist in page["items"]:
            owner = playlist.get("owner") or {}
            if owner.get("id") == user_id:
                own.append((playlist["name"], playlist["id"]))
        if not page.get("next"):
            break
        page = sp.next(page)
    return own


def index_by_code(own: List[Tuple[str, str]]) -> Dict[str, Tuple[str, str]]:
    """Map language code -> (playlist id, current name) for owned playlists.

    Spotify allows same-named playlists, and this script has renamed its
    own playlists before, so the language code (not the full name) is the
    stable key. A duplicate code warns; the last listed playlist wins.

    Args:
        own: (name, id) pairs from fetch_own_playlists().

    Returns:
        Dict of language code -> (playlist id, current name).
    """
    by_code: Dict[str, Tuple[str, str]] = {}
    for playlist_name_, playlist_id in own:
        code = extract_language_code(playlist_name_)
        if code is None:
            continue
        if code in by_code:
            print(
                f"Warning: multiple playlists for language '{code}'; "
                f"managing the last one listed",
                file=sys.stderr,
            )
        by_code[code] = (playlist_id, playlist_name_)
    return by_code


def fetch_playlist_uris(sp: spotipy.Spotify, playlist_id: str) -> List[str]:
    """Return the track URIs currently in one playlist, in order.

    Entries whose item is null (deleted catalog items) cannot be
    identified, so they are skipped; they cannot be diffed against anyway.

    Args:
        sp: Authenticated Spotify client.
        playlist_id: Spotify playlist ID.

    Returns:
        List of `spotify:track:` URIs.
    """
    uris: List[str] = []
    page = sp.playlist_items(playlist_id, limit=100)
    while True:
        for entry in page["items"]:
            item = entry.get("item")
            if item and item.get("uri"):
                uris.append(item["uri"])
        if not page.get("next"):
            break
        page = sp.next(page)
    return uris


def batched(sequence: List[str]) -> List[List[str]]:
    """Split a URI list into Spotify-sized write chunks."""
    return [
        sequence[i : i + BATCH_SIZE] for i in range(0, len(sequence), BATCH_SIZE)
    ]


def sync_playlist(
    sp: spotipy.Spotify,
    name: str,
    source: str,
    link: str,
    uris: List[str],
    existing_entry: Optional[Tuple[str, str]],
    dry_run: bool,
) -> str:
    """Make one managed playlist match the desired name and URI list.

    An existing playlist is renamed when its name drifted (earlier runs
    of this script named playlists without the English language name),
    then diffed so re-runs only add missing and remove stale tracks (new
    tracks are appended at the end). The description is refreshed
    whenever the name or the content changed, so the playlist says when
    it was last generated.

    Args:
        sp: Authenticated Spotify client.
        name: Desired playlist name, e.g. `Lang: fr (French)`.
        source: What generated the playlist, for its description (e.g.
            "lyrics-based language detection").
        link: URL appended to the description explaining the playlist.
        uris: Desired `spotify:track:` URIs, ordered by added_at.
        existing_entry: (playlist id, current name) of the playlist this
            script manages for the bucket, or None to create.
        dry_run: Print the plan without writing.

    Returns:
        One of "created", "updated", "unchanged" (or the dry-run
        counterparts "would create", "would update", "up to date").
    """
    description = (
        f"Generated from {source} in data-curated "
        f"({len(uris)} tracks, updated {datetime.now(timezone.utc).date()}). "
        f"{link}"
    )

    if existing_entry is None:
        verb = "would create" if dry_run else "create"
        print(f"  {name}: {verb} private playlist with {len(uris)} tracks")
        if dry_run:
            return "would create"
        playlist = sp.current_user_playlist_create(
            name, public=False, description=description
        )
        playlist_id = playlist["id"]
        for chunk in batched(uris):
            sp.playlist_add_items(playlist_id, chunk)
        return "created"

    playlist_id, current_name = existing_entry
    current = fetch_playlist_uris(sp, playlist_id)
    current_set = set(current)
    desired_set = set(uris)
    to_add = [uri for uri in uris if uri not in current_set]
    to_remove = [uri for uri in current if uri not in desired_set]

    actions: List[str] = []
    if current_name != name:
        actions.append(f"rename '{current_name}' -> '{name}'")
    if to_add or to_remove:
        actions.append(f"add {len(to_add)}, remove {len(to_remove)}")

    if not actions:
        print(f"  {name}: up to date ({len(uris)} tracks)")
        return "unchanged"

    verb = "would update" if dry_run else "update"
    print(f"  {name}: {verb} - {'; '.join(actions)} ({len(uris)} tracks total)")
    if dry_run:
        return "would update"

    if current_name != name:
        # The rename call refreshes the description too
        sp.playlist_change_details(playlist_id, name=name, description=description)
    for chunk in batched(to_add):
        sp.playlist_add_items(playlist_id, chunk)
    # remove_all_occurrences keeps a hand-edited duplicate from surviving
    for chunk in batched(to_remove):
        sp.playlist_remove_all_occurrences_of_items(playlist_id, chunk)
    if current_name == name:
        sp.playlist_change_details(playlist_id, description=description)
    return "updated"


def main() -> None:
    """Main function."""
    parser = argparse.ArgumentParser(
        description=(
            "Sync one private Spotify playlist per lyrics-detected language "
            "(named 'Lang: <code> (<Language>)', e.g. 'Lang: fr (French)')."
        )
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"SQLite database to read (default: {DEFAULT_DB.name})",
    )
    parser.add_argument(
        "--min-tracks",
        type=int,
        default=2,
        help="Minimum tracks for a language to get a playlist (default: 2)",
    )
    parser.add_argument(
        "--include-english",
        action="store_true",
        help="Also sync the 'en' bucket (~560 tracks, the baseline)",
    )
    parser.add_argument(
        "--include-low-confidence",
        action="store_true",
        help=(
            "Also include low-confidence detections (short, repetitive or "
            "unsure lyrics); skipped by default"
        ),
    )
    parser.add_argument(
        "--languages",
        type=str,
        default=None,
        help=(
            "Comma-separated language codes to restrict to, e.g. 'fr,pt'. "
            "Still subject to the other filters."
        ),
    )
    instrumental = parser.add_mutually_exclusive_group()
    instrumental.add_argument(
        "--skip-instrumental",
        action="store_true",
        help=f"Do not sync the '{INSTRUMENTAL_PLAYLIST_NAME}' playlist",
    )
    instrumental.add_argument(
        "--instrumental-only",
        action="store_true",
        help=(
            f"Sync only the '{INSTRUMENTAL_PLAYLIST_NAME}' playlist, no "
            "language playlists"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Show what would happen without writing to Spotify (still "
            "authenticates and reads current playlists)"
        ),
    )
    args = parser.parse_args()

    if not args.db.exists():
        print(f"Error: database not found: {args.db}", file=sys.stderr)
        print("Run 'just fetch-lyrics' and 'just detect-languages' first.", file=sys.stderr)
        sys.exit(1)

    env_path = load_env_file()
    missing = [name for name in REQUIRED_ENV if not os.environ.get(name)]
    if missing:
        print(
            f"Error: missing Spotify credentials: {', '.join(missing)}",
            file=sys.stderr,
        )
        print(
            "Create an app at https://developer.spotify.com/dashboard (Web "
            "API, redirect URI http://127.0.0.1:8888/callback) and put "
            "SPOTIPY_CLIENT_ID, SPOTIPY_CLIENT_SECRET and "
            "SPOTIPY_REDIRECT_URI in .env.",
            file=sys.stderr,
        )
        sys.exit(1)

    languages_filter: Optional[Set[str]] = None
    if args.languages is not None:
        languages_filter = {
            code.strip() for code in args.languages.split(",") if code.strip()
        }

    print("Spotify Language Playlists")
    print("=" * 50)
    print(f"Database: {args.db}")
    if env_path:
        print(f"Credentials: {env_path}")
    if args.dry_run:
        print("DRY RUN - nothing will be written to Spotify")
    print()

    with sqlite3.connect(args.db) as conn:
        has_languages = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
            "AND name='track_languages'"
        ).fetchone()[0]
        if not has_languages:
            print("Error: track_languages table missing from lyrics.db", file=sys.stderr)
            print("Run 'just detect-languages' first.", file=sys.stderr)
            sys.exit(1)
        groups: Dict[str, Dict[str, Any]] = {}
        if not args.instrumental_only:
            groups = build_language_groups(
                conn,
                args.min_tracks,
                args.include_english,
                args.include_low_confidence,
                languages_filter,
            )
        instrumental_uris: List[str] = []
        if not args.skip_instrumental:
            instrumental_uris = build_instrumental_uris(conn)

    if not groups and not instrumental_uris:
        print(
            f"No languages with at least {args.min_tracks} tracks passed the "
            "filters and no instrumental tracks - nothing to do."
        )
        return

    if not args.instrumental_only:
        print(f"Languages to sync (min {args.min_tracks} tracks):")
        for code, group in groups.items():
            note = ""
            if group["excluded_low"]:
                note = (
                    f" (+{group['excluded_low']} low-confidence excluded)"
                )
            print(f"  {code}: {len(group['uris'])} tracks{note}")
        if not groups:
            print("  (none passed the filters)")
    if instrumental_uris:
        print(f"{INSTRUMENTAL_PLAYLIST_NAME}: {len(instrumental_uris)} tracks")
    print()

    print("Authenticating with Spotify (browser consent on first run)...")
    sp = spotipy.Spotify(
        auth_manager=SpotifyOAuth(
            scope=SCOPE,
            cache_handler=CacheFileHandler(cache_path=str(TOKEN_CACHE)),
        )
    )
    me = sp.current_user()
    user_id = me["id"]
    print(f"Signed in as {me.get('display_name') or user_id}")
    print()

    own = fetch_own_playlists(sp, user_id)
    by_code = index_by_code(own)

    # (name, description source, description link, uris, existing
    # playlist) per sync target
    targets: List[
        Tuple[str, str, str, List[str], Optional[Tuple[str, str]]]
    ] = [
        (
            playlist_name(code),
            "lyrics-based language detection",
            LANGUAGE_PLAYLIST_LINK,
            group["uris"],
            by_code.get(code),
        )
        for code, group in groups.items()
    ]
    if instrumental_uris:
        targets.append(
            (
                INSTRUMENTAL_PLAYLIST_NAME,
                "LRCLIB instrumental flags",
                INSTRUMENTAL_PLAYLIST_LINK,
                instrumental_uris,
                find_instrumental_playlist(own),
            )
        )

    print("Plan:")
    stats: Dict[str, int] = {}
    failures = 0
    for name, source, link, uris, existing_entry in targets:
        try:
            outcome = sync_playlist(
                sp, name, source, link, uris, existing_entry, args.dry_run
            )
        except (SpotifyException, requests.RequestException) as e:
            # spotipy raises SpotifyException for HTTP failures, but
            # network-level errors (timeouts) surface as requests errors
            if isinstance(e, SpotifyException):
                detail = f"{e.http_status} {e.msg}"
            else:
                detail = f"network error: {e}"
            print(
                f"  {name}: FAILED - {detail}; re-run to finish any "
                "partially created or filled playlist"
            )
            failures += 1
            continue
        stats[outcome] = stats.get(outcome, 0) + 1

    # A Lang: playlist whose language is not in today's plan (fell below
    # the threshold or out of the filters) is left untouched, never emptied
    stale = sorted(
        current_name
        for lang_code, (_, current_name) in by_code.items()
        if lang_code not in groups and not args.instrumental_only
    )
    if stale:
        print()
        print(
            f"Note: existing but not in today's plan (left untouched): "
            f"{', '.join(stale)}"
        )

    print()
    print("=" * 50)
    summary = ", ".join(f"{count} {label}" for label, count in stats.items())
    print(f"Result: {summary or 'nothing'}")
    if failures:
        print(
            f"{failures} playlist(s) failed - re-run to retry; Spotify "
            "rate limits reset quickly"
        )
        sys.exit(1)
    print()
    print(
        "Playlists are private. In Spotify set any of them public if you "
        "want to share; the script can still update them."
    )


if __name__ == "__main__":
    main()
