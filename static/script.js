// Greek New Testament Bible Study App - Frontend JavaScript
// Three panes: Search (command line + results), Browse (reading), Analysis (word under the mouse).

const TAB_LAYOUT = window.matchMedia('(max-width: 1099px), (pointer: coarse)');
const HOVER_DELAY_MS = 60;
const BROWSE_FOLLOW_DELAY_MS = 120;
const HISTORY_KEY = 'commandHistory';
const HISTORY_MAX = 100;
const THEME_KEY = 'theme';
const VERSION_KEY = 'browseVersion';
const TEXT_SCALE_KEY = 'textScale';
const TEXT_SCALES = [0.8, 0.9, 1, 1.1, 1.2, 1.35, 1.5, 1.75, 2];
const DARK_SCHEME = window.matchMedia('(prefers-color-scheme: dark)');

const SEARCH_PREFIX = /^(\*|\[|(rel|inf)\s)/i;
const BIBLEWORKS_PREFIX = /^[.'\/]/;
const BIBLEWORKS_RESERVED = /[;(~=]/;
const NOT_A_COMMAND = "Not a search or a reference. Start a search with * . ' or /, or type a reference like Rom 8:28.";
const BIBLEWORKS_UNSUPPORTED = 'That BibleWorks search form is not supported yet.';

let books = [];
let themeChoice = 'system';   // 'system' | 'light' | 'dark'
let textScale = 1;            // one of TEXT_SCALES
let englishSource = null;     // the English Bible from /api/sources, once imported

const search = {
    seq: 0,
    hits: [],          // one {book_code, chapter, verse, corpus} per .result-item, by data-index
    selected: -1,
    followTimer: null,
    relativeData: null,
};

const commandHistory = {
    entries: loadHistory(),
    index: 0,
    draft: '',
};
commandHistory.index = commandHistory.entries.length;

const browse = {
    bookCode: null,
    corpus: 'NT',
    displayMode: 'verse',
    version: '',           // '' for Greek alone, or the source id shown beside it
    chapters: new Map(),   // chapter number -> chapter data from /api/read, plus .english once fetched
    generation: 0,
    loadingAdjacent: false,
    hasMoreBefore: true,
    hasMoreAfter: true,
    current: null,         // {chapter, verse} last navigated to
    pendingReveal: false,
};

const analysis = {
    shownId: null,
    shownRef: null,
    pinnedId: null,
    frozen: false,
    hoverTimer: null,
    requestSeq: 0,
    cache: new Map(),
};

document.addEventListener('DOMContentLoaded', () => {
    setupTheme();
    setupTextSize();
    loadStats();
    loadBooks();
    loadSources();
    showSearchIntro();
    setupWorkspaceTabs();
    setupSearchPane();
    setupBrowsePane();
    setupAnalysisPane();
});

// ============================================================================
// HELPERS
// ============================================================================

function el(id) {
    return document.getElementById(id);
}

function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, c => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
}

function capitalize(str) {
    if (!str) return '';
    return str.charAt(0).toUpperCase() + str.slice(1);
}

function plural(n, word) {
    return `${n} ${word}${n !== 1 ? 's' : ''}`;
}

function isHidden(element) {
    return element.offsetParent === null;
}

// Render verse tokens as inspectable words. classFor(token) may add classes.
function tokensHtml(tokens, classFor = () => '') {
    return (tokens || []).map(t => {
        const classes = ['greek-word'];
        const extra = classFor(t);
        if (extra) classes.push(extra);
        if (String(t.id) === analysis.pinnedId) classes.push('pinned');
        return `<span class="${classes.join(' ')}" data-word-id="${t.id}">${escapeHtml(t.word)}</span>`;
    }).join(' ');
}

// An English verse's number as the Browse row for `chapter` shows it.
function englishNumber(e, chapter) {
    return e.chapter === chapter ? String(e.verse) : `${e.chapter}:${e.verse}`;
}

// English verses beside one Greek verse. Their own numbers show only where
// the version numbers them differently from the Greek.
function englishTextHtml(english, chapter, verse) {
    const numbered = english.length > 1 || english.some(e => e.chapter !== chapter || e.verse !== verse);
    return english.map(e =>
        `${numbered ? `<sup class="en-number">${escapeHtml(englishNumber(e, chapter))}</sup>` : ''}${escapeHtml(e.text)}`
    ).join(' ');
}

// Under a search hit; shown only while Browse shows English (see .show-english).
function resultEnglishHtml(english, chapter, verse) {
    if (!english || !english.length) return '';
    return `<div class="result-english">${englishTextHtml(english, chapter, verse)}</div>`;
}

async function loadStats() {
    try {
        const response = await fetch('/api/stats');
        const data = await response.json();
        el('stat-words').textContent = `${data.total_words.toLocaleString()} words`;
        el('stat-lemmas').textContent = `${data.unique_lemmas.toLocaleString()} lemmas`;
        el('stat-books').textContent = `${data.total_books} books`;
    } catch (error) {
        console.error('Error loading stats:', error);
    }
}

async function loadBooks() {
    try {
        const response = await fetch('/api/books');
        books = await response.json();
        populateBookSelect(browse.corpus);
    } catch (error) {
        console.error('Error loading books:', error);
    }
}

async function loadSources() {
    try {
        const response = await fetch('/api/sources');
        const sources = await response.json();
        englishSource = sources.find(s => s.language === 'en') || null;
    } catch (error) {
        console.error('Error loading sources:', error);
    }
    if (!englishSource) return;

    const select = el('read-version');
    select.innerHTML = `
        <option value="">Greek</option>
        <option value="${escapeHtml(englishSource.id)}">Greek + ${escapeHtml(englishSource.id.toUpperCase())}</option>`;
    select.hidden = false;

    const status = el('status-english');
    status.textContent = `${englishSource.name}: ${englishSource.license}`;
    status.hidden = false;

    let saved = null;
    try {
        saved = localStorage.getItem(VERSION_KEY);
    } catch {
        // No storage: start with Greek alone.
    }
    if (saved === englishSource.id) {
        select.value = saved;
        setVersion(saved, { save: false });
    }
}

function populateBookSelect(corpus) {
    const select = el('read-book');
    const current = select.value;
    select.innerHTML = '<option value="">Book…</option>' + books
        .filter(b => (b.corpus || 'NT') === corpus)
        .map(b => `<option value="${b.book_code}">${escapeHtml(b.book_name)}</option>`)
        .join('');
    if ([...select.options].some(o => o.value === current)) {
        select.value = current;
    }
}

// ============================================================================
// THEME (Options menu): System follows the computer; Light and Dark are saved.
// ============================================================================

function setupTheme() {
    try {
        const saved = localStorage.getItem(THEME_KEY);
        if (saved === 'light' || saved === 'dark') themeChoice = saved;
    } catch {
        // No storage: stay on System.
    }

    document.querySelectorAll('input[name="theme"]').forEach(radio => {
        radio.checked = radio.value === themeChoice;
        radio.addEventListener('change', () => setTheme(radio.value));
    });
    DARK_SCHEME.addEventListener('change', applyTheme);
    applyTheme();
}

function setTheme(choice) {
    themeChoice = choice;
    try {
        if (choice === 'system') localStorage.removeItem(THEME_KEY);
        else localStorage.setItem(THEME_KEY, choice);
    } catch {
        // The choice still applies for this session.
    }
    applyTheme();
}

function applyTheme() {
    const dark = themeChoice === 'dark' || (themeChoice === 'system' && DARK_SCHEME.matches);
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
}

// ============================================================================
// TEXT SIZE (Options menu): scales the Greek and English text; saved.
// ============================================================================

function setupTextSize() {
    try {
        const saved = parseFloat(localStorage.getItem(TEXT_SCALE_KEY));
        if (TEXT_SCALES.includes(saved)) textScale = saved;
    } catch {
        // No storage: stay at 100%.
    }

    el('text-smaller').addEventListener('click', () => stepTextSize(-1));
    el('text-larger').addEventListener('click', () => stepTextSize(1));
    el('text-size-reset').addEventListener('click', () => setTextSize(1));
    applyTextSize();
}

function stepTextSize(direction) {
    const i = TEXT_SCALES.indexOf(textScale) + direction;
    if (i >= 0 && i < TEXT_SCALES.length) setTextSize(TEXT_SCALES[i]);
}

function setTextSize(scale) {
    textScale = scale;
    try {
        if (scale === 1) localStorage.removeItem(TEXT_SCALE_KEY);
        else localStorage.setItem(TEXT_SCALE_KEY, String(scale));
    } catch {
        // The size still applies for this session.
    }
    keepingBrowsePlace(applyTextSize);
}

function applyTextSize() {
    document.documentElement.style.setProperty('--text-scale', String(textScale));
    const percent = `${Math.round(textScale * 100)}%`;
    const reset = el('text-size-reset');
    reset.textContent = percent;
    reset.setAttribute('aria-label', `Text size ${percent}. Reset to 100%`);
    el('text-smaller').disabled = textScale === TEXT_SCALES[0];
    el('text-larger').disabled = textScale === TEXT_SCALES[TEXT_SCALES.length - 1];
}

// ============================================================================
// WORKSPACE TABS (narrow or touch-first screens)
// ============================================================================

function setupWorkspaceTabs() {
    document.querySelectorAll('.workspace-tab').forEach(button => {
        button.addEventListener('click', () => showWorkspaceTab(button.dataset.tab));
    });
}

function showWorkspaceTab(tab) {
    el('workspace').dataset.tab = tab;
    document.querySelectorAll('.workspace-tab').forEach(button => {
        button.setAttribute('aria-selected', String(button.dataset.tab === tab));
    });
    if (tab === 'browse' && browse.pendingReveal && browse.current) {
        revealVerse(browse.current.chapter, browse.current.verse);
    }
}

// ============================================================================
// SEARCH PANE: command line
// ============================================================================

function setupSearchPane() {
    el('advanced-search').addEventListener('keydown', handleCommandKey);
    el('clear-search-btn').addEventListener('click', () => {
        el('advanced-search').value = '';
        commandHistory.index = commandHistory.entries.length;
        clearSearch();
        el('advanced-search').focus();
    });
    el('show-help-btn').addEventListener('click', toggleHelp);
    el('options-btn').addEventListener('click', toggleOptionsMenu);

    const results = el('results-container');
    results.addEventListener('keydown', handleResultsKey);
    results.addEventListener('click', handleResultsClick);

    el('re-search-btn').addEventListener('click', performReSearch);
    el('select-all-words-btn').addEventListener('click', () => selectWords('all'));
    el('select-none-words-btn').addEventListener('click', () => selectWords('none'));
    el('select-important-words-btn').addEventListener('click', () => selectWords('important'));

    document.addEventListener('click', e => {
        if (!e.target.closest('.menu')) closeOptionsMenu();
    });
    document.addEventListener('keydown', e => {
        if (e.key === 'Escape') closeOptionsMenu();
    });
}

function toggleHelp() {
    const help = el('search-help');
    help.hidden = !help.hidden;
    el('show-help-btn').setAttribute('aria-expanded', String(!help.hidden));
}

function toggleOptionsMenu() {
    const menu = el('options-menu');
    menu.hidden = !menu.hidden;
    el('options-btn').setAttribute('aria-expanded', String(!menu.hidden));
}

function closeOptionsMenu() {
    el('options-menu').hidden = true;
    el('options-btn').setAttribute('aria-expanded', 'false');
}

function setMessage(text, isError = false) {
    const message = el('command-message');
    message.textContent = text;
    message.classList.toggle('is-error', isError);
}

function getSelectedCorpora() {
    const corpora = [];
    if (el('corpus-nt').checked) corpora.push('NT');
    if (el('corpus-lxx').checked) corpora.push('LXX');
    return corpora;
}

function handleCommandKey(e) {
    const input = e.currentTarget;

    if (e.key === 'Enter') {
        e.preventDefault();
        runCommand(input.value);
    } else if (e.key === 'Escape') {
        e.preventDefault();
        if (input.value === '') {
            clearSearch();
        } else {
            input.value = '';
            setMessage('');
        }
        commandHistory.index = commandHistory.entries.length;
    } else if (e.key === 'ArrowUp') {
        if (commandHistory.index === 0 || !commandHistory.entries.length) return;
        e.preventDefault();
        if (commandHistory.index === commandHistory.entries.length) commandHistory.draft = input.value;
        commandHistory.index -= 1;
        setCommandText(commandHistory.entries[commandHistory.index]);
    } else if (e.key === 'ArrowDown') {
        if (commandHistory.index >= commandHistory.entries.length) return;
        e.preventDefault();
        commandHistory.index += 1;
        setCommandText(commandHistory.index === commandHistory.entries.length ? commandHistory.draft : commandHistory.entries[commandHistory.index]);
    }
}

function setCommandText(text) {
    const input = el('advanced-search');
    input.value = text;
    input.setSelectionRange(text.length, text.length);
}

function loadHistory() {
    try {
        const saved = JSON.parse(localStorage.getItem(HISTORY_KEY));
        return Array.isArray(saved) ? saved : [];
    } catch {
        return [];
    }
}

function remember(entry) {
    if (commandHistory.entries[commandHistory.entries.length - 1] !== entry) {
        commandHistory.entries.push(entry);
        if (commandHistory.entries.length > HISTORY_MAX) commandHistory.entries.shift();
        try {
            localStorage.setItem(HISTORY_KEY, JSON.stringify(commandHistory.entries));
        } catch {
            // History still works for this session.
        }
    }
    commandHistory.index = commandHistory.entries.length;
    commandHistory.draft = '';
}

// Reads the command line in the order the spec gives:
// current syntax, BibleWorks forms, reference, then a bare query.
async function runCommand(raw) {
    const text = raw.trim();
    if (!text) return;

    if (SEARCH_PREFIX.test(text)) {
        remember(text);
        await runSearch(text);
        return;
    }

    if (BIBLEWORKS_RESERVED.test(text[0]) || (BIBLEWORKS_PREFIX.test(text) && BIBLEWORKS_RESERVED.test(text))) {
        setMessage(BIBLEWORKS_UNSUPPORTED, true);
        return;
    }

    if (BIBLEWORKS_PREFIX.test(text)) {
        remember(text);
        await runSearch(text);
        return;
    }

    const ref = await resolveReference(text);
    if (ref.place) {
        remember(text);
        setMessage('');
        const { book_code, chapter, verse, corpus } = ref.place;
        if (TAB_LAYOUT.matches) showWorkspaceTab('browse');
        navigateBrowse(book_code, chapter, verse, corpus);
        return;
    }
    if (ref.error) {
        setMessage(ref.error, true);
        return;
    }

    await runSearch(text, { bare: true });
}

async function resolveReference(text) {
    try {
        const response = await fetch(`/api/resolve-ref?q=${encodeURIComponent(text)}`);
        const data = await response.json();
        if (response.ok) return { place: data };
        // A reference that parsed but is not in the text gets its own message.
        return data.parsed ? { error: data.error } : {};
    } catch {
        return {};
    }
}

// English always comes back with hits, so turning it on in Browse shows it without searching again.
async function postSearch(body) {
    const response = await fetch('/api/advanced-search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(englishSource ? { ...body, version: englishSource.id } : body),
    });
    return response.json();
}

// bare: the text had no search prefix, so a failed or empty search means
// it was neither a search nor a reference, and nothing else changes.
async function runSearch(query, { bare = false } = {}) {
    const corpora = getSelectedCorpora();
    if (!corpora.length) {
        setMessage('Choose at least one corpus under Options.', true);
        return;
    }

    const seq = ++search.seq;
    setMessage('Searching…');

    let data;
    try {
        data = await postSearch({ query, corpora });
    } catch (error) {
        console.error('Search error:', error);
        if (seq === search.seq) setMessage('Could not reach the server. Try again.', true);
        return;
    }
    if (seq !== search.seq) return;

    // Bare words in Latin letters are an English search, so its messages and its
    // empty results stand rather than becoming "not a search".
    if (bare) {
        if (!data.is_english_search && (data.error || !data.count)) {
            setMessage(NOT_A_COMMAND, true);
            return;
        }
        if (!data.error) remember(query);
    }

    if (data.error) {
        setMessage(data.is_english_search ? data.error : `Error: ${data.error}`, true);
        return;
    }

    setMessage('');
    if (data.is_english_search) {
        el('word-selection-panel').hidden = true;
        search.relativeData = null;
        displayEnglishResults(data);
    } else if (data.is_relative_search) {
        search.relativeData = data;
        displayWordSelectionPanel(data.source_verse);
        displayRelativeResults(data);
    } else {
        el('word-selection-panel').hidden = true;
        search.relativeData = null;
        if (data.is_inference_search) {
            displayInferenceResults(data);
        } else {
            displayResults(data);
        }
    }
}

// ============================================================================
// SEARCH PANE: results list
// ============================================================================

function showSearchIntro() {
    const container = el('results-container');
    container.replaceChildren(el('search-intro-template').content.cloneNode(true));
    container.scrollTop = 0;
}

// Back to the Search pane as it was on load. Browse, Analysis, and history are left alone.
function clearSearch() {
    search.seq += 1;   // a search still in flight must not repaint the old results
    clearTimeout(search.followTimer);
    search.hits = [];
    search.selected = -1;
    search.relativeData = null;
    el('word-selection-panel').hidden = true;
    setResultsCount('');
    setMessage('');
    showSearchIntro();
}

function setResultsCount(text) {
    el('results-count').textContent = text;
}

function renderNoResults(text) {
    search.hits = [];
    search.selected = -1;
    el('results-container').innerHTML = `<div class="no-results">${escapeHtml(text)}</div>`;
}

// items: [{place: {book_code, chapter, verse, corpus}, reference, html}]
function renderHits(items, prefaceHtml = '') {
    search.hits = items.map(item => item.place);
    search.selected = -1;
    const container = el('results-container');
    container.innerHTML = prefaceHtml + items.map((item, i) => `
        <div class="result-item" role="option" aria-selected="false" data-index="${i}" data-ref="${escapeHtml(item.reference)}">
            ${item.html}
        </div>`).join('');
    container.scrollTop = 0;
}

function displayResults(data) {
    const groups = groupByVerse(data.results);
    setResultsCount(`${plural(data.count, 'result')}${data.limited ? ' (limited)' : ''}`);

    if (!groups.length) {
        renderNoResults('No results found.');
        return;
    }

    renderHits(groups.map(group => ({
        place: group,
        reference: group.reference,
        html: `
            <div class="result-header"><span class="result-reference">${escapeHtml(group.reference)}</span></div>
            <div class="result-verse">${group.tokens.length
                ? tokensHtml(group.tokens, t => (group.hitWords.has(t.word) ? 'hit' : ''))
                : escapeHtml(group.verse_text)}</div>
            ${resultEnglishHtml(group.english, group.chapter, group.verse)}`,
    })));
}

function englishMatchHtml(e) {
    return e.segments.map(([text, hit]) => (hit
        ? `<mark class="en-hit">${escapeHtml(text)}</mark>`
        : escapeHtml(text))).join('');
}

// One hit per matching English verse, placed at the Greek verse it sits beside.
function displayEnglishResults(data) {
    setResultsCount(`${plural(data.count, 'verse')}${data.limited ? ' (limited)' : ''}`);

    if (!data.count) {
        renderNoResults('No verses found.');
        return;
    }

    renderHits(data.results.map(result => ({
        place: { book_code: result.book_code, chapter: result.chapter, verse: result.verse, corpus: 'NT', english: true },
        reference: result.reference,
        html: `
            <div class="result-header">
                <span class="result-reference">${escapeHtml(result.reference)}</span>
                ${result.greek_reference !== result.reference
                    ? `<span class="result-note">Greek ${escapeHtml(result.greek_reference)}</span>`
                    : ''}
            </div>
            ${result.verse_tokens.length
                ? `<div class="result-verse" data-ref="${escapeHtml(result.greek_reference)}">${tokensHtml(result.verse_tokens)}</div>`
                : '<div class="result-meta">No Greek at this verse</div>'}
            <div class="result-english is-match">${result.english.map(englishMatchHtml).join(' ')}</div>`,
    })));
}

// One entry per verse, with the forms of the words that matched.
function groupByVerse(results) {
    const groups = new Map();
    results.forEach(result => {
        const key = `${result.book_code}-${result.chapter}-${result.verse}`;
        if (!groups.has(key)) {
            groups.set(key, {
                book_code: result.book_code,
                chapter: result.chapter,
                verse: result.verse,
                corpus: result.corpus,
                reference: result.reference,
                verse_text: result.verse_text || '',
                tokens: result.verse_tokens || [],
                english: result.english || null,
                hitWords: new Set(),
            });
        }
        groups.get(key).hitWords.add(result.word);
    });
    return [...groups.values()];
}

function sourceVerseHtml(source, wordsHtml, extraHtml = '') {
    return `
        <div class="source-verse-display" data-ref="${escapeHtml(source.reference)}">
            <h3>Source Verse: ${escapeHtml(source.reference)}</h3>
            <p class="verse-text">${wordsHtml}</p>
            ${extraHtml}
        </div>`;
}

function displayRelativeResults(data) {
    const count = data.results.length;
    setResultsCount(`${plural(count, 'result')}${data.limited ? ' (showing top 100)' : ''}`);

    if (!count) {
        renderNoResults('No similar verses found.');
        return;
    }

    const source = data.source_verse;
    const preface = sourceVerseHtml(source, source.verse_tokens ? tokensHtml(source.verse_tokens) : escapeHtml(source.text));

    renderHits(data.results.map(result => {
        const matched = new Set(result.matched_lemmas);
        return {
            place: result,
            reference: result.reference,
            html: `
                <div class="result-header">
                    <span class="result-reference">${escapeHtml(result.reference)}</span>
                    <span class="result-score" title="Similarity score based on matching lemmas">
                        Score ${result.score} (${plural(result.match_count, 'word')})
                    </span>
                </div>
                <div class="result-verse">${result.verse_tokens
                    ? tokensHtml(result.verse_tokens, t => (matched.has(t.lemma) ? 'matched' : ''))
                    : result.verse_text}</div>
                ${resultEnglishHtml(result.english, result.chapter, result.verse)}
                <div class="result-meta">Matched lemmas: <span class="greek">${escapeHtml(result.matched_lemmas.join(', '))}</span></div>`,
        };
    }), preface);
}

function posClass(pos) {
    return `pos-${(pos || 'unknown').toLowerCase()}`;
}

function buildHighlightedPattern(patterns) {
    return (patterns || []).map(p => {
        const posStr = (typeof p === 'string' ? p : p.pattern_str || p.pos || 'unknown').toLowerCase();
        return `<span class="${escapeHtml(posClass(posStr))}">${escapeHtml(posStr)}</span>`;
    }).join(' → ');
}

function displayInferenceResults(data) {
    const count = data.results.length;
    setResultsCount(plural(count, 'result'));

    if (!count) {
        renderNoResults('No verses with similar syntax found.');
        return;
    }

    const source = data.source_verse;
    const sourceWords = source.verse_tokens
        ? tokensHtml(source.verse_tokens, t => posClass(t.pos))
        : escapeHtml(source.text);
    const sourcePattern = source.pattern_objects
        ? buildHighlightedPattern(source.pattern_objects)
        : escapeHtml(source.pattern.join(' → '));
    const preface = sourceVerseHtml(source, sourceWords, `
        <div class="pattern-display">
            <strong>Syntactic Pattern:</strong> <code class="pattern-code">${sourcePattern}</code>
        </div>`);

    renderHits(data.results.map(result => ({
        place: result,
        reference: result.reference,
        html: `
            <div class="result-header">
                <span class="result-reference">${escapeHtml(result.reference)}</span>
                <span class="result-score" title="Similarity percentage based on syntactic structure">${result.similarity}% similar</span>
            </div>
            <div class="result-verse">${result.verse_tokens
                ? tokensHtml(result.verse_tokens, t => posClass(t.pos))
                : escapeHtml(result.verse_text)}</div>
            ${resultEnglishHtml(result.english, result.chapter, result.verse)}
            <div class="result-meta">
                Pattern: <code class="pattern-code">${result.pattern_objects
                    ? buildHighlightedPattern(result.pattern_objects)
                    : escapeHtml(result.pattern.join(' → '))}</code>
                (edit distance ${result.edit_distance}, length difference ${result.length_diff})
            </div>`,
    })), preface);
}

function selectHit(index, { scroll = true } = {}) {
    if (index < 0 || index >= search.hits.length) return;
    const container = el('results-container');

    const previous = container.querySelector('.result-item.selected');
    if (previous) {
        previous.classList.remove('selected');
        previous.setAttribute('aria-selected', 'false');
    }
    const item = container.querySelector(`.result-item[data-index="${index}"]`);
    item.classList.add('selected');
    item.setAttribute('aria-selected', 'true');
    search.selected = index;
    if (scroll) item.scrollIntoView({ block: 'nearest' });

    const place = search.hits[index];
    clearTimeout(search.followTimer);
    search.followTimer = setTimeout(async () => {
        if (place.english) {
            await showEnglishInBrowse();
            if (search.hits[search.selected] !== place) return;
        }
        goToVerse(place.book_code, place.chapter, place.verse, place.corpus || 'NT');
    }, BROWSE_FOLLOW_DELAY_MS);
}

// An English hit turns English on in Browse, so the matched verse is in view
// even when it has no Greek beside it.
async function showEnglishInBrowse() {
    if (browse.version || !englishSource) return;
    el('read-version').value = englishSource.id;
    await setVersion(englishSource.id);
}

function visibleHitCount() {
    const container = el('results-container');
    const item = container.querySelector('.result-item');
    if (!item || !item.offsetHeight) return 1;
    return Math.max(1, Math.floor(container.clientHeight / item.offsetHeight));
}

function handleResultsKey(e) {
    const last = search.hits.length - 1;
    if (last < 0) return;
    const current = search.selected;
    let next;

    switch (e.key) {
        case 'ArrowDown': next = current < 0 ? 0 : current + 1; break;
        case 'ArrowUp': next = current < 0 ? 0 : current - 1; break;
        case 'PageDown': next = Math.max(current, 0) + visibleHitCount(); break;
        case 'PageUp': next = Math.max(current, 0) - visibleHitCount(); break;
        case 'Home': next = 0; break;
        case 'End': next = last; break;
        default: return;
    }
    e.preventDefault();
    selectHit(Math.min(Math.max(next, 0), last));
}

function handleResultsClick(e) {
    const example = e.target.closest('[data-example]');
    if (example) {
        setCommandText(example.textContent);
        runCommand(example.textContent);
        return;
    }

    const item = e.target.closest('.result-item');
    if (!item) return;
    selectHit(Number(item.dataset.index), { scroll: false });
    if (TAB_LAYOUT.matches && !e.target.closest('.greek-word')) {
        showWorkspaceTab('browse');
    }
}

// ============================================================================
// SEARCH PANE: *rel word selection
// ============================================================================

function displayWordSelectionPanel(sourceVerse) {
    el('source-verse-ref').textContent = sourceVerse.reference;
    const text = el('source-verse-text');
    text.dataset.ref = sourceVerse.reference;
    text.innerHTML = sourceVerse.verse_tokens ? tokensHtml(sourceVerse.verse_tokens) : escapeHtml(sourceVerse.text);

    el('word-checkboxes').innerHTML = sourceVerse.words.map((wordData, index) => `
        <label class="word-checkbox ${wordData.weight >= 3 ? 'high-weight' : 'low-weight'}">
            <input type="checkbox" checked value="${index}" data-weight="${wordData.weight}">
            <span>${escapeHtml(wordData.lemma)} (${escapeHtml(wordData.pos)})</span>
        </label>`).join('');

    el('word-selection-panel').hidden = false;
}

function selectWords(filter) {
    document.querySelectorAll('#word-checkboxes input[type="checkbox"]').forEach(cb => {
        if (filter === 'all') cb.checked = true;
        else if (filter === 'none') cb.checked = false;
        else if (filter === 'important') cb.checked = Number(cb.dataset.weight) >= 3;
    });
}

async function performReSearch() {
    const current = search.relativeData;
    if (!current) {
        setMessage('Run a *rel search first.', true);
        return;
    }

    const selectedLemmas = [...document.querySelectorAll('#word-checkboxes input:checked')]
        .map(cb => current.source_verse.words[Number(cb.value)]);
    if (!selectedLemmas.length) {
        setMessage('Select at least one word.', true);
        return;
    }

    const corpora = getSelectedCorpora();
    if (!corpora.length) {
        setMessage('Choose at least one corpus under Options.', true);
        return;
    }

    const seq = ++search.seq;
    setMessage('Searching…');
    try {
        const data = await postSearch({
            query: `rel ${current.source_verse.reference}`,
            corpora,
            lemmas: selectedLemmas,
        });
        if (seq !== search.seq) return;
        if (data.error) {
            setMessage(`Error: ${data.error}`, true);
            return;
        }
        setMessage('');
        search.relativeData = data;
        displayRelativeResults(data);
    } catch (error) {
        console.error('Re-search error:', error);
        if (seq === search.seq) setMessage('Could not reach the server. Try again.', true);
    }
}

// ============================================================================
// BROWSE PANE
// ============================================================================

function setupBrowsePane() {
    el('read-book').addEventListener('change', () => {
        const bookCode = el('read-book').value;
        if (!bookCode) return;
        el('read-chapter').value = 1;
        navigateBrowse(bookCode, 1, null, browse.corpus);
    });

    const chapterInput = el('read-chapter');
    const openTypedChapter = () => {
        const bookCode = el('read-book').value;
        const chapter = parseInt(chapterInput.value, 10);
        if (bookCode && chapter > 0) navigateBrowse(bookCode, chapter, null, browse.corpus);
    };
    chapterInput.addEventListener('change', openTypedChapter);
    chapterInput.addEventListener('keydown', e => {
        if (e.key === 'Enter') openTypedChapter();
    });

    document.querySelectorAll('input[name="read-corpus"]').forEach(radio => {
        radio.addEventListener('change', () => {
            browse.corpus = radio.value;
            populateBookSelect(browse.corpus);
        });
    });

    document.querySelectorAll('input[name="display-mode"]').forEach(radio => {
        radio.addEventListener('change', () => setDisplayMode(radio.value));
    });

    el('read-version').addEventListener('change', e => setVersion(e.target.value));

    el('browse-body').addEventListener('scroll', handleBrowseScroll);
}

// LXX chapters have no English rows yet, so they stay Greek-only.
function wantsEnglish() {
    return Boolean(browse.version) && browse.corpus === 'NT';
}

async function setVersion(id, { save = true } = {}) {
    browse.version = id;
    if (save) {
        try {
            if (id) localStorage.setItem(VERSION_KEY, id);
            else localStorage.removeItem(VERSION_KEY);
        } catch {
            // The choice still applies for this session.
        }
    }
    el('workspace').classList.toggle('show-english', Boolean(id));

    if (!browse.chapters.size) return;
    const gen = browse.generation;
    await loadEnglish([...browse.chapters.values()]);
    if (gen === browse.generation) rerenderKeepingPlace();
}

// Fetch the English for chapters that do not have it yet. A chapter whose fetch
// fails stays Greek-only rather than showing every verse as a gap.
async function loadEnglish(chapters) {
    if (!wantsEnglish()) return;
    const { bookCode, version } = browse;
    await Promise.all(chapters.filter(ch => !ch.english).map(async ch => {
        try {
            const params = new URLSearchParams({ source: version, book_code: bookCode, chapter: ch.chapter });
            const response = await fetch(`/api/verse-text?${params}`);
            if (response.ok) ch.english = (await response.json()).verses;
        } catch (error) {
            console.error('Error loading English text:', error);
        }
    }));
}

function syncBrowseControls(bookCode, chapter, corpus) {
    const corpusRadio = document.querySelector(`input[name="read-corpus"][value="${corpus}"]`);
    if (corpusRadio && !corpusRadio.checked) corpusRadio.checked = true;
    if (browse.corpus !== corpus || el('read-book').options.length <= 1) {
        browse.corpus = corpus;
        populateBookSelect(corpus);
    }
    el('read-book').value = bookCode;
    if (document.activeElement !== el('read-chapter')) el('read-chapter').value = chapter;
}

async function fetchChapters(bookCode, chapter, corpus, context) {
    const response = await fetch('/api/read', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ book_code: bookCode, chapter, corpus, context }),
    });
    return response.json();
}

// Navigation the user asked for directly wins over a pending follow of the selected hit.
function navigateBrowse(bookCode, chapter, verse = null, corpus = 'NT') {
    clearTimeout(search.followTimer);
    goToVerse(bookCode, chapter, verse, corpus);
}

// Move Browse to a chapter, and to a verse in it when verse is given.
async function goToVerse(bookCode, chapter, verse = null, corpus = 'NT') {
    syncBrowseControls(bookCode, chapter, corpus);

    if (browse.bookCode === bookCode && browse.corpus === corpus && browse.chapters.has(chapter)) {
        revealVerse(chapter, verse);
        return;
    }

    const gen = ++browse.generation;
    Object.assign(browse, {
        bookCode,
        corpus,
        chapters: new Map(),
        loadingAdjacent: false,
        hasMoreBefore: true,
        hasMoreAfter: true,
        current: null,
    });
    const body = el('browse-body');
    body.innerHTML = '<div class="loading-indicator">Loading…</div>';

    let data;
    try {
        data = await fetchChapters(bookCode, chapter, corpus, 1);
    } catch (error) {
        console.error('Error loading chapters:', error);
        if (gen === browse.generation) body.innerHTML = '<p class="pane-empty">Could not load the text. Try again.</p>';
        return;
    }
    if (gen !== browse.generation) return;

    if (data.error || !data.chapters.some(c => c.chapter === chapter)) {
        body.innerHTML = `<p class="pane-empty">${escapeHtml(data.error || `Chapter ${chapter} is not in this book.`)}</p>`;
        return;
    }

    await loadEnglish(data.chapters);
    if (gen !== browse.generation) return;

    data.chapters.forEach(ch => browse.chapters.set(ch.chapter, ch));
    browse.hasMoreBefore = !browse.chapters.has(1);
    browse.hasMoreAfter = browse.chapters.has(chapter + 1);
    renderAllChapters();
    revealVerse(chapter, verse);
}

// One row per verse number in either text: the Greek words (null when the Greek has
// no such verse) and the English verses that sit beside it (empty for a gap).
function alignedRows(ch) {
    const english = new Map();
    ch.english.forEach(e => {
        if (!english.has(e.canon_verse)) english.set(e.canon_verse, []);
        english.get(e.canon_verse).push(e);
    });
    const greek = new Map(ch.verses.map(v => [v.verse, v.words]));
    const numbers = [...new Set([...greek.keys(), ...english.keys()])].sort((a, b) => a - b);
    return numbers.map(verse => ({ verse, words: greek.get(verse) || null, english: english.get(verse) || [] }));
}

function greekParagraphHtml(ch, ref) {
    return `<div class="paragraph-content">${ch.verses.map(v => `
        <span class="verse-item" data-verse="${v.verse}" data-ref="${escapeHtml(ref(v.verse))}"><sup class="verse-number">${v.verse}</sup><span class="verse-text">${tokensHtml(v.words)}</span></span>`).join(' ')}</div>`;
}

function englishParagraphHtml(ch) {
    return `<div class="paragraph-content paragraph-english">${ch.english.map(e => `
        <span class="en-verse"><sup class="verse-number">${escapeHtml(englishNumber(e, ch.chapter))}</sup>${escapeHtml(e.text)}</span>`).join(' ')}</div>`;
}

function chapterHtml(ch) {
    const paragraph = browse.displayMode === 'paragraph';
    const english = wantsEnglish() && ch.english;
    const ref = verse => `${ch.book_abbrev} ${ch.chapter}:${verse}`;
    let verses;

    if (paragraph && english) {
        verses = `<div class="paragraph-columns">${greekParagraphHtml(ch, ref)}${englishParagraphHtml(ch)}</div>`;
    } else if (paragraph) {
        verses = greekParagraphHtml(ch, ref);
    } else if (english) {
        verses = alignedRows(ch).map(row => `
            <div class="verse-item has-english" data-verse="${row.verse}" data-ref="${escapeHtml(ref(row.verse))}">
                <div class="verse-number">${row.verse}</div>
                <div class="verse-text">${row.words ? tokensHtml(row.words) : ''}</div>
                ${row.english.length
                    ? `<div class="verse-english">${englishTextHtml(row.english, ch.chapter, row.verse)}</div>`
                    : `<div class="verse-english is-gap" title="The ${escapeHtml(browse.version.toUpperCase())} has no text at this verse">—</div>`}
            </div>`).join('');
    } else {
        verses = ch.verses.map(v => `
            <div class="verse-item" data-verse="${v.verse}" data-ref="${escapeHtml(ref(v.verse))}">
                <div class="verse-number">${v.verse}</div>
                <div class="verse-text">${tokensHtml(v.words)}</div>
            </div>`).join('');
    }

    return `
        <div class="chapter-section${paragraph ? ' paragraph-mode' : ''}" data-chapter="${ch.chapter}">
            <div class="chapter-header">${escapeHtml(ch.book_name)} ${ch.chapter}</div>
            ${verses}
        </div>`;
}

function renderAllChapters() {
    const sorted = [...browse.chapters.values()].sort((a, b) => a.chapter - b.chapter);
    el('browse-body').innerHTML = sorted.map(chapterHtml).join('');
    markCurrentVerse();
}

function markCurrentVerse() {
    const body = el('browse-body');
    body.querySelectorAll('.verse-item.current').forEach(v => v.classList.remove('current'));
    if (!browse.current || !browse.current.verse) return null;
    const verseEl = body.querySelector(
        `.chapter-section[data-chapter="${browse.current.chapter}"] .verse-item[data-verse="${browse.current.verse}"]`
    );
    if (verseEl) verseEl.classList.add('current');
    return verseEl;
}

function revealVerse(chapter, verse) {
    browse.current = { chapter, verse };
    const body = el('browse-body');
    const verseEl = markCurrentVerse();

    if (isHidden(body)) {
        browse.pendingReveal = true;
        return;
    }
    browse.pendingReveal = false;

    if (verseEl && verse > 1) {
        verseEl.scrollIntoView({ block: 'center' });
    } else {
        const section = body.querySelector(`.chapter-section[data-chapter="${chapter}"]`);
        if (section) body.scrollTop = section.offsetTop;
    }
}

function setDisplayMode(mode) {
    browse.displayMode = mode;
    if (browse.chapters.size) rerenderKeepingPlace();
}

function rerenderKeepingPlace() {
    keepingBrowsePlace(renderAllChapters);
}

// Run change(), then scroll Browse back to the verse that was at the top.
function keepingBrowsePlace(change) {
    const anchor = browse.chapters.size ? firstVisibleVerse() : null;
    change();
    if (anchor) {
        const verseEl = el('browse-body').querySelector(
            `.chapter-section[data-chapter="${anchor.chapter}"] .verse-item[data-verse="${anchor.verse}"]`
        );
        if (verseEl) verseEl.scrollIntoView({ block: 'start' });
    }
}

function firstVisibleVerse() {
    const body = el('browse-body');
    const top = body.getBoundingClientRect().top;
    for (const verseEl of body.querySelectorAll('.verse-item')) {
        if (verseEl.getBoundingClientRect().bottom > top + 30) {
            return {
                chapter: Number(verseEl.closest('.chapter-section').dataset.chapter),
                verse: Number(verseEl.dataset.verse),
            };
        }
    }
    return null;
}

function handleBrowseScroll() {
    const body = el('browse-body');
    if (!browse.chapters.size) return;
    updateChapterField();
    if (browse.loadingAdjacent) return;

    const numbers = [...browse.chapters.keys()];
    if (body.scrollTop < 300 && browse.hasMoreBefore) {
        loadAdjacentChapter(Math.min(...numbers) - 1, 'before');
    } else if (body.scrollTop + body.clientHeight > body.scrollHeight - 300 && browse.hasMoreAfter) {
        loadAdjacentChapter(Math.max(...numbers) + 1, 'after');
    }
}

function updateChapterField() {
    const input = el('read-chapter');
    if (document.activeElement === input) return;
    const body = el('browse-body');
    const top = body.getBoundingClientRect().top;
    for (const section of body.querySelectorAll('.chapter-section')) {
        if (section.getBoundingClientRect().bottom > top + 40) {
            input.value = section.dataset.chapter;
            return;
        }
    }
}

async function loadAdjacentChapter(chapter, direction) {
    if (chapter < 1) {
        browse.hasMoreBefore = false;
        return;
    }
    const gen = browse.generation;
    browse.loadingAdjacent = true;

    try {
        const data = await fetchChapters(browse.bookCode, chapter, browse.corpus, 0);
        if (gen !== browse.generation) return;

        const ch = data.chapters && data.chapters[0];
        if (data.error || !ch) {
            if (direction === 'before') browse.hasMoreBefore = false;
            else browse.hasMoreAfter = false;
            return;
        }

        await loadEnglish([ch]);
        if (gen !== browse.generation) return;

        browse.chapters.set(ch.chapter, ch);
        if (ch.chapter === 1) browse.hasMoreBefore = false;

        const body = el('browse-body');
        const template = document.createElement('template');
        template.innerHTML = chapterHtml(ch).trim();
        const section = template.content.firstElementChild;

        if (direction === 'before') {
            const heightBefore = body.scrollHeight;
            body.prepend(section);
            body.scrollTop += body.scrollHeight - heightBefore;
        } else {
            body.append(section);
        }
    } catch (error) {
        console.error('Error loading adjacent chapter:', error);
    } finally {
        if (gen === browse.generation) browse.loadingAdjacent = false;
    }
}

// ============================================================================
// ANALYSIS PANE
// Hover shows a word after a short delay; click pins it; Freeze holds it.
// ============================================================================

function setupAnalysisPane() {
    document.addEventListener('mouseover', e => {
        const word = e.target.closest('.greek-word');
        if (word) scheduleHover(word);
    });
    document.addEventListener('mouseout', e => {
        const word = e.target.closest('.greek-word');
        if (word && !word.contains(e.relatedTarget)) clearTimeout(analysis.hoverTimer);
    });
    document.addEventListener('click', e => {
        const word = e.target.closest('.greek-word');
        if (word) handleWordClick(word);
    });
    el('freeze-btn').addEventListener('click', toggleFreeze);
}

function refFor(wordEl) {
    const holder = wordEl.closest('[data-ref]');
    return holder ? holder.dataset.ref : null;
}

function scheduleHover(wordEl) {
    if (analysis.frozen || analysis.pinnedId) return;
    const id = wordEl.dataset.wordId;
    if (!id) return;
    clearTimeout(analysis.hoverTimer);
    analysis.hoverTimer = setTimeout(() => showWord(id, refFor(wordEl)), HOVER_DELAY_MS);
}

function handleWordClick(wordEl) {
    clearTimeout(analysis.hoverTimer);
    if (analysis.frozen) return;
    const id = wordEl.dataset.wordId;
    if (!id) return;

    if (analysis.pinnedId === id) {
        setPinned(null);
        return;
    }
    setPinned(id);
    showWord(id, refFor(wordEl));
}

function setPinned(id) {
    analysis.pinnedId = id;
    document.querySelectorAll('.greek-word.pinned').forEach(w => w.classList.remove('pinned'));
    if (id) {
        document.querySelectorAll(`.greek-word[data-word-id="${id}"]`).forEach(w => w.classList.add('pinned'));
    }
    const shown = analysis.cache.get(analysis.shownId);
    if (shown) renderAnalysis(shown, analysis.shownRef);
}

function toggleFreeze() {
    analysis.frozen = !analysis.frozen;
    el('freeze-btn').setAttribute('aria-pressed', String(analysis.frozen));
    if (analysis.frozen) {
        clearTimeout(analysis.hoverTimer);
        analysis.requestSeq += 1;
        el('analysis-body').classList.remove('loading');
    } else if (analysis.pinnedId) {
        setPinned(null);
    }
}

async function showWord(id, ref) {
    analysis.shownId = id;
    analysis.shownRef = ref;
    const seq = ++analysis.requestSeq;
    const body = el('analysis-body');

    let data = analysis.cache.get(id);
    if (!data) {
        body.classList.add('loading');
        try {
            const response = await fetch(`/api/word-info?id=${encodeURIComponent(id)}`);
            data = await response.json();
            if (!data.error) analysis.cache.set(id, data);
        } catch (error) {
            data = { error: 'Could not load word info.' };
        }
        if (seq !== analysis.requestSeq) return;
    }
    renderAnalysis(data, ref);
}

function parsingText(data) {
    const parts = [];
    if (data.pos) parts.push(capitalize(data.pos));
    if (data.tense) parts.push(capitalize(data.tense));
    if (data.voice) parts.push(capitalize(data.voice));
    if (data.mood) parts.push(capitalize(data.mood));
    if (data.person) parts.push(data.person + ' person');
    if (data.case) parts.push(capitalize(data.case));
    if (data.number) parts.push(capitalize(data.number));
    if (data.gender) parts.push(capitalize(data.gender));
    return parts.length ? parts.join(' · ') : '(indeclinable)';
}

function renderAnalysis(data, ref) {
    const body = el('analysis-body');
    body.classList.remove('loading');

    if (data.error) {
        body.innerHTML = `<p class="pane-empty">${escapeHtml(data.error)}</p>`;
        return;
    }

    const pinned = analysis.pinnedId !== null && analysis.pinnedId === analysis.shownId;
    const bookLabel = data.book_abbrev || data.book_name || 'this book';

    body.innerHTML = `
        <div class="an-source">
            <span>${escapeHtml(ref || data.book_name || '')}</span>
            ${pinned ? '<span class="an-pinned" title="Click the word again to unpin">Pinned</span>' : ''}
        </div>
        <div class="an-word">${escapeHtml(data.word)}</div>
        <div class="an-parse">
            <span class="an-lemma">${escapeHtml(data.lemma)}</span><span class="an-code" title="MorphGNT morphology code">${escapeHtml(data.morph_code || '')}</span>
            <div class="an-parsing">${escapeHtml(parsingText(data))}</div>
        </div>
        <div class="an-gloss">
            <span class="an-label">Gloss</span>
            ${escapeHtml(data.gloss || '(no gloss available)')}
        </div>
        <div class="an-freq">
            <span title="Occurrences of this lemma in ${escapeHtml(data.book_name)}"><strong>${data.book_count}×</strong> in ${escapeHtml(bookLabel)}</span>
            <span title="Occurrences of this lemma in the Greek New Testament"><strong>${data.nt_count}×</strong> in NT</span>
        </div>`;

    el('analysis-tab-word').textContent = data.word;
}
