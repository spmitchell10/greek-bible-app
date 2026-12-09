"""
Advanced query parser for Greek NT search with custom syntax.

Syntax Examples:
- *λόγος@nsg - Search for λόγος as noun, singular, genitive
- *εἰμί@vaAi3s - Search for εἰμί as verb, aorist, active, indicative, 3rd person, singular
- *[article] & λόγος@nsg - Article followed by λόγος (noun, singular, genitive)
- *[article] & λόγος@nsg W2 - Article within 2 words of λόγος

BibleWorks forms (words match by lemma; @codes keep this app's meaning):
- .θεός ἀγάπη - Verses containing every word, in any order
- 'ἐν ἀρχή - The words as an adjacent phrase (the same search as *ἐν & ἀρχή)
- /θεός κύριος - Verses containing any of the words

English (words in Latin letters search the English version through version_fts):
- .God love, 'love of God, /grace peace, or plain words (as .); lov* matches word beginnings
"""

import re
from typing import List, Dict, Any, Tuple, Optional
import sqlite3


# Morphology code mappings (single character to database value)
# Order matters! Process in this order to avoid ambiguity
MORPH_CODE_ORDER = [
    ('pos', {
        'N': 'noun',
        'V': 'verb',
        'J': 'adjective',  # Changed from 'a' to avoid conflict with accusative
        'D': 'adverb',
        'C': 'conjunction',
        'P': 'preposition',
        'R': 'pronoun',
        'T': 'particle',
        'I': 'interjection',
    }),
    ('tense', {
        'p': 'present',
        'i': 'imperfect',
        'f': 'future',
        'a': 'aorist',
        'r': 'perfect',
        'l': 'pluperfect',
    }),
    ('voice', {
        'A': 'active',
        'M': 'middle',
        'P': 'passive',
    }),
    ('mood', {
        'I': 'indicative',  # Changed from 'i' to avoid conflict
        'S': 'subjunctive',  # Changed from 's' to avoid conflict
        'O': 'optative',
        'M': 'imperative',  # Note: conflicts with Middle voice - use context
        'N': 'infinitive',  # Changed from 'n' to avoid conflict
        'p': 'participle',
    }),
    ('person', {
        '1': '1st',
        '2': '2nd',
        '3': '3rd',
    }),
    ('case', {
        'n': 'nominative',
        'g': 'genitive',
        'd': 'dative',
        'a': 'accusative',
        'v': 'vocative',
    }),
    ('number', {
        's': 'singular',
        'p': 'plural',
    }),
    ('gender', {
        'm': 'masculine',
        'f': 'feminine',
        'u': 'neuter',  # Changed from 'n' to avoid conflict
    }),
]

# Book abbreviation to book code mapping
BOOK_ABBREVIATIONS = {
    'Matt': '01', 'Matt.': '01', 'Matthew': '01',
    'Mark': '02', 'Mk': '02', 'Mk.': '02',
    'Luke': '03', 'Lk': '03', 'Lk.': '03',
    'John': '04', 'Jn': '04', 'Jn.': '04',
    'Acts': '05', 'Ac': '05', 'Ac.': '05',
    'Rom': '06', 'Rom.': '06', 'Romans': '06',
    '1Cor': '07', '1Cor.': '07', '1Corinthians': '07',
    '2Cor': '08', '2Cor.': '08', '2Corinthians': '08',
    'Gal': '09', 'Gal.': '09', 'Galatians': '09',
    'Eph': '10', 'Eph.': '10', 'Ephesians': '10',
    'Phil': '11', 'Phil.': '11', 'Philippians': '11',
    'Col': '12', 'Col.': '12', 'Colossians': '12',
    '1Thess': '13', '1Thess.': '13', '1Th': '13', '1Thessalonians': '13',
    '2Thess': '14', '2Thess.': '14', '2Th': '14', '2Thessalonians': '14',
    '1Tim': '15', '1Tim.': '15', '1Ti': '15', '1Timothy': '15',
    '2Tim': '16', '2Tim.': '16', '2Ti': '16', '2Timothy': '16',
    'Titus': '17', 'Tit': '17', 'Tit.': '17',
    'Phlm': '18', 'Phlm.': '18', 'Phm': '18', 'Philemon': '18',
    'Heb': '19', 'Heb.': '19', 'Hebrews': '19',
    'Jas': '20', 'Jas.': '20', 'James': '20',
    '1Pet': '21', '1Pet.': '21', '1Pe': '21', '1Peter': '21',
    '2Pet': '22', '2Pet.': '22', '2Pe': '22', '2Peter': '22',
    '1John': '23', '1Jn': '23', '1Jn.': '23',
    '2John': '24', '2Jn': '24', '2Jn.': '24',
    '3John': '25', '3Jn': '25', '3Jn.': '25',
    'Jude': '26', 'Jud': '26', 'Jud.': '26',
    'Rev': '27', 'Rev.': '27', 'Re': '27', 'Revelation': '27',
}

# Special tokens for parts of speech
# Note: Articles are marked as pronouns with morph code starting with 'RA'
SPECIAL_TOKENS = {
    '[article]': {'pos': 'pronoun', 'morph_prefix': 'RA'},
    '[noun]': {'pos': 'noun'},
    '[verb]': {'pos': 'verb'},
    '[adjective]': {'pos': 'adjective'},
    '[pronoun]': {'pos': 'pronoun'},
    '[preposition]': {'pos': 'preposition'},
    '[conjunction]': {'pos': 'conjunction'},
    '[particle]': {'pos': 'particle'},
    '[adverb]': {'pos': 'adverb'},
}

# BibleWorks search forms, by their first character. None is the adjacent
# sequence that & already searches for.
BIBLEWORKS_FORMS = {'.': 'all', "'": None, '/': 'any'}
BIBLEWORKS_RESERVED = ';(~='
BIBLEWORKS_UNSUPPORTED = 'That BibleWorks search form is not supported yet.'

GREEK_LETTER = re.compile(r'[\u0370-\u03FF\u1F00-\u1FFF]')
LATIN_LETTER = re.compile(r'[A-Za-z]')
# Punctuation typed around English words, dropped before matching.
ENGLISH_EDGE_PUNCTUATION = '.,:!?"“”‘’\'()'

ENGLISH_GREEK_ONLY = 'Morphology codes and part-of-speech tokens work only on Greek words.'
ENGLISH_NEEDS_FORM = "To search the English, start with . ' or /, or type the words alone."
ENGLISH_MIXED = 'Use Greek words or English words in one search, not both.'


class EnglishSearchError(ValueError):
    """A query that uses English words in a way English search does not support."""


class SearchTerm:
    """Represents a single search term in the query."""
    
    def __init__(self, lemma: Optional[str] = None, morph_codes: str = "", 
                 special_token: Optional[str] = None):
        self.lemma = lemma
        self.special_token = special_token
        self.morphology = self._parse_morphology(morph_codes)
    
    def _parse_morphology(self, codes: str) -> Dict[str, str]:
        """Parse morphology codes into database field values."""
        morph = {}
        used_chars = set()
        
        # Special handling: POS should only match first character if it's uppercase
        if codes and codes[0].isupper():
            for category, mapping in MORPH_CODE_ORDER:
                if category == 'pos' and codes[0] in mapping:
                    morph['pos'] = mapping[codes[0]]
                    used_chars.add(codes[0])
                    break
        
        # Process remaining codes in order
        for category, mapping in MORPH_CODE_ORDER:
            if category == 'pos':  # Already handled above
                continue
            for char in codes:
                if char in used_chars:
                    continue
                if char in mapping:
                    morph[category] = mapping[char]
                    used_chars.add(char)
                    break  # Only take first match per category
        
        return morph
    
    def to_sql_conditions(self) -> Tuple[str, List[Any]]:
        """Convert to SQL WHERE conditions."""
        conditions = []
        params = []
        
        if self.lemma:
            conditions.append("lemma = ?")
            params.append(self.lemma)
        
        if self.special_token and self.special_token in SPECIAL_TOKENS:
            token_morph = SPECIAL_TOKENS[self.special_token]
            for field, value in token_morph.items():
                if field == 'morph_prefix':
                    # Special handling for morph code prefix (e.g., RA for articles)
                    conditions.append("morph_code LIKE ?")
                    params.append(f"{value}%")
                else:
                    conditions.append(f"{field} = ?")
                    params.append(value)
        
        for field, value in self.morphology.items():
            if field == 'case':
                conditions.append("case_value = ?")
            else:
                conditions.append(f"{field} = ?")
            params.append(value)
        
        return " AND ".join(conditions) if conditions else "1=1", params
    
    def __repr__(self):
        if self.lemma:
            return f"SearchTerm(lemma={self.lemma}, morph={self.morphology})"
        return f"SearchTerm(token={self.special_token}, morph={self.morphology})"


class Query:
    """Represents a complete search query."""
    
    def __init__(self):
        self.terms: List[SearchTerm] = []
        self.proximity: Optional[int] = None  # For W# syntax
        self.match: Optional[str] = None  # None: terms in sequence; 'all' or 'any': anywhere in the verse
        self.language: str = 'grc'  # 'en': english_words search the English version
        self.english_form: Optional[str] = None  # 'all', 'phrase', or 'any'
        self.english_words: List[str] = []
        self.whole_nt = False  # For * wildcard
        self.book_codes: List[str] = []  # For book filtering (e.g., ['01', '02'])
        self.is_relative_search: bool = False  # Flag for relative search
        self.relative_verse_ref: str = ""  # Verse reference for relative search
        self.is_inference_search: bool = False  # Flag for inference search
        self.inference_verse_ref: str = ""  # Verse reference for inference search
    
    def __repr__(self):
        if self.is_relative_search:
            return f"Query(relative_search={self.relative_verse_ref})"
        if self.is_inference_search:
            return f"Query(inference_search={self.inference_verse_ref})"
        if self.language == 'en':
            return f"Query(english={self.english_words}, form={self.english_form}, books={self.book_codes})"
        if self.match:
            return f"Query(terms={self.terms}, match={self.match}, whole_nt={self.whole_nt}, books={self.book_codes})"
        return f"Query(terms={self.terms}, proximity={self.proximity}, whole_nt={self.whole_nt}, books={self.book_codes})"


def parse_term(term_str: str) -> SearchTerm:
    """Parse one term: a lemma or [token], with optional @codes."""
    special_token_match = re.match(r'\[(\w+)\](?:@(.+))?', term_str)
    if special_token_match:
        token = f"[{special_token_match.group(1)}]"
        codes = special_token_match.group(2) if special_token_match.group(2) else ""
        return SearchTerm(special_token=token, morph_codes=codes)

    if '@' in term_str:
        parts = term_str.split('@', 1)
        lemma = parts[0].strip()
        codes = parts[1].strip() if len(parts) > 1 else ""
        return SearchTerm(lemma=lemma, morph_codes=codes)

    return SearchTerm(lemma=term_str.strip())


def parse_bibleworks(query: Query, query_string: str) -> Query:
    """
    Parse a BibleWorks form (.w1 w2, 'w1 w2, /w1 w2) into query, which may already
    carry book codes. Words are separated by spaces.
    """
    if query_string[0] not in BIBLEWORKS_FORMS or any(c in query_string for c in BIBLEWORKS_RESERVED):
        raise ValueError(BIBLEWORKS_UNSUPPORTED)

    words = query_string[1:].split()
    if not words:
        raise ValueError(f"Type at least one word after {query_string[0]}")

    greek, latin, greek_only = word_scripts(words)
    if latin:
        if greek:
            raise EnglishSearchError(ENGLISH_MIXED)
        if greek_only:
            raise EnglishSearchError(ENGLISH_GREEK_ONLY)
        form = {'.': 'all', "'": 'phrase', '/': 'any'}[query_string[0]]
        return parse_english(query, form, words)

    query.match = BIBLEWORKS_FORMS[query_string[0]]
    query.whole_nt = not query.book_codes
    query.terms = [parse_term(word) for word in words]
    return query


def word_scripts(words: List[str]) -> Tuple[bool, bool, bool]:
    """
    (any Greek words, any English words, any Greek-only syntax) for the words of a query.
    [tokens] and @codes are Greek-only syntax and are not read as English words.
    """
    greek = latin = greek_only = False
    for word in words:
        if word.startswith('['):
            greek_only = True
            continue
        base, at, _ = word.partition('@')
        greek_only = greek_only or bool(at)
        greek = greek or bool(GREEK_LETTER.search(base))
        latin = latin or bool(LATIN_LETTER.search(base))
    return greek, latin, greek_only


def parse_english(query: Query, form: str, words: List[str]) -> Query:
    """English words for version_fts: whole words, ignoring case, with an optional trailing *."""
    cleaned = []
    for word in words:
        word = word.strip(ENGLISH_EDGE_PUNCTUATION)
        if not word:
            continue
        if '*' in word[:-1] or not re.search(r'[A-Za-z0-9]', word):
            raise EnglishSearchError(f'Put * only at the end of a word: {word}')
        cleaned.append(word)
    if not cleaned:
        raise EnglishSearchError('Type at least one English word.')

    query.language = 'en'
    query.english_form = form
    query.english_words = cleaned
    query.whole_nt = not query.book_codes
    return query


def english_fts_query(query: Query) -> str:
    """
    The FTS5 MATCH expression for an English query. Each word becomes a quoted string,
    so FTS5 operators typed by the user are not interpreted.
    """
    def term(word):
        prefix = word.endswith('*')
        text = word.rstrip('*').replace('"', '""')
        return f'"{text}"' + ('*' if prefix else '')

    joiner = {'all': ' AND ', 'any': ' OR ', 'phrase': ' + '}[query.english_form]
    return joiner.join(term(w) for w in query.english_words)


def parse_query(query_string: str) -> Query:
    """
    Parse a query string into a Query object.
    
    Examples:
    - *λόγος@Nsg
    - *[article] & λόγος@Nsg W2
    - *εἰμί@VaAI3s
    - [Matt.] + [verb]@aAI3s
    - [Matt., Mk, Lk] + [verb]@aAI3s
    - *rel Rom. 8:1 (relative search - similar vocabulary)
    - rel John 3:16 (relative search - similar vocabulary)
    - *inf Rom. 8:1 (inference search - similar syntax)
    - inf John 3:16 (inference search - similar syntax)
    """
    query = Query()
    query_string = query_string.strip()
    
    # Check for book specification first: [Book, Book] + query
    book_match = re.match(r'\[([^\]]+)\]\s*\+\s*(.+)', query_string)
    if book_match:
        # Extract book abbreviations
        book_str = book_match.group(1)
        book_abbrevs = [b.strip() for b in book_str.split(',')]
        
        # Map to book codes
        for abbrev in book_abbrevs:
            if abbrev in BOOK_ABBREVIATIONS:
                query.book_codes.append(BOOK_ABBREVIATIONS[abbrev])
        
        # Continue parsing the rest of the query
        query_string = book_match.group(2).strip()

    if query_string[:1] and query_string[0] in BIBLEWORKS_FORMS.keys() | set(BIBLEWORKS_RESERVED):
        return parse_bibleworks(query, query_string)
    
    # Check for relative search: *rel <verse ref> or rel <verse ref>
    rel_match = re.match(r'^\*?\s*rel\s+(.+)$', query_string, re.IGNORECASE)
    if rel_match:
        query.is_relative_search = True
        query.relative_verse_ref = rel_match.group(1).strip()
        return query
    
    # Check for inference search: *inf <verse ref> or inf <verse ref>
    inf_match = re.match(r'^\*?\s*inf\s+(.+)$', query_string, re.IGNORECASE)
    if inf_match:
        query.is_inference_search = True
        query.inference_verse_ref = inf_match.group(1).strip()
        return query

    # English words outside the BibleWorks forms: plain words search as . does.
    # A bare *rel or *inf with no reference stays a (Greek) search, as before.
    if not re.fullmatch(r'\*?\s*(rel|inf)', query_string, re.IGNORECASE):
        star = query_string.startswith('*')
        body = query_string[1:] if star else query_string
        proximity = re.search(r'\s+W\d+\s*$', body, re.IGNORECASE)
        if proximity:
            body = body[:proximity.start()]
        greek, latin, greek_only = word_scripts(re.split(r'[\s&]+', body.strip()))
        if latin:
            if greek:
                raise EnglishSearchError(ENGLISH_MIXED)
            if greek_only:
                raise EnglishSearchError(ENGLISH_GREEK_ONLY)
            if star or '&' in body or proximity:
                raise EnglishSearchError(ENGLISH_NEEDS_FORM)
            return parse_english(query, 'all', body.split())
    
    # Check for wildcard
    if query_string.startswith('*'):
        query.whole_nt = True
        query_string = query_string[1:].strip()
    
    # Check for proximity at the end (W#)
    proximity_match = re.search(r'\s+W(\d+)\s*$', query_string, re.IGNORECASE)
    if proximity_match:
        query.proximity = int(proximity_match.group(1))
        query_string = query_string[:proximity_match.start()].strip()
    
    # Split by & to get multiple terms
    term_strings = [t.strip() for t in query_string.split('&')]
    
    for term_str in term_strings:
        if not term_str:
            continue
        query.terms.append(parse_term(term_str))
    
    return query


def execute_query(conn: sqlite3.Connection, query: Query, corpora: List[str] = None) -> List[Dict[str, Any]]:
    """
    Execute a parsed query against the database.
    
    Args:
        conn: Database connection
        query: Parsed query object
        corpora: List of corpora to search (e.g., ['NT', 'LXX']). If None, searches all.
    
    Returns a list of results with verse context.
    """
    cursor = conn.cursor()
    
    if len(query.terms) == 0:
        return []
    
    # Default to all corpora if not specified
    if corpora is None:
        corpora = ['NT', 'LXX']
    
    # Single term search (no proximity needed)
    if len(query.terms) == 1:
        term = query.terms[0]
        conditions, params = term.to_sql_conditions()
        
        # Add book filtering if specified
        if query.book_codes:
            placeholders = ','.join('?' * len(query.book_codes))
            conditions += f" AND book_code IN ({placeholders})"
            params.extend(query.book_codes)
        
        # Add corpus filtering
        corpus_placeholders = ','.join('?' * len(corpora))
        conditions += f" AND corpus IN ({corpus_placeholders})"
        params.extend(corpora)
        
        sql = f"""
            SELECT DISTINCT 
                book_code, chapter, verse, word, lemma, morph_code, 
                pos, tense, voice, mood, case_value, number, gender, person
            FROM words 
            WHERE {conditions}
            ORDER BY book_code, chapter, verse, word_position
            LIMIT 500
        """
        
        cursor.execute(sql, params)
        results = []
        for row in cursor.fetchall():
            results.append({
                'book_code': row[0],
                'chapter': row[1],
                'verse': row[2],
                'word': row[3],
                'lemma': row[4],
                'morph_code': row[5],
                'pos': row[6],
                'tense': row[7],
                'voice': row[8],
                'mood': row[9],
                'case': row[10],
                'number': row[11],
                'gender': row[12],
                'person': row[13],
            })
        
        return results
    
    if query.match:
        return execute_verse_match_search(conn, query, corpora)

    # Multi-term search with proximity
    else:
        return execute_proximity_search(conn, query, corpora)


def execute_verse_match_search(conn: sqlite3.Connection, query: Query, corpora: List[str]) -> List[Dict[str, Any]]:
    """
    Verses where every term ('all') or any term ('any') matches a word, in any order
    and at any distance. Returns the matching words of those verses.
    """
    scope = ""
    scope_params: List[Any] = []
    if query.book_codes:
        scope += f" AND book_code IN ({','.join('?' * len(query.book_codes))})"
        scope_params.extend(query.book_codes)
    scope += f" AND corpus IN ({','.join('?' * len(corpora))})"
    scope_params.extend(corpora)

    term_sql = [term.to_sql_conditions() for term in query.terms]

    verse_sets = [
        {tuple(row) for row in conn.execute(
            f"SELECT DISTINCT book_code, chapter, verse FROM words WHERE ({conditions}){scope}",
            params + scope_params,
        )}
        for conditions, params in term_sql
    ]
    verses = set.intersection(*verse_sets) if query.match == 'all' else set.union(*verse_sets)
    if not verses:
        return []

    any_term = " OR ".join(f"({conditions})" for conditions, _ in term_sql)
    any_params = [p for _, params in term_sql for p in params]
    rows = conn.execute(f"""
        SELECT book_code, chapter, verse, word, lemma, morph_code,
               pos, tense, voice, mood, case_value, number, gender, person
        FROM words
        WHERE ({any_term}){scope}
        ORDER BY book_code, chapter, verse, word_position
    """, any_params + scope_params).fetchall()

    results = []
    for row in rows:
        if tuple(row[:3]) not in verses:
            continue
        results.append({
            'book_code': row[0],
            'chapter': row[1],
            'verse': row[2],
            'word': row[3],
            'lemma': row[4],
            'morph_code': row[5],
            'pos': row[6],
            'tense': row[7],
            'voice': row[8],
            'mood': row[9],
            'case': row[10],
            'number': row[11],
            'gender': row[12],
            'person': row[13],
        })
        if len(results) == 500:
            break
    return results


def execute_proximity_search(conn: sqlite3.Connection, query: Query, corpora: List[str] = None) -> List[Dict[str, Any]]:
    """
    Execute a multi-term search with optional proximity constraint.
    """
    cursor = conn.cursor()
    results = []
    
    # Default to all corpora if not specified
    if corpora is None:
        corpora = ['NT', 'LXX']
    
    # Build queries for each term
    term_queries = []
    for i, term in enumerate(query.terms):
        conditions, params = term.to_sql_conditions()
        term_queries.append((conditions, params))
    
    # If no proximity specified, they must be adjacent (next word)
    max_distance = query.proximity if query.proximity else 1
    
    # Get all matches for first term
    first_conditions, first_params = term_queries[0]
    
    # Add book filtering if specified
    if query.book_codes:
        placeholders = ','.join('?' * len(query.book_codes))
        first_conditions += f" AND book_code IN ({placeholders})"
        first_params.extend(query.book_codes)
    
    # Add corpus filtering
    corpus_placeholders = ','.join('?' * len(corpora))
    first_conditions += f" AND corpus IN ({corpus_placeholders})"
    first_params.extend(corpora)
    
    sql = f"""
        SELECT id, book_code, chapter, verse, word_position, 
               word, lemma, morph_code, pos, tense, voice, mood, 
               case_value, number, gender, person
        FROM words 
        WHERE {first_conditions}
        ORDER BY book_code, chapter, verse, word_position
    """
    
    cursor.execute(sql, first_params)
    first_matches = cursor.fetchall()
    
    # For each match of the first term, look for subsequent terms nearby
    for first_match in first_matches:
        first_id, book_code, chapter, verse, word_pos = first_match[:5]
        
        # Check if all subsequent terms exist within proximity
        all_found = True
        last_pos = word_pos
        matched_words = [first_match]
        
        for i in range(1, len(query.terms)):
            conditions, params = term_queries[i]
            
            # Look for this term within max_distance words
            search_sql = f"""
                SELECT id, book_code, chapter, verse, word_position,
                       word, lemma, morph_code, pos, tense, voice, mood,
                       case_value, number, gender, person
                FROM words
                WHERE book_code = ? AND chapter = ? AND verse = ?
                  AND word_position > ? AND word_position <= ?
                  AND {conditions}
                ORDER BY word_position
                LIMIT 1
            """
            
            search_params = [book_code, chapter, verse, last_pos, last_pos + max_distance] + params
            cursor.execute(search_sql, search_params)
            
            next_match = cursor.fetchone()
            if next_match:
                matched_words.append(next_match)
                last_pos = next_match[4]  # word_position
            else:
                all_found = False
                break
        
        # If all terms found, add to results
        if all_found:
            for match in matched_words:
                results.append({
                    'book_code': match[1],
                    'chapter': match[2],
                    'verse': match[3],
                    'word': match[5],
                    'lemma': match[6],
                    'morph_code': match[7],
                    'pos': match[8],
                    'tense': match[9],
                    'voice': match[10],
                    'mood': match[11],
                    'case': match[12],
                    'number': match[13],
                    'gender': match[14],
                    'person': match[15],
                })
    
    return results[:500]  # Limit results


def format_search_help() -> Dict[str, Any]:
    """Return help documentation for the search syntax."""
    return {
        'syntax': {
            'basic': '*λόγος@Nsg - Search entire NT (*) for λόγος as noun (N), singular (s), genitive (g)',
            'verb': '*εἰμί@VaAI3s - Search for εἰμί as verb (V), aorist (a), active (A), indicative (I), 3rd (3), singular (s)',
            'multi': '*[article] & λόγος@Nsg - Article followed by λόγος',
            'proximity': '*[article] & λόγος@Nsg W2 - Article within 2 words of λόγος',
            'book_single': '[Matt.] + [verb]@pAI3s - Search only in Matthew',
            'book_multi': '[Matt., Mk, Lk] + [verb]@pAI3s - Search in Matthew, Mark, and Luke',
            'bibleworks_all': '.θεός ἀγάπη - Verses containing every word, in any order',
            'bibleworks_phrase': "'ἐν ἀρχή - The words as an adjacent phrase (same as *ἐν & ἀρχή)",
            'bibleworks_any': '/θεός κύριος - Verses containing any of the words',
        },
        'codes': {
            'pos': 'N=noun, V=verb, J=adjective, D=adverb, C=conjunction, P=preposition, R=pronoun, T=particle, I=interjection',
            'case': 'n=nominative, g=genitive, d=dative, a=accusative, v=vocative',
            'number': 's=singular, p=plural',
            'gender': 'm=masculine, f=feminine, u=neuter',
            'tense': 'p=present, i=imperfect, f=future, a=aorist, r=perfect, l=pluperfect',
            'voice': 'A=active, M=middle, P=passive',
            'mood': 'I=indicative, S=subjunctive, O=optative, M=imperative, N=infinitive, p=participle',
            'person': '1=1st, 2=2nd, 3=3rd',
        },
        'special_tokens': list(SPECIAL_TOKENS.keys()),
        'book_abbreviations': 'Matt, Mark, Mk, Luke, Lk, John, Jn, Acts, Rom, 1Cor, 2Cor, Gal, Eph, Phil, Col, 1Thess, 2Thess, 1Tim, 2Tim, Titus, Phlm, Heb, Jas, 1Pet, 2Pet, 1John, 2John, 3John, Jude, Rev',
    }
