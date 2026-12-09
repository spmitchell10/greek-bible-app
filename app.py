"""
Flask web application for Greek New Testament Bible Study.
Provides linguistic syntax querying capabilities.
"""

from flask import Flask, render_template, request, jsonify
import sqlite3
from typing import List, Dict, Any
from collections import defaultdict
import os
import re
from query_parser import parse_query, execute_query, format_search_help, english_fts_query, EnglishSearchError
from relative_search import parse_verse_reference, get_verse_words, search_by_lemmas, get_verse_context
from inference_search import get_verse_pattern, search_by_pattern
from inference_search import get_verse_text as get_verse_text_with_corpus

app = Flask(__name__)
DATABASE = "greek_nt.db"

ENGLISH_NEEDS_BSB = "English search needs the BSB. Run python import_bsb.py."
ENGLISH_NT_ONLY = "English search covers the New Testament only."
ENGLISH_LIMIT = 500


def get_db():
    """Get database connection."""
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def format_reference(book_code: str, chapter: int, verse: int) -> str:
    """Format a verse reference."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT book_abbrev FROM books WHERE book_code = ?", (book_code,))
    result = cursor.fetchone()
    conn.close()
    
    if result:
        return f"{result['book_abbrev']} {chapter}:{verse}"
    return f"{book_code} {chapter}:{verse}"


def get_verse_text(book_code: str, chapter: int, verse: int) -> str:
    """Get the full Greek text of a verse."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT word FROM words
        WHERE book_code = ? AND chapter = ? AND verse = ?
        ORDER BY word_position
    """, (book_code, chapter, verse))
    
    words = [row["word"] for row in cursor.fetchall()]
    conn.close()
    return " ".join(words)


def get_verse_tokens(conn, book_code: str, chapter: int, verse: int, corpus: str = None) -> List[Dict[str, Any]]:
    """Get every token of a verse with its id, so the frontend can inspect each word."""
    sql = """
        SELECT id, word, lemma, pos, corpus FROM words
        WHERE book_code = ? AND chapter = ? AND verse = ?
    """
    params = [book_code, chapter, verse]
    if corpus:
        sql += " AND corpus = ?"
        params.append(corpus)
    sql += " ORDER BY word_position"
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone() is not None


def bible_source(conn, source_id):
    """Return source_id if it names an imported Bible version, otherwise None."""
    if not source_id or not table_exists(conn, "sources"):
        return None
    row = conn.execute(
        "SELECT id FROM sources WHERE id = ? AND kind = 'bible'", (source_id,)
    ).fetchone()
    return row["id"] if row else None


def version_verses(conn, source_id: str, book_code: str, chapter: int, verse: int = None) -> List[Dict[str, Any]]:
    """
    The verses of a version that sit beside a canonical (Greek) chapter, or one verse of it.
    A verse with a verse_map row sits beside the verse it maps to; any other verse sits
    beside the verse with its own number. Each row keeps the version's own chapter and verse.
    """
    own_verse = "AND v.verse = ?" if verse is not None else ""
    canon_verse = "AND m.canon_verse = ?" if verse is not None else ""
    extra = [verse] if verse is not None else []
    rows = conn.execute(f"""
        SELECT v.chapter, v.verse, v.text, v.verse AS canon_verse
        FROM version_verses v
        WHERE v.source_id = ? AND v.book_code = ? AND v.chapter = ? {own_verse}
          AND NOT EXISTS (
              SELECT 1 FROM verse_map m
              WHERE m.source_id = v.source_id AND m.book_code = v.book_code
                AND m.chapter = v.chapter AND m.verse = v.verse)
        UNION ALL
        SELECT v.chapter, v.verse, v.text, m.canon_verse
        FROM verse_map m
        JOIN version_verses v
          ON v.source_id = m.source_id AND v.book_code = m.book_code
         AND v.chapter = m.chapter AND v.verse = m.verse
        WHERE m.source_id = ? AND m.canon_book_code = ? AND m.canon_chapter = ? {canon_verse}
        ORDER BY canon_verse, chapter, verse
    """, [source_id, book_code, chapter, *extra, source_id, book_code, chapter, *extra]).fetchall()
    return [dict(row) for row in rows]


@app.route("/")
def index():
    """Main page."""
    return render_template("index.html")


@app.route("/api/books")
def get_books():
    """Get list of all books."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT book_code, book_name, book_abbrev, corpus FROM books ORDER BY book_code")
    books = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(books)


@app.route("/api/search", methods=["POST"])
def search():
    """
    Search the Greek NT based on linguistic criteria.
    Accepts JSON with search parameters.
    """
    data = request.json
    
    # Build query dynamically based on provided criteria
    query = "SELECT DISTINCT book_code, chapter, verse, word, lemma, morph_code, pos, tense, voice, mood, case_value, number, gender FROM words WHERE 1=1"
    params = []
    
    # Text search (word or lemma)
    if data.get("text"):
        query += " AND (word LIKE ? OR lemma LIKE ?)"
        search_term = f"%{data['text']}%"
        params.extend([search_term, search_term])
    
    # Lemma search (exact)
    if data.get("lemma"):
        query += " AND lemma = ?"
        params.append(data["lemma"])
    
    # Part of speech
    if data.get("pos"):
        query += " AND pos = ?"
        params.append(data["pos"])
    
    # Tense
    if data.get("tense"):
        query += " AND tense = ?"
        params.append(data["tense"])
    
    # Voice
    if data.get("voice"):
        query += " AND voice = ?"
        params.append(data["voice"])
    
    # Mood
    if data.get("mood"):
        query += " AND mood = ?"
        params.append(data["mood"])
    
    # Case
    if data.get("case"):
        query += " AND case_value = ?"
        params.append(data["case"])
    
    # Number
    if data.get("number"):
        query += " AND number = ?"
        params.append(data["number"])
    
    # Gender
    if data.get("gender"):
        query += " AND gender = ?"
        params.append(data["gender"])
    
    # Person
    if data.get("person"):
        query += " AND person = ?"
        params.append(data["person"])
    
    # Book filter
    if data.get("book"):
        query += " AND book_code = ?"
        params.append(data["book"])
    
    # Add ordering and limit
    query += " ORDER BY book_code, chapter, verse LIMIT 500"
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(query, params)
    
    results = []
    seen_verses = set()
    
    for row in cursor.fetchall():
        verse_key = (row["book_code"], row["chapter"], row["verse"])
        
        result = {
            "reference": format_reference(row["book_code"], row["chapter"], row["verse"]),
            "book_code": row["book_code"],
            "chapter": row["chapter"],
            "verse": row["verse"],
            "word": row["word"],
            "lemma": row["lemma"],
            "morph_code": row["morph_code"],
            "pos": row["pos"],
            "tense": row["tense"],
            "voice": row["voice"],
            "mood": row["mood"],
            "case": row["case_value"],
            "number": row["number"],
            "gender": row["gender"],
        }
        
        # Add full verse text if we haven't seen this verse yet
        if verse_key not in seen_verses:
            result["verse_text"] = get_verse_text(row["book_code"], row["chapter"], row["verse"])
            seen_verses.add(verse_key)
        
        results.append(result)
    
    conn.close()
    
    return jsonify({
        "results": results,
        "count": len(results),
        "limited": len(results) >= 500
    })


@app.route("/api/stats")
def get_stats():
    """Get database statistics."""
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute("SELECT COUNT(*) as count FROM words")
    total_words = cursor.fetchone()["count"]
    
    cursor.execute("SELECT COUNT(DISTINCT lemma) as count FROM words")
    unique_lemmas = cursor.fetchone()["count"]
    
    cursor.execute("SELECT COUNT(*) as count FROM books")
    total_books = cursor.fetchone()["count"]
    
    conn.close()
    
    return jsonify({
        "total_words": total_words,
        "unique_lemmas": unique_lemmas,
        "total_books": total_books
    })


@app.route("/api/morphology/options")
def get_morphology_options():
    """Get available morphological options for dropdowns."""
    conn = get_db()
    cursor = conn.cursor()
    
    options = {}
    
    # Get unique values for each morphological category
    categories = ["pos", "tense", "voice", "mood", "case_value", "number", "gender", "person"]
    
    for category in categories:
        cursor.execute(f"SELECT DISTINCT {category} FROM words WHERE {category} IS NOT NULL ORDER BY {category}")
        options[category.replace("_value", "")] = [row[category] for row in cursor.fetchall()]
    
    conn.close()
    
    return jsonify(options)


@app.route("/api/advanced-search", methods=["POST"])
def advanced_search():
    """
    Advanced search using custom query syntax.
    
    Examples:
    - *λόγος@Nsg
    - *[article] & λόγος@Nsg W2
    - *εἰμί@VaAI3s

    Optional "version": a Bible source id (see /api/sources). Each NT verse in the
    results then carries "english", that version's verses beside it.
    """
    data = request.json
    query_string = data.get("query", "").strip()
    corpora = data.get("corpora", ["NT"])  # Default to NT if not specified
    version = data.get("version")
    
    if not query_string:
        return jsonify({"results": [], "count": 0, "error": "No query provided"})
    
    if not corpora or len(corpora) == 0:
        return jsonify({"results": [], "count": 0, "error": "No corpus selected"})
    
    try:
        # Parse the query
        try:
            query = parse_query(query_string)
        except EnglishSearchError as e:
            return english_error(str(e))

        if query.language == "en":
            return handle_english_search(query, corpora, version)
        
        # Check if it's a relative search
        if query.is_relative_search:
            # Handle relative search
            return handle_relative_search(query.relative_verse_ref, corpora, data.get("lemmas"), query.book_codes, version)
        
        if query.is_inference_search:
            # Handle inference search
            return handle_inference_search(query.inference_verse_ref, corpora, query.book_codes, version)
        
        # Execute the query with corpus filtering
        conn = get_db()
        version = bible_source(conn, version)
        results = execute_query(conn, query, corpora)
        
        # Add verse references and full verse text
        formatted_results = []
        seen_verses = set()
        
        for result in results:
            verse_key = (result["book_code"], result["chapter"], result["verse"])
            
            # Add reference
            result["reference"] = format_reference(
                result["book_code"], 
                result["chapter"], 
                result["verse"]
            )
            
            # Add full verse text and tokens if we haven't seen this verse yet
            if verse_key not in seen_verses:
                tokens = get_verse_tokens(conn, *verse_key)
                result["verse_text"] = " ".join(t["word"] for t in tokens)
                result["verse_tokens"] = tokens
                result["corpus"] = tokens[0]["corpus"] if tokens else None
                if version and result["corpus"] == "NT":
                    result["english"] = version_verses(conn, version, *verse_key)
                seen_verses.add(verse_key)
            
            formatted_results.append(result)
        
        conn.close()
        
        return jsonify({
            "results": formatted_results,
            "count": len(formatted_results),
            "limited": len(formatted_results) >= 500,
            "query": str(query)
        })
        
    except Exception as e:
        return jsonify({
            "results": [],
            "count": 0,
            "error": str(e)
        }), 400


def english_error(message):
    """An English-search problem. is_english_search lets the client show it even for bare words."""
    return jsonify({"results": [], "count": 0, "error": message, "is_english_search": True}), 400


def marked_segments(marked: str) -> List[List[Any]]:
    """Split FTS5 highlight() output, matches wrapped in \\x01 and \\x02, into [text, is_match] pairs."""
    segments = []
    for i, part in enumerate(re.split("[\x01\x02]", marked)):
        if part:
            segments.append([part, i % 2 == 1])
    return segments


def handle_english_search(query, corpora, version):
    """
    Search the English version through version_fts. One result per matching verse of that
    version, placed at the canonical Greek verse it sits beside (through verse_map).
    """
    if "NT" not in corpora:
        return english_error(ENGLISH_NT_ONLY)

    conn = get_db()
    try:
        version = bible_source(conn, version)
        if not version or not table_exists(conn, "version_fts"):
            return english_error(ENGLISH_NEEDS_BSB)

        book_filter = ""
        params = [english_fts_query(query), version]
        if query.book_codes:
            book_filter = f"AND v.book_code IN ({','.join('?' * len(query.book_codes))})"
            params.extend(query.book_codes)

        try:
            rows = conn.execute(f"""
                SELECT v.book_code, v.chapter, v.verse, v.text,
                       highlight(version_fts, 0, char(1), char(2)) AS marked,
                       COALESCE(m.canon_book_code, v.book_code) AS canon_book,
                       COALESCE(m.canon_chapter, v.chapter) AS canon_chapter,
                       COALESCE(m.canon_verse, v.verse) AS canon_verse,
                       b.book_abbrev
                FROM version_fts
                JOIN version_verses v ON v.rowid = version_fts.rowid
                LEFT JOIN verse_map m
                  ON m.source_id = v.source_id AND m.book_code = v.book_code
                 AND m.chapter = v.chapter AND m.verse = v.verse
                JOIN books b ON b.book_code = v.book_code AND b.corpus = 'NT'
                WHERE version_fts MATCH ? AND v.source_id = ? {book_filter}
                ORDER BY v.book_code, v.chapter, v.verse
                LIMIT {ENGLISH_LIMIT + 1}
            """, params).fetchall()
        except sqlite3.OperationalError:
            return english_error("Could not read that English search.")

        results = []
        for row in rows[:ENGLISH_LIMIT]:
            tokens = get_verse_tokens(conn, row["canon_book"], row["canon_chapter"], row["canon_verse"], "NT")
            results.append({
                "reference": f"{row['book_abbrev']} {row['chapter']}:{row['verse']}",
                "greek_reference": f"{row['book_abbrev']} {row['canon_chapter']}:{row['canon_verse']}",
                "book_code": row["canon_book"],
                "chapter": row["canon_chapter"],
                "verse": row["canon_verse"],
                "corpus": "NT",
                "verse_tokens": tokens,
                "english": [{
                    "chapter": row["chapter"],
                    "verse": row["verse"],
                    "canon_verse": row["canon_verse"],
                    "text": row["text"],
                    "segments": marked_segments(row["marked"]),
                }],
            })
    finally:
        conn.close()

    return jsonify({
        "is_english_search": True,
        "results": results,
        "count": len(results),
        "limited": len(rows) > ENGLISH_LIMIT,
        "query": str(query),
    })


def handle_relative_search(verse_reference, corpora, provided_lemmas=None, book_codes=None, version=None):
    """
    Handle a relative search request.
    Extracted as a separate function so it can be called from both
    advanced search and the dedicated relative search endpoint.
    
    Args:
        verse_reference: Verse reference string (e.g., "Rom. 8:1")
        corpora: List of corpora to search
        provided_lemmas: Optional pre-selected lemmas for re-search
        book_codes: Optional list of book codes to filter results
        version: Optional Bible source id; NT results then carry "english"
    """
    try:
        # Parse the verse reference
        book_code, chapter, verse = parse_verse_reference(verse_reference)
        
        # Get connection
        conn = get_db()
        version = bible_source(conn, version)
        
        # If lemmas are provided, use them (for re-search)
        # Otherwise, get all words from the source verse
        if provided_lemmas:
            lemmas = provided_lemmas
        else:
            lemmas = get_verse_words(conn, book_code, chapter, verse)
        
        if not lemmas:
            return jsonify({
                "error": "No words found in source verse",
                "source_verse": verse_reference,
                "is_relative_search": True
            }), 404
        
        # Get the source verse text
        source_corpus = conn.execute(
            "SELECT corpus FROM words WHERE book_code = ? AND chapter = ? AND verse = ? LIMIT 1",
            (book_code, chapter, verse)
        ).fetchone()
        
        if not source_corpus:
            return jsonify({
                "error": f"Verse not found: {verse_reference}",
                "is_relative_search": True
            }), 404
        
        source_corpus = source_corpus[0]
        source_text = get_verse_context(conn, book_code, chapter, verse, source_corpus)
        
        # Get book name
        book_name = conn.execute(
            "SELECT book_name FROM books WHERE book_code = ? AND corpus = ?",
            (book_code, source_corpus)
        ).fetchone()[0]
        
        # Search for similar verses
        results = search_by_lemmas(
            conn,
            lemmas,
            book_code,
            chapter,
            verse,
            corpora,
            book_codes
        )
        
        # Format results with references
        for result in results:
            result["reference"] = f"{result['book_name']} {result['chapter']}:{result['verse']}"
        for result in results[:100]:
            result["verse_tokens"] = get_verse_tokens(
                conn, result["book_code"], result["chapter"], result["verse"], result["corpus"]
            )
            if version and result["corpus"] == "NT":
                result["english"] = version_verses(conn, version, result["book_code"], result["chapter"], result["verse"])
        
        source_tokens = get_verse_tokens(conn, book_code, chapter, verse, source_corpus)
        conn.close()
        
        # Return results with source verse info and flag
        return jsonify({
            "is_relative_search": True,
            "source_verse": {
                "reference": f"{book_name} {chapter}:{verse}",
                "text": source_text,
                "verse_tokens": source_tokens,
                "book_code": book_code,
                "chapter": chapter,
                "verse": verse,
                "corpus": source_corpus,
                "words": lemmas  # Include all words for checkbox UI
            },
            "results": results[:100],  # Limit to top 100 results
            "count": len(results[:100]),
            "total_matches": len(results),
            "limited": len(results) > 100
        })
        
    except ValueError as e:
        return jsonify({"error": str(e), "is_relative_search": True}), 400
    except Exception as e:
        return jsonify({"error": f"Search error: {str(e)}", "is_relative_search": True}), 500


def handle_inference_search(verse_reference, corpora, book_codes=None, version=None):
    """
    Handle an inference search request.
    Finds verses with similar syntactic structure to the source verse.
    
    Args:
        verse_reference: Verse reference string (e.g., "Rom. 8:1")
        corpora: List of corpora to search
        book_codes: Optional list of book codes to filter results
        version: Optional Bible source id; NT results then carry "english"
    """
    try:
        # Parse the verse reference
        from inference_search import parse_verse_reference as inf_parse_verse_reference
        book_code, chapter, verse = inf_parse_verse_reference(verse_reference)
        
        # Get connection
        conn = get_db()
        version = bible_source(conn, version)
        
        # Determine which corpus the source verse is from
        source_corpus = conn.execute(
            "SELECT corpus FROM words WHERE book_code = ? AND chapter = ? AND verse = ? LIMIT 1",
            (book_code, chapter, verse)
        ).fetchone()
        
        if not source_corpus:
            return jsonify({
                "error": f"Verse not found: {verse_reference}",
                "is_inference_search": True
            }), 404
        
        source_corpus = source_corpus[0]
        
        # Get the grammatical pattern of the source verse
        source_pattern = get_verse_pattern(conn, book_code, chapter, verse, source_corpus)
        
        if not source_pattern:
            return jsonify({
                "error": "No pattern found in source verse",
                "source_verse": verse_reference,
                "is_inference_search": True
            }), 404
        
        # Get the source verse text and words with POS
        source_text = get_verse_text_with_corpus(conn, book_code, chapter, verse, source_corpus)
        
        # Get source verse words with POS for highlighting
        source_words_data = conn.execute(
            "SELECT word, pos FROM words WHERE book_code = ? AND chapter = ? AND verse = ? AND corpus = ? ORDER BY word_position",
            (book_code, chapter, verse, source_corpus)
        ).fetchall()
        source_words = [{'word': word, 'pos': pos if pos else 'unknown'} for word, pos in source_words_data]
        
        # Get book name
        book_name = conn.execute(
            "SELECT book_name FROM books WHERE book_code = ? AND corpus = ?",
            (book_code, source_corpus)
        ).fetchone()[0]
        
        # Search for verses with similar patterns
        results = search_by_pattern(
            conn,
            source_pattern,
            book_code,
            chapter,
            verse,
            corpora,
            min_similarity=0.6,  # 60% similarity threshold
            include_morphology=False,  # Start with just POS matching
            max_results=100,
            book_codes=book_codes
        )
        
        # Format results with references
        for result in results:
            result["reference"] = f"{result['book_name']} {result['chapter']}:{result['verse']}"
            result["verse_tokens"] = get_verse_tokens(
                conn, result["book_code"], result["chapter"], result["verse"], result["corpus"]
            )
            if version and result["corpus"] == "NT":
                result["english"] = version_verses(conn, version, result["book_code"], result["chapter"], result["verse"])
        
        source_tokens = get_verse_tokens(conn, book_code, chapter, verse, source_corpus)
        conn.close()
        
        # Return results with source verse info and pattern
        return jsonify({
            "is_inference_search": True,
            "source_verse": {
                "reference": f"{book_name} {chapter}:{verse}",
                "text": source_text,
                "verse_tokens": source_tokens,
                "words": source_words,  # Array of {word, pos} for highlighting
                "book_code": book_code,
                "chapter": chapter,
                "verse": verse,
                "corpus": source_corpus,
                "pattern": [p['pattern_str'] for p in source_pattern],  # Pattern strings
                "pattern_objects": source_pattern  # Full pattern with POS details
            },
            "results": results,
            "count": len(results),
            "total_matches": len(results)
        })
        
    except ValueError as e:
        return jsonify({"error": str(e), "is_inference_search": True}), 400
    except Exception as e:
        return jsonify({"error": f"Search error: {str(e)}", "is_inference_search": True}), 500


@app.route("/api/relative-search", methods=["POST"])
def relative_search():
    """
    Search for verses with similar vocabulary to a given source verse.
    Expects JSON: {
        "verse_reference": "Rom. 8:1",
        "corpora": ["NT", "LXX"],
        "lemmas": [{"lemma": "λόγος", "pos": "noun", "weight": 3}, ...]  // optional for re-search
    }
    """
    data = request.json
    verse_reference = data.get("verse_reference", "").strip()
    corpora = data.get("corpora", ["NT"])
    provided_lemmas = data.get("lemmas")  # For re-search with selected words
    
    if not verse_reference:
        return jsonify({"error": "No verse reference provided"}), 400
    
    try:
        # Parse the verse reference
        book_code, chapter, verse = parse_verse_reference(verse_reference)
        
        # Get connection
        conn = get_db()
        
        # If lemmas are provided, use them (for re-search)
        # Otherwise, get all words from the source verse
        if provided_lemmas:
            lemmas = provided_lemmas
        else:
            lemmas = get_verse_words(conn, book_code, chapter, verse)
        
        if not lemmas:
            return jsonify({
                "error": "No words found in source verse",
                "source_verse": verse_reference
            }), 404
        
        # Get the source verse text
        source_corpus = conn.execute(
            "SELECT corpus FROM words WHERE book_code = ? AND chapter = ? AND verse = ? LIMIT 1",
            (book_code, chapter, verse)
        ).fetchone()
        
        if not source_corpus:
            return jsonify({
                "error": f"Verse not found: {verse_reference}"
            }), 404
        
        source_corpus = source_corpus[0]
        source_text = get_verse_context(conn, book_code, chapter, verse, source_corpus)
        
        # Get book name
        book_name = conn.execute(
            "SELECT book_name FROM books WHERE book_code = ? AND corpus = ?",
            (book_code, source_corpus)
        ).fetchone()[0]
        
        # Search for similar verses
        results = search_by_lemmas(
            conn,
            lemmas,
            book_code,
            chapter,
            verse,
            corpora
        )
        
        # Format results with references
        for result in results:
            result["reference"] = f"{result['book_name']} {result['chapter']}:{result['verse']}"
        
        conn.close()
        
        # Return results with source verse info
        return jsonify({
            "source_verse": {
                "reference": f"{book_name} {chapter}:{verse}",
                "text": source_text,
                "book_code": book_code,
                "chapter": chapter,
                "verse": verse,
                "corpus": source_corpus,
                "words": lemmas  # Include all words for checkbox UI
            },
            "results": results[:100],  # Limit to top 100 results
            "total_matches": len(results),
            "limited": len(results) > 100
        })
        
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": f"Search error: {str(e)}"}), 500


@app.route("/api/search-help")
def search_help():
    """Get help documentation for advanced search syntax."""
    return jsonify(format_search_help())


@app.route("/api/resolve-ref")
def resolve_ref():
    """
    Resolve a typed reference ('Rom 8:28', '1 Cor 13') to a place in the text.
    Expects query param: ?q=<reference>. Returns 404 when q is not a reference.
    """
    q = request.args.get("q", "").strip()
    try:
        book_code, chapter, verse = parse_verse_reference(q, allow_chapter_only=True)
    except ValueError:
        return jsonify({"error": "Not a reference"}), 404

    conn = get_db()
    row = conn.execute(
        "SELECT corpus FROM words WHERE book_code = ? AND chapter = ? AND verse = ? LIMIT 1",
        (book_code, chapter, verse)
    ).fetchone()
    conn.close()

    if not row:
        return jsonify({"error": f"{q} is not in the text", "parsed": True}), 404

    return jsonify({
        "book_code": book_code,
        "chapter": chapter,
        "verse": verse,
        "corpus": row["corpus"],
    })


@app.route("/api/sources")
def list_sources():
    """List the imported Bible versions with their licenses."""
    conn = get_db()
    if not table_exists(conn, "sources"):
        conn.close()
        return jsonify([])
    rows = conn.execute(
        "SELECT id, name, language, license, source_url FROM sources WHERE kind = 'bible' ORDER BY id"
    ).fetchall()
    conn.close()
    return jsonify([dict(row) for row in rows])


@app.route("/api/verse-text")
def verse_text_for_chapter():
    """
    The verses of a version beside one Greek chapter, following verse_map.
    Expects query params: ?source=bsb&book_code=08&chapter=13
    Each verse has its own chapter and verse, and canon_verse, the Greek verse it sits beside.
    """
    source_id = request.args.get("source", "")
    book_code = request.args.get("book_code", "")
    chapter = request.args.get("chapter", type=int)
    if not source_id or not book_code or not chapter:
        return jsonify({"error": "source, book_code, and chapter are required"}), 400

    conn = get_db()
    try:
        if not bible_source(conn, source_id):
            return jsonify({"error": f"Unknown version: {source_id}"}), 404
        verses = version_verses(conn, source_id, book_code, chapter)
    finally:
        conn.close()

    return jsonify({
        "source": source_id,
        "book_code": book_code,
        "chapter": chapter,
        "verses": verses,
    })


@app.route("/api/word-info")
def word_info():
    """
    Get full parsing, frequency, and gloss for a single word token.
    Expects query param: ?id=<word_id>
    """
    word_id = request.args.get("id", type=int)
    if not word_id:
        return jsonify({"error": "id parameter required"}), 400

    conn = get_db()

    word = conn.execute("""
        SELECT w.id, w.word, w.lemma, w.morph_code, w.pos,
               w.person, w.tense, w.voice, w.mood,
               w.case_value, w.number, w.gender,
               w.book_code, w.chapter, w.verse, w.corpus,
               b.book_name, b.book_abbrev
        FROM words w
        JOIN books b ON w.book_code = b.book_code AND b.corpus = w.corpus
        WHERE w.id = ?
    """, (word_id,)).fetchone()

    if not word:
        conn.close()
        return jsonify({"error": "Word not found"}), 404

    # English gloss from lexicon
    gloss_row = conn.execute(
        "SELECT gloss FROM lexicon WHERE lemma = ?", (word["lemma"],)
    ).fetchone()

    # Frequency within this book
    book_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM words WHERE lemma = ? AND book_code = ? AND corpus = ?",
        (word["lemma"], word["book_code"], word["corpus"])
    ).fetchone()["cnt"]

    # Frequency across the entire NT corpus
    nt_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM words WHERE lemma = ? AND corpus = 'NT'",
        (word["lemma"],)
    ).fetchone()["cnt"]

    conn.close()

    return jsonify({
        "word": word["word"],
        "lemma": word["lemma"],
        "pos": word["pos"],
        "person": word["person"],
        "tense": word["tense"],
        "voice": word["voice"],
        "mood": word["mood"],
        "case": word["case_value"],
        "number": word["number"],
        "gender": word["gender"],
        "morph_code": word["morph_code"],
        "gloss": gloss_row["gloss"] if gloss_row else None,
        "book_count": book_count,
        "nt_count": nt_count,
        "book_name": word["book_name"],
        "book_abbrev": word["book_abbrev"],
    })


@app.route("/api/read", methods=["POST"])
def read_text():
    """
    Get chapter(s) for reading view with infinite scroll support.
    Expects JSON: {
        "book_code": "01",
        "chapter": 5,
        "corpus": "NT",
        "context": 1  // number of chapters before/after to include
    }
    """
    data = request.json
    book_code = data.get("book_code")
    chapter = data.get("chapter")
    corpus = data.get("corpus", "NT")
    context = data.get("context", 1)  # Load 1 chapter before and after
    
    if not book_code or not chapter:
        return jsonify({"error": "Book code and chapter required"}), 400
    
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        # Get book info
        book_info = cursor.execute(
            "SELECT book_name, book_abbrev FROM books WHERE book_code = ? AND corpus = ?",
            (book_code, corpus)
        ).fetchone()
        
        if not book_info:
            return jsonify({"error": "Book not found"}), 404
        
        book_name = book_info["book_name"]
        book_abbrev = book_info["book_abbrev"]
        
        # Calculate chapter range
        start_chapter = max(1, chapter - context)
        end_chapter = chapter + context
        
        # Get all chapters in range
        chapters = []
        
        for ch in range(start_chapter, end_chapter + 1):
            # Get every word token so the frontend can make each one clickable
            word_rows = cursor.execute("""
                SELECT verse, id, word
                FROM words
                WHERE book_code = ? AND chapter = ? AND corpus = ?
                ORDER BY verse, word_position
            """, (book_code, ch, corpus)).fetchall()
            
            if word_rows:
                # Group tokens by verse
                verse_map = defaultdict(list)
                for row in word_rows:
                    verse_map[row["verse"]].append(
                        {"id": row["id"], "word": row["word"]}
                    )

                chapter_data = {
                    "book_code": book_code,
                    "book_name": book_name,
                    "book_abbrev": book_abbrev,
                    "chapter": ch,
                    "verses": [
                        {"verse": v, "words": verse_map[v]}
                        for v in sorted(verse_map)
                    ]
                }
                chapters.append(chapter_data)
        
        conn.close()
        
        return jsonify({
            "chapters": chapters,
            "requested_chapter": chapter,
            "corpus": corpus
        })
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    if not os.path.exists(DATABASE):
        print("Error: Database not found. Please run 'python setup_database.py' first.")
        exit(1)
    
    print("=" * 60)
    print("Greek New Testament Bible Study App")
    print("=" * 60)
    print("Server starting at http://localhost:5000")
    print("Press Ctrl+C to stop")
    print("=" * 60)
    
    app.run(debug=True, host="0.0.0.0", port=5000)
