"""
Import the Berean Standard Bible (BSB) New Testament into greek_nt.db as the
English version shown beside the Greek.

The BSB was dedicated to the public domain on 30 April 2023
(https://berean.bible/terms.htm). The text is stored verbatim: the publisher
asks that altered texts not carry the Berean name.

Run this to add the BSB to an existing database:
    python import_bsb.py            # downloads bsb.txt
    python import_bsb.py bsb.txt    # uses a copy already downloaded

Or it will be called automatically by setup_database.py for new installs.
Re-running it replaces the BSB rows; it never duplicates them.
"""

import hashlib
import os
import re
import sqlite3
import sys
import urllib.request
from datetime import date

BSB_URL = "https://bereanbible.com/bsb.txt"
DATABASE = "greek_nt.db"

SOURCE = {
    "id": "bsb",
    "name": "Berean Standard Bible",
    "kind": "bible",
    "language": "en",
    "license": "Public domain (dedicated 30 April 2023)",
    "source_url": BSB_URL,
}

# BSB verses numbered differently from the SBLGNT, as
# (book_code, chapter, verse) -> (canon_book_code, canon_chapter, canon_verse).
# The alignment table in spec.md (phase 2) explains each one.
VERSE_MAP = [
    (("05", 19, 41), ("05", 19, 40)),
    (("08", 13, 13), ("08", 13, 12)),
    (("08", 13, 14), ("08", 13, 13)),
]

# Differences that remain after VERSE_MAP and are expected (spec.md, phase 2).
EXPECTED_ENGLISH_ONLY = {("04", 7, 53), *(("04", 8, v) for v in range(1, 12)),
                         ("06", 16, 25), ("06", 16, 26), ("06", 16, 27)}
EXPECTED_GREEK_ONLY = {("06", 16, 24), ("25", 1, 15), ("27", 12, 18)}

# "Matthew 17:20<tab>text". A reference with no text is a verse the BSB omits.
LINE = re.compile(r"^(.+?) (\d+):(\d+)\t(.*)$")


def download_bsb() -> bytes:
    """Download bsb.txt and return its bytes."""
    print(f"Downloading the Berean Standard Bible ({BSB_URL})...")
    try:
        # urllib, not requests: bereanbible.com's certificate chain verifies against the
        # operating system's store but not against the certifi bundle requests uses.
        with urllib.request.urlopen(BSB_URL, timeout=60) as response:
            raw = response.read()
        print(f"  [OK] Downloaded {len(raw):,} bytes")
        return raw
    except Exception as e:
        print(f"  [ERROR] {e}")
        return b""


def parse_bsb(text: str) -> list:
    """Return (book name, chapter, verse, text) for every verse line, in file order."""
    verses = []
    for line in text.splitlines():
        m = LINE.match(line)
        if m:
            verses.append((m.group(1), int(m.group(2)), int(m.group(3)), m.group(4).strip()))
    return verses


def normalize_book_name(name: str) -> str:
    return name.replace(" ", "").lower()


def nt_rows(verses: list, conn: sqlite3.Connection) -> list:
    """
    Map the New Testament part of the file onto books.book_code.
    Returns (book_code, chapter, verse, text) rows, skipping omitted verses.
    Raises ValueError, naming every book that does not map, rather than skipping it.
    """
    codes = {normalize_book_name(name): code for code, name in
             conn.execute("SELECT book_code, book_name FROM books WHERE corpus = 'NT'")}
    if not codes:
        raise ValueError("The database has no NT books. Run setup_database.py first.")

    start = next((i for i, v in enumerate(verses) if v[0] == "Matthew"), None)
    if start is None:
        raise ValueError("No New Testament found: the file has no Matthew.")

    rows, unmapped, found = [], [], set()
    for name, chapter, verse, text in verses[start:]:
        code = codes.get(normalize_book_name(name))
        if code is None:
            if name not in unmapped:
                unmapped.append(name)
            continue
        found.add(code)
        if text:
            rows.append((code, chapter, verse, text))

    problems = [f"Book name not in books.book_name: {name!r}" for name in unmapped]
    problems += [f"NT book {code} is missing from the file" for code in sorted(set(codes.values()) - found)]
    if problems:
        raise ValueError("\n".join(problems))
    return rows


def create_version_tables(conn: sqlite3.Connection):
    """Create the tables phase 2 of spec.md adds, if they don't already exist."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS sources (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            language TEXT NOT NULL,
            license TEXT NOT NULL,
            source_url TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS version_verses (
            source_id TEXT NOT NULL,
            book_code TEXT NOT NULL,
            chapter INTEGER NOT NULL,
            verse INTEGER NOT NULL,
            text TEXT NOT NULL,
            PRIMARY KEY (source_id, book_code, chapter, verse)
        );

        CREATE TABLE IF NOT EXISTS verse_map (
            source_id TEXT NOT NULL,
            book_code TEXT NOT NULL,
            chapter INTEGER NOT NULL,
            verse INTEGER NOT NULL,
            canon_book_code TEXT NOT NULL,
            canon_chapter INTEGER NOT NULL,
            canon_verse INTEGER NOT NULL,
            PRIMARY KEY (source_id, book_code, chapter, verse)
        );

        CREATE INDEX IF NOT EXISTS idx_verse_map_canon
            ON verse_map(source_id, canon_book_code, canon_chapter, canon_verse);

        CREATE VIRTUAL TABLE IF NOT EXISTS version_fts USING fts5(
            text,
            content = 'version_verses',
            content_rowid = 'rowid',
            tokenize = 'unicode61 remove_diacritics 2'
        );
    """)


def populate_bsb(conn: sqlite3.Connection, rows: list):
    """Replace the BSB's source row, verses, and verse map, and rebuild the English search index, in one transaction."""
    sid = SOURCE["id"]
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO sources (id, name, kind, language, license, source_url) VALUES (?, ?, ?, ?, ?, ?)",
            (sid, SOURCE["name"], SOURCE["kind"], SOURCE["language"], SOURCE["license"], SOURCE["source_url"]),
        )
        conn.execute("DELETE FROM version_verses WHERE source_id = ?", (sid,))
        conn.executemany(
            "INSERT INTO version_verses (source_id, book_code, chapter, verse, text) VALUES (?, ?, ?, ?, ?)",
            [(sid, *row) for row in rows],
        )
        conn.execute("DELETE FROM verse_map WHERE source_id = ?", (sid,))
        conn.executemany(
            "INSERT INTO verse_map (source_id, book_code, chapter, verse, canon_book_code, canon_chapter, canon_verse)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(sid, *src, *canon) for src, canon in VERSE_MAP],
        )
        # The index reads version_verses by rowid, which the delete and insert above renumber.
        conn.execute("INSERT INTO version_fts(version_fts) VALUES ('rebuild')")


def alignment_problems(conn: sqlite3.Connection) -> list:
    """Compare the imported verses with the Greek in words. Returns differences not in the spec's table."""
    greek = set(conn.execute("SELECT DISTINCT book_code, chapter, verse FROM words WHERE corpus = 'NT'"))
    english = set(conn.execute("""
        SELECT COALESCE(m.canon_book_code, v.book_code),
               COALESCE(m.canon_chapter, v.chapter),
               COALESCE(m.canon_verse, v.verse)
        FROM version_verses v
        LEFT JOIN verse_map m
          ON m.source_id = v.source_id AND m.book_code = v.book_code
         AND m.chapter = v.chapter AND m.verse = v.verse
        WHERE v.source_id = ?
    """, (SOURCE["id"],)))

    def ref(key):
        return f"{key[0]} {key[1]}:{key[2]}"

    problems = [f"English with no Greek: {ref(k)}" for k in sorted(english - greek - EXPECTED_ENGLISH_ONLY)]
    problems += [f"Greek with no English: {ref(k)}" for k in sorted(greek - english - EXPECTED_GREEK_ONLY)]
    return problems


def import_bsb(conn: sqlite3.Connection, raw: bytes) -> int:
    """Import bsb.txt bytes. Returns the number of verses stored. Raises ValueError on unmapped books."""
    print(f"  bsb.txt SHA-256 {hashlib.sha256(raw).hexdigest()}, read {date.today().isoformat()}")
    rows = nt_rows(parse_bsb(raw.decode("utf-8-sig")), conn)
    create_version_tables(conn)
    populate_bsb(conn, rows)

    problems = alignment_problems(conn)
    if problems:
        print(f"  [WARN] {len(problems)} differences from the Greek are not in spec.md's alignment table:")
        for problem in problems:
            print(f"    {problem}")
    else:
        print("  [OK] Verse alignment matches spec.md")
    return len(rows)


def main():
    print("=" * 60)
    print("Berean Standard Bible Import")
    print("=" * 60)
    print()

    if not os.path.exists(DATABASE):
        print(f"Error: {DATABASE} not found.")
        print("Please run 'python setup_database.py' first.")
        sys.exit(1)

    if len(sys.argv) > 1:
        with open(sys.argv[1], "rb") as f:
            raw = f.read()
        print(f"Reading {sys.argv[1]}")
    else:
        raw = download_bsb()
    if not raw:
        print("Failed to download the BSB. Aborting.")
        sys.exit(1)

    conn = sqlite3.connect(DATABASE)
    try:
        count = import_bsb(conn, raw)
    except ValueError as e:
        print("[ERROR] Import stopped; nothing was changed:")
        print(e)
        sys.exit(1)
    finally:
        conn.close()

    print(f"  [OK] Imported {count:,} BSB New Testament verses")
    print()
    print("=" * 60)
    print("BSB import complete!")
    print("=" * 60)


if __name__ == "__main__":
    main()
