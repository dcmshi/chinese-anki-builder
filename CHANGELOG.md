# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

## [Unreleased]

### Added

- **`--wordlist`: build a deck from a vocabulary list** (e.g. one HSK level)
  instead of selecting words by frequency. One card per listed word, in list
  order, single-character words included. TXT (one word per line) or CSV/TSV
  with columns matched by header name: word, and optional sentence, pinyin
  and definition. List pinyin/definition become the card's overrides.
- Combine with `--input book.epub` to take example sentences from a book;
  otherwise the list's sentence column is used, or the card is word-only.
- Word-only cards: the front template shows the word when the Sentence field
  is empty (the preview matches); `--cloze` drops them, as cloze notes need a
  deletion.

### Fixed

- Python 3.9 (the supported minimum) failed at import: `utils/file_utils.py`
  used `str | Path` annotations, which 3.9 evaluates and rejects.

### Changed

- Type checking with ty (`uv run ty check`, dev dependency, configured in
  `pyproject.toml`); the repo-health suite enforces it alongside ruff.
- Book reading and translation-system setup in `main.py`, and batch sentence
  translation in `process/word_selector.py`, are factored into shared helpers
  (`read_book`, `init_translation_manager`, `translate_sentences`).

## [0.8.0] - 2026-08-05

Pre-import QC moves into the browser: review rendered cards instead of
spreadsheet rows, then build from what you approved.

### Added

- **`--review-ui`: pre-import QC in a browser.** Writes a self-contained
  editable HTML page that renders every card with the real card styling,
  then lets the reviewer edit fields inline, drop cards, and filter, before
  downloading a CSV that `--from-review` consumes unchanged. It stops the
  pipeline at the same point `--review` does, so dropped cards never cost
  audio downloads, and the two flags may be combined. Sentence, sentence
  pinyin, translation, word pinyin and definition are editable; word,
  frequency and chapter are read-only and round-trip untouched. Editing a
  sentence flags its pinyin as possibly stale, since pypinyin cannot run in
  the browser. No server, no external assets, no new runtime dependency.

### Changed

- **Card appearance extracted to `anki/card_render.py`.** `PAGE_CSS`, the
  cloze face helpers and card field resolution moved out of
  `anki/preview.py` so the preview and the review page render identically
  without duplicating styling that has to track `anki/templates.py`.
  Preview output is unchanged.
- The audio-skip notice in review mode no longer names a single flag, since
  `--review` and `--review-ui` share that stop.
- Repo reformatted with black; the tree had drifted from the pinned config,
  so the documented `uv run black .` rewrote 25 untouched files.

### Testing

- Playwright added to the `dev` group (never a runtime dependency) for
  browser round-trip tests of the page's JavaScript CSV writer — the one
  code path plain pytest cannot reach, and where RFC 4180 quoting decides
  whether definitions containing commas and quotes survive. Tests are marked
  `browser` and skip cleanly when Playwright or its browser binary is
  absent, so a fresh checkout still passes `uv run pytest tests/`.
- Suite 454 → 498 tests.

## [0.7.0] - 2026-07-24

Repo-wide bug-fix release: the 2026-07-24 audit (see TODO.md) closed out,
36 of 38 findings actioned and 2 rejected with reasons. Suite 334 → 454
tests, ruff-clean.

### Fixed

- **EPUB extraction injected spaces mid-word**: text nodes were joined with
  a space, so per-character inline markup (ruby, font spans — routine in
  Chinese EPUBs) turned `你好吗` into `你 好 吗`. Those spaces polluted
  cards, pinyin and TTS text, and silently broke the `word in sentence`
  checks behind highlighting and cloze deletion. Blocks are now separated
  by newlines and text within a block is joined with nothing
- **One bad sentence downgraded a whole book's translations**:
  `translate_batch` was all-or-nothing, and the pipeline submits every
  example sentence as one batch, so a single echoed/malformed sentence sent
  the entire book to the lower-quality fallback chain. Failures are now
  isolated per item (HY-MT's override included)
- **Caches are written atomically** (`os.replace` via a sibling temp file):
  CC-CEDICT, HSK word lists, TTS MP3s, the persistent translation cache and
  stats JSON. An interrupted write used to leave a truncated file that
  parses fine and is then trusted forever
- **One malformed PDF page no longer aborts the book**: per-page
  `extract_text()` failures are logged with the page number and skipped
- **Interrupted NLLB download no longer bricks the backend**: an unloadable
  cached model is discarded and re-fetched once instead of raising on every
  future run
- **Fallback translations consult the persistent cache**: fallback results
  were written to it but never read back, so re-runs repeated full model
  inference
- **`--from-review` frequencies survive spreadsheets**: Excel rewrites an
  integer column as `5.0`, which `int()` rejected — the card came back with
  `frequency=0`
- **`……` ends a sentence**: fiction-standard ellipsis runs were not
  terminators, merging passages into mega-sentences that then exceeded
  `max_sentence_length` and got skipped. A lone `…` still stays
  mid-sentence, and a leading `……`/`——` is kept as a dialogue opener
- **Unusable example sentences are rejected**: with no in-range match, the
  shortest match of *any* length was used, so a multi-thousand-character
  blob could land on a card and in gTTS
- **Invalid cloze notes are skipped** (with a count) instead of shipping
  notes Anki rejects for having no deletion
- **CC-CEDICT backend reports its real state**: `initialize()` returned True
  even with no dictionary set, so it could be announced as ready, selected
  as active, and return "" for everything
- **Extractors fail with the file path** instead of a raw library
  traceback; the PDF is read into memory so its handle isn't held open
  (which locks the file on Windows)
- **HTML escaping is consistent**: `Word`, `Chapter`, `Definition` and
  translations are escaped like `Sentence` already was — chapter titles come
  from raw EPUB headings, and the HTML preview escaped them while the deck
  didn't
- **Unknown NLLB language codes raise** instead of silently translating
  zh→en (a typo produced plausible-looking output for the wrong pair)
- **CJK Extension A and compatibility ideographs count as Chinese**
  (U+3400–U+4DBF, U+F900–U+FAFF); older/classical text and names were
  treated as punctuation
- **Windows reserved filenames** (`CON`, `NUL`, `COM1`, …) are suffixed, so
  a deck named after one can be written at all
- **`hsk_levels` from config is validated**: a scalar used to raise a raw
  `TypeError` deep in the pipeline
- **`--stats` works in `--review` mode** (the early return skipped it
  silently), and `--tts` now says it is ignored there
- **`multi_char_words` stat means what it says**: it reported the post-HSK
  count; the HSK-filtered pool is exported separately as
  `words_within_hsk_levels`
- **BOM tolerance**: `config.yaml` and hand-placed HSK lists are read as
  `utf-8-sig` like the rest of the project
- **TTS cache key includes the voice**, so changing `lang` can't serve the
  other voice's audio (default `zh-CN` keys are unchanged, existing caches
  stay valid)
- **Batch/length mismatch is reported** rather than `zip()`-truncated,
  which left tail sentences untranslated with no clue why
- Missing-definition warnings are summarized once instead of one `print`
  per card garbling the progress bar
- Mixed-script tokens (`iPhone手机`, `QQ群`) no longer consume top-N slots
  only to be dropped later as undefined
- Non-linear EPUB spine items (`linear="no"` auxiliary content) are no
  longer extracted as chapters
- A backend that fails to initialize is not retried per sentence
- `parse_hsk_levels` tolerates a trailing comma and reports non-numeric
  fields with its friendly message

### Added

- `--no-cloze` / `--no-tts` / `--no-tts-sentences`: the boolean flags use
  `argparse.BooleanOptionalAction`, so a `true` in `config.yaml` can be
  turned off for a single run
- `ANKI_CHINESE_DATA_DIR` to relocate the data/cache directory. An
  installed (non-source) copy now caches under a per-user data directory
  instead of writing ~1GB of models into `site-packages`
- Only the active translation backend is loaded at startup; fallbacks
  initialize on first use, so installing all extras no longer holds HY-MT,
  NLLB and Argos in RAM simultaneously
- `utils.file_utils`: `atomic_output_path` / `atomic_write_bytes` /
  `atomic_write_text`; `utils.chinese_utils.is_han_only`;
  `process.hsk_filter.validate_hsk_levels`;
  `translate.base.TranslationBackend.try_initialize`

### Changed

- Chapter text from EPUBs now contains newlines between blocks (they are
  collapsed by `clean_text`, which also means EPUB page-number artifacts get
  the same line-based filtering PDFs already had)

## [0.6.0] - 2026-07-15

### Added

- **Static HTML card preview** (`--preview cards.html`): self-contained
  page rendering every card front/back with the real card styling
  (regular and cloze); works alongside `--review` and `--from-review`
- **Known-words filtering** (`--known-words` / `known_words_file`): plain
  text list (one per line; comma/space separated accepted; `#` comments)
  excluded before top-N selection so decks fill with new vocabulary;
  excluded count exported in stats
- **Sentence audio** (`--tts-sentences` / `enable_sentence_tts`): gTTS
  audio for the example sentence, cached and deduplicated across cards.
  Both note models gain a SentenceAudio field appended last, so decks
  built before this version reimport with fields still aligned

## [0.5.0] - 2026-07-15

### Added

- **Pre-import QC review workflow**: `--review cards.csv` stops the
  pipeline after card creation and writes one editable row per card
  (UTF-8 BOM, Excel-friendly); `--from-review cards.csv` builds the deck
  from the reviewed file with no re-extraction or re-translation. Deleted
  or blanked rows drop cards; every edited field is authoritative —
  WordCard gained `word_pinyin` / `definition` overrides that both note
  types honor, so a wrong CEDICT sense can be fixed by hand

## [0.4.0] - 2026-07-15

Translation state-of-the-art release: findings from the 2026-07-15 audit
(see TODO.md), all action items implemented. Suite 261 → 290 tests.

### Added

- **HY-MT1.5 backend** (`uv sync --extra hymt`): Tencent's WMT25-winning
  translation model line on llama.cpp (GGUF), new top quality tier (95).
  Default 1.8B Q4_K_M (~1GB); 7B build and revision pinning via config/env
- **Batch translation**: example sentences are translated in one
  deduplicated `translate_batch` call — a single CTranslate2 batch for
  NLLB (several times faster than per-sentence calls); failed items degrade
  through the per-item fallback chain
- **Persistent translation cache** (`data/cache/translations.json`): keyed
  by backend + language pair + text, so re-running a book skips
  re-translation and backend upgrades never serve stale output
  (`translation_cache: false` to disable)
- **Translation config keys**: `preferred_backend` (force hymt/nllb/argos/
  cedict), `prefer_offline` (was hardcoded), `translation_cache`, NLLB
  decoding params, model revision pins

### Changed

- NLLB decoding hardened: beam 4, no-repeat-ngram 3, input/decoding length
  caps (NLLB is prone to repetition loops on noisy input)
- Argos init logs the installed zh→en package version (audit trail; Argos
  has no revision pinning)

### Fixed

- The YAML config is now passed through to translation backends —
  documented keys like `nllb_model_repo` previously only worked as env vars

## [0.3.0] - 2026-07-09

Full-repo audit release: every P0-P6 item in TODO.md addressed, one commit
per fix/feature, with regression tests throughout (48 → 223 tests, 85%
coverage).

### Added

- **HSK level filtering** (`--hsk` / `hsk_levels` config): HSK 3.0 word
  lists auto-downloaded and cached; applied before top-N selection
- **TTS word audio** (`--tts`): gTTS MP3s, cached by text hash, bundled
  into the .apkg as media with `[sound:...]` fields
- **Stats export** (`--stats` / `stats_file`): counts, skip reasons, token
  coverage, active backend, and per-card word list as JSON
- **Cloze deletion cards** (`--cloze` / `cloze` config) with their own
  note type and GUID namespace
- **PDF chapter detection**: heuristic splitting on 第X章/节/回 headings
  with front-matter handling and single-chapter fallback
- **Chapter Anki tags** (`chapter::<title>`) for per-chapter filtering
- **Inline word highlighting**: the target word is highlighted inside the
  example sentence (HTML-escaped), front shows just the sentence

### Changed

- EPUB chapters extracted in spine (reading) order; navigation documents
  no longer appear as chapters
- CC-CEDICT duplicate entries resolved by preference (common words over
  proper nouns, then most definitions) instead of last-line-wins
- Word pinyin from CC-CEDICT converted from numbered (`ni3 hao3`) to tone
  marks (`nǐ hǎo`) to match sentence pinyin
- Note GUIDs use the full 128-bit hash (were truncated to 32 bits, risking
  silent overwrites on import; old decks re-import as new notes)
- Example-sentence lookup uses a character-bigram index (~10x faster at
  novel scale, byte-identical results)
- Argos initialization checks for a cached model before touching the
  network; cached/offline runs make no requests
- An explicitly passed `--config` path that doesn't exist is now an error
- Dev dependencies consolidated into the `dev` dependency group

### Fixed

- Page-number lines are actually removed now (line filtering ran after
  newlines had been collapsed, so it never matched)
- Neural backends raise on failure instead of returning the source text,
  so the fallback chain engages and Chinese never appears as its own
  "translation" (failures are also never cached)
- Wheel packaging ships `translate/` and `main.py` (the installed
  `anki-chinese` entry point previously crashed with ImportError)
- `analyze_coverage.py` had unterminated string literals (didn't compile)
  and crashed on Windows cp1252 consoles
- Corrupted CC-CEDICT downloads raise actionable guidance instead of a raw
  `BadGzipFile` traceback
- `.gitignore` covers all of `data/` (NLLB model dir, TTS cache)
- Removed dead code (`translate_with_context`, `get_full_text`)

## [0.2.0] - 2026-02-09

### Added

#### Translation System (Major Feature)
- **Pluggable translation architecture** with multiple backend support
- **Argos Translate backend** - Offline neural machine translation (quality: 80/100)
- **CC-CEDICT backend** - Word-by-word fallback translation (quality: 40/100)
- **TranslationManager** - Automatic backend selection and fallback
- Quality-based backend ranking and selection
- Python version compatibility checking (Argos requires 3.12-3.13)
- Translation documentation (TRANSLATION.md)

#### User Experience
- **Progress bars** using tqdm for long-running operations
  - Card creation progress (shows speed, ETA, percentage)
  - Deck building progress
- **Dark theme** optimized for Anki's charcoal background
  - High contrast text (#e8e8e8 on #2b2b2b)
  - Improved readability for all text elements
  - WCAG AAA accessibility compliance

#### Quality Improvements
- **Sentence pinyin** generation (full sentence with tone marks)
- **Sentence translation** with improved quality
  - Particle handling (的, 了, 着, 过, 吗, 呢)
  - Verb prefix cleaning
  - Better punctuation and capitalization
- **Definition filtering** - Cards only created for words with valid definitions
- **Unit tests** - 24 tests covering core functionality (52% coverage)
- Test coverage tracking with pytest-cov

#### Documentation
- TESTING.md - Comprehensive testing guide
- TRANSLATION.md - Translation backend documentation
- QUICKSTART.md - Step-by-step usage guide
- Recommended deck sizes and coverage goals
- Example workflows for different use cases

### Changed
- Card template now hides pinyin on front (revealed on back)
- Improved translation quality with particle filtering
- Updated card CSS for dark theme compatibility
- CC-CEDICT integration now auto-downloads on first run

### Fixed
- Windows console UTF-8 encoding for Chinese characters
- Definition validation to prevent empty cards
- Character name filtering (excluded from decks)

## [0.1.0] - 2026-02-09

### Added

#### Core Features
- **EPUB extraction** with chapter detection (ebooklib + BeautifulSoup4)
- **PDF extraction** (PyPDF2)
- **Text processing**
  - Chinese tokenization using jieba
  - Word frequency analysis
  - Multi-character word filtering (2+ characters)
  - Top-N word selection by frequency
- **Dictionary integration**
  - CC-CEDICT auto-download and caching
  - Word definition lookup
  - Pinyin conversion (pypinyin with CEDICT fallback)
- **Anki deck generation**
  - Beautiful card templates with CSS
  - Deterministic note IDs (hash-based)
  - Chapter tagging
- **CLI interface** with argparse
- **Configuration** support (YAML)

#### Project Setup
- uv-based dependency management (Python 3.9+)
- Modular project structure
- pyproject.toml for package management
- Comprehensive documentation (README.md, CLAUDE.md)

### Technical Details

#### Dependencies (pyproject.toml)

**Core:**
- jieba >= 0.42.1 (Chinese tokenization)
- pypinyin >= 0.51.0 (Pinyin conversion)
- genanki >= 0.13.0 (Anki deck generation)
- ebooklib >= 0.18 (EPUB parsing)
- beautifulsoup4 >= 4.12.0 (HTML parsing)
- PyPDF2 >= 3.0.1 (PDF extraction)
- pyyaml >= 6.0.1 (Configuration)
- requests >= 2.31.0 (Downloads)
- argostranslate >= 1.11.0 (Neural MT)
- tqdm >= 4.67.3 (Progress bars)

**Dev:**
- pytest >= 8.4.2 (Testing)
- pytest-cov >= 7.0.0 (Coverage)
- black >= 23.0.0 (Formatting)
- ruff >= 0.1.0 (Linting)

## Implementation Status

### ✅ Production Ready

- [x] EPUB extraction with chapters
- [x] PDF extraction (basic)
- [x] Text cleaning and sentence splitting
- [x] Chinese tokenization (jieba)
- [x] Word frequency analysis
- [x] Multi-character word filtering
- [x] Top-N word selection
- [x] CC-CEDICT integration
- [x] Pinyin generation (word + sentence)
- [x] Sentence translation (neural MT + fallback)
- [x] Example sentence matching
- [x] Definition validation
- [x] Anki deck generation
- [x] Dark theme card templates
- [x] Progress bars
- [x] Unit tests (24 tests)
- [x] CLI interface
- [x] Configuration support

### ⏳ Planned / Not Implemented

- [ ] HSK level filtering (needs HSK word lists)
- [ ] TTS audio generation with gTTS
- [ ] Statistics export (JSON/CSV)
- [ ] Cloze deletion cards
- [ ] Advanced chapter detection
- [ ] Translation caching
- [ ] Batch translation optimization

## Performance Benchmarks

### 三体全集 (The Three-Body Problem)

**Input:**
- File size: 1.9MB EPUB
- Chapters: 87
- Sentences: 23,844
- Total tokens: 457,776
- Unique words: 30,328
- Multi-character words: 28,723

**Processing Times:**
- Extraction & cleaning: ~5 seconds
- Tokenization: ~3 seconds
- Word selection: <1 second
- Card creation (300 words): ~10 seconds
- Card creation (3000 words): ~90 seconds
- Deck building: <1 second

**Output (90% coverage, 3000 words, min-freq 5):**
- Cards created: 2,546
- File size: 1.1MB .apkg
- Coverage: ~90% of book content

**Translation Speed:**
- Argos Translate: ~30-50 words/second
- CC-CEDICT: ~100+ words/second (faster but lower quality)

## Coverage Analysis

Word frequency follows Zipf's law distribution:

| Cards | Coverage | Use Case |
|-------|----------|----------|
| 100 | ~45% | Quick vocabulary boost |
| 300 | ~60% | Common vocabulary |
| 500 | ~68% | Intermediate learners |
| 1,000 | ~77% | Advanced learners |
| 2,000 | ~85% | Comprehensive study |
| 3,000 | ~90% | Near-complete coverage (recommended) |
| 5,000 | ~94% | Exhaustive study |

## Breaking Changes

None yet (initial release).

## Migration Guide

N/A (initial release).

## Known Issues

### Python 3.14+ Compatibility
- **Issue:** Argos Translate not compatible with Python 3.14+
- **Cause:** Pydantic v1 limitation in argostranslate dependencies
- **Workaround:** Use Python 3.12 or 3.13, or use CC-CEDICT fallback (automatic)
- **Impact:** Translation quality lower with fallback (acceptable for learning)

### Progress Bar Display on Windows
- **Issue:** Progress bars may not display correctly in some terminals
- **Workaround:** Use Windows Terminal or another modern terminal emulator
- **Impact:** Minor visual glitch, functionality unaffected

## Future Roadmap

### v0.3.0 (Planned)
- [ ] HSK level filtering
- [ ] Translation caching for performance
- [ ] Google Translate API backend
- [ ] Better chapter detection

### v0.4.0 (Planned)
- [ ] TTS audio generation
- [ ] Cloze deletion cards
- [ ] Statistics export
- [ ] Local LLM translation backend (ollama)

### v1.0.0 (Planned)
- [ ] Stable API
- [ ] Complete test coverage (80%+)
- [ ] All core features implemented
- [ ] Production-tested with multiple books

## Contributors

- Claude Sonnet 4.5 (AI Assistant)
- Project initiated: 2026-02-09

---

For detailed documentation, see:
- [README.md](README.md) - Installation and quick start
- [CLAUDE.md](CLAUDE.md) - Project reference
- [TESTING.md](TESTING.md) - Testing guide
- [TRANSLATION.md](TRANSLATION.md) - Translation backends
- [QUICKSTART.md](QUICKSTART.md) - Step-by-step usage
