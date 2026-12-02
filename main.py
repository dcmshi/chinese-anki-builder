#!/usr/bin/env python3
"""
Anki Chinese Deck Builder

Generate Anki flashcards for learning Chinese from EPUB and PDF books.
"""

import argparse
import sys
from pathlib import Path
from typing import List, Optional
import yaml
from tqdm import tqdm

# Fix Windows console encoding for Chinese characters. reconfigure() adjusts
# the stream in place -- rewrapping sys.stdout in a new TextIOWrapper broke
# pytest's capture (the wrapper closed pytest's temp stream when GC'd).
if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        # Fetched via getattr: TextIO doesn't declare reconfigure (only
        # TextIOWrapper does), and a replaced stream may lack it.
        _reconfigure = getattr(_stream, "reconfigure", None)
        if _reconfigure is not None:
            _reconfigure(encoding="utf-8", errors="replace")

# Import modules
from extract.epub_extractor import extract_text_from_epub
from extract.pdf_extractor import extract_text_from_pdf
from process.text_cleaner import clean_text, split_sentences
from process.tokenizer import tokenize_text, compute_word_frequency, filter_multi_char_words
from process.cedict_loader import load_cedict
from process.word_selector import select_top_words, create_word_cards, create_wordlist_cards
from process.hsk_filter import filter_by_hsk, parse_hsk_levels, validate_hsk_levels
from process.review import export_cards_to_csv, load_cards_from_csv
from process.known_words import load_known_words
from process.wordlist import load_wordlist
from anki.deck_builder import build_deck
from anki.preview import export_cards_to_html
from anki.review_ui import export_cards_to_review_ui
from translate.manager import TranslationManager
from utils.file_utils import get_cache_dir, sanitize_filename, write_stats_json


def load_config(config_path: Optional[str] = None) -> dict:
    """
    Load configuration from YAML file.

    An explicitly passed path must exist -- silently falling back to
    ./config.yaml would run with settings the user didn't choose.

    Read as utf-8-sig: a config saved by Windows Notepad starts with a BOM,
    which yaml.safe_load rejects with a cryptic scanner error. The rest of the
    project tolerates BOMs (known-words and HSK lists, review CSVs).
    """
    if config_path:
        if not Path(config_path).exists():
            raise FileNotFoundError(f"Config file not found: {config_path}")
        with open(config_path, "r", encoding="utf-8-sig") as f:
            return yaml.safe_load(f) or {}

    if Path("config.yaml").exists():
        with open("config.yaml", "r", encoding="utf-8-sig") as f:
            return yaml.safe_load(f) or {}

    return {}


def normalize_hsk_levels(value) -> List[int]:
    """
    Turn a resolved hsk_levels setting into a validated list of levels.

    Accepts what --hsk accepts plus what YAML can produce: a list ([2, 3]), a
    scalar (hsk_levels: 3, read like --hsk 3 => everything up to 3), or a spec
    string ("2-4"). An unvalidated config value used to reach filter_by_hsk
    and raise a raw TypeError.

    Args:
        value: Raw setting (None, int, str, or list)

    Returns:
        List of HSK levels ([] means no filtering)

    Raises:
        ValueError: the value isn't a usable level spec
    """
    if not value:
        return []
    if isinstance(value, int):
        return parse_hsk_levels(str(value))
    if isinstance(value, str):
        return parse_hsk_levels(value)
    if isinstance(value, (list, tuple)):
        # An explicit list means exactly those levels (unlike a scalar).
        return validate_hsk_levels(value)
    raise ValueError(f"Invalid hsk_levels setting: {value!r} (use e.g. 3, '2-4', or [1, 3])")


def resolve_setting(cli_value, config: dict, config_keys: List[str], default):
    """
    Resolve one setting with precedence: CLI > config.yaml > built-in default.

    Args:
        cli_value: Value from the CLI (None means the flag wasn't passed)
        config: Loaded config dictionary
        config_keys: Config keys to try in order (first present wins)
        default: Built-in default

    Returns:
        The effective setting value
    """
    if cli_value is not None:
        return cli_value
    for key in config_keys:
        if config.get(key) is not None:
            return config[key]
    return default


def extract_book(input_path: str):
    """Extract text from EPUB or PDF."""
    path = Path(input_path)

    if not path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    print(f"Extracting text from {path.name}...")

    if path.suffix.lower() == ".epub":
        chapters = extract_text_from_epub(str(path))
    elif path.suffix.lower() == ".pdf":
        chapters = extract_text_from_pdf(str(path))
    else:
        raise ValueError(f"Unsupported file format: {path.suffix}")

    print(f"Extracted {len(chapters)} chapter(s)")
    return chapters


def generate_audio_files(cards, words: bool = True, sentences: bool = False) -> List[str]:
    """
    Generate gTTS audio for cards (requires internet + the tts extra).

    Sets card.audio_filename / card.sentence_audio_filename on success;
    gives up after repeated failures so a dead network doesn't stall the
    build. Media paths are deduplicated (cards can share a sentence).

    Args:
        cards: WordCard list to generate audio for
        words: Generate word audio (--tts)
        sentences: Generate example-sentence audio (--tts-sentences)

    Returns:
        Paths of generated media files to bundle into the .apkg
    """
    from tts.gtts_generator import get_or_create_audio, is_available as tts_available

    if not tts_available():
        print("Warning: gTTS not installed (uv sync --extra tts); skipping audio")
        return []

    media_files = []
    seen = set()

    def add_media(path):
        if str(path) not in seen:
            seen.add(str(path))
            media_files.append(str(path))

    print("\nGenerating TTS audio (requires internet)...")
    consecutive_failures = 0
    generated_cards = 0
    for card in tqdm(cards, desc="Generating audio", unit="card"):
        card_ok = True
        if words:
            audio_path = get_or_create_audio(card.word)
            if audio_path is not None:
                card.audio_filename = audio_path.name
                add_media(audio_path)
            else:
                card_ok = False
        if sentences:
            sentence_path = get_or_create_audio(card.sentence)
            if sentence_path is not None:
                card.sentence_audio_filename = sentence_path.name
                add_media(sentence_path)
            else:
                card_ok = False

        if card_ok:
            generated_cards += 1
            consecutive_failures = 0
        else:
            consecutive_failures += 1
            if consecutive_failures >= 5:
                print("Warning: repeated TTS failures; continuing without audio")
                break
    print(f"Audio generated for {generated_cards} of {len(cards)} cards")
    return media_files


def read_book(input_path: str):
    """
    Extract a book and split it into sentences.

    Returns:
        (chapters, sentences, sentence_chapters, cleaned_text): the extracted
        chapters, the sentence list, a map of sentence -> chapter title (first
        chapter containing it wins), and the full cleaned text for tokenizing
    """
    chapters = extract_book(input_path)

    # Clean and split each chapter, tracking which chapter each sentence
    # came from so cards can be tagged with their source chapter.
    print("\nCleaning text and splitting into sentences...")
    sentences = []
    sentence_chapters = {}
    cleaned_chapter_texts = []
    for chapter in chapters:
        cleaned = clean_text(chapter.text)
        if not cleaned:
            continue
        cleaned_chapter_texts.append(cleaned)
        for sent in split_sentences(cleaned):
            sentences.append(sent)
            sentence_chapters.setdefault(sent, chapter.title)
    cleaned_text = "\n".join(cleaned_chapter_texts)
    print(f"Found {len(sentences)} sentences across {len(chapters)} chapter(s)")
    return chapters, sentences, sentence_chapters, cleaned_text


def init_translation_manager(translation_config: Optional[dict], cedict) -> TranslationManager:
    """Create and initialize the translation system from the raw config."""
    print("\nInitializing translation system...")
    translation_config = translation_config or {}
    # Persistent cross-run cache (re-running the same book skips
    # re-translation); disable with `translation_cache: false` in config.
    cache_path = None
    if translation_config.get("translation_cache", True):
        cache_path = get_cache_dir() / "translations.json"
    translation_manager = TranslationManager(config=translation_config, cache_path=cache_path)
    translation_manager.set_cedict(cedict)
    prefer_offline = translation_config.get("prefer_offline", True)
    if translation_manager.initialize(prefer_offline=prefer_offline):
        print(f"Active translation backend: {translation_manager.get_active_backend_name()}")
    else:
        print("Warning: No translation backend initialized")
    return translation_manager


def process_pipeline(
    input_path: str,
    deck_name: Optional[str] = None,
    top_words: int = 150,
    min_freq: int = 2,
    output_dir: str = "output",
    min_sentence_length: int = 10,
    max_sentence_length: int = 100,
    stats_file: Optional[str] = None,
    cloze: bool = False,
    enable_tts: bool = False,
    hsk_levels: Optional[List[int]] = None,
    translation_config: Optional[dict] = None,
    review_file: Optional[str] = None,
    preview_file: Optional[str] = None,
    review_ui_file: Optional[str] = None,
    known_words_file: Optional[str] = None,
    enable_sentence_tts: bool = False,
    **kwargs,
):
    """
    Main processing pipeline.

    Args:
        input_path: Path to EPUB or PDF file
        deck_name: Name for the Anki deck
        top_words: Number of top words to select
        min_freq: Minimum word frequency
        output_dir: Output directory
        min_sentence_length: Minimum example-sentence length
        max_sentence_length: Maximum example-sentence length
        stats_file: Optional path to export pipeline stats as JSON
        cloze: Build cloze-deletion cards instead of word-in-sentence cards
        enable_tts: Generate word audio with gTTS (requires internet + tts extra)
        hsk_levels: Only keep words from these HSK levels (empty/None = all words)
        translation_config: Raw config dict passed to the translation system
            (backend overrides, preferred_backend, prefer_offline,
            translation_cache)
        review_file: Write cards to this CSV for pre-import QC and stop
            before TTS/deck build (resume with --from-review)
        preview_file: Write a static HTML preview of the cards to this path
        review_ui_file: Write an editable HTML review page to this path and
            stop before TTS/deck build (edit in a browser, download the CSV,
            then resume with --from-review)
        known_words_file: Text file of already-known words to exclude from
            selection (one per line; comma/space separated also accepted)
        enable_sentence_tts: Also generate example-sentence audio with gTTS
    """
    # Set deck name from filename if not provided
    if deck_name is None:
        deck_name = Path(input_path).stem

    print("=" * 60)
    print(f"Building Anki deck: {deck_name}")
    print("=" * 60)

    # Steps 1-3: Extract text, clean it and split into sentences
    chapters, sentences, sentence_chapters, cleaned_text = read_book(input_path)

    # Step 4: Tokenize
    print("\nTokenizing text...")
    tokens = tokenize_text(cleaned_text)
    stats = compute_word_frequency(tokens)
    print(f"Total tokens: {stats.total_words}")
    print(f"Unique words: {stats.unique_words}")

    # Step 5: Filter to multi-character words
    print("\nFiltering to multi-character words...")
    multi_char_freq = filter_multi_char_words(stats.word_freq)
    # Recorded before any HSK filtering, so the exported stat means what its
    # name says (it used to report the post-filter count).
    multi_char_word_count = len(multi_char_freq)
    print(f"Multi-character words: {multi_char_word_count}")

    # Step 5.5: HSK filtering (optional) -- restrict the candidate pool BEFORE
    # top-N selection so the deck still gets the full requested word count.
    if hsk_levels:
        print(f"\nFiltering to HSK levels {hsk_levels}...")
        candidates = filter_by_hsk(list(multi_char_freq.keys()), hsk_levels)
        multi_char_freq = type(multi_char_freq)(
            {word: multi_char_freq[word] for word in candidates}
        )
        print(f"Words within HSK levels: {len(multi_char_freq)}")

    # Step 5.7: Known-words exclusion (optional) -- like HSK filtering, this
    # restricts the pool BEFORE top-N selection so the deck still gets the
    # full requested count of genuinely new words.
    exclude_words = set()
    known_in_book = 0
    if known_words_file:
        exclude_words = load_known_words(known_words_file)
        known_in_book = sum(1 for word in multi_char_freq if word in exclude_words)
        print(f"\nExcluding {len(exclude_words)} known words ({known_in_book} occur in this book)")

    # Step 6: Select top words
    print(f"\nSelecting top {top_words} words...")
    selected_words = select_top_words(
        multi_char_freq, top_n=top_words, min_freq=min_freq, exclude_words=exclude_words
    )
    print(f"Selected {len(selected_words)} words")

    if not selected_words:
        print("ERROR: No words selected. Try lowering min_freq or increasing top_words.")
        sys.exit(1)

    # Step 7: Load dictionary
    print("\nLoading CC-CEDICT dictionary...")
    cedict = load_cedict()

    # Step 7.5: Initialize translation system
    translation_manager = init_translation_manager(translation_config, cedict)

    # Step 8: Create word cards (filter out words without definitions)
    print("\nCreating word cards...")
    card_stats = {}
    cards = create_word_cards(
        selected_words,
        sentences,
        multi_char_freq,
        cedict=cedict,
        translation_manager=translation_manager,
        sentence_chapters=sentence_chapters,
        min_sentence_length=min_sentence_length,
        max_sentence_length=max_sentence_length,
        stats_out=card_stats,
    )
    print(f"Created {len(cards)} cards with example sentences")

    # Flush the persistent translation cache and release backend models.
    translation_backend_name = translation_manager.get_active_backend_name()
    translation_manager.cleanup()

    if not cards:
        print("ERROR: No cards created. No suitable sentences found.")
        sys.exit(1)

    def export_stats(
        stats_path: str, output: Optional[Path] = None, review_path: Optional[Path] = None
    ):
        """Write the stats JSON for this run (also called in --review mode)."""
        covered_tokens = sum(card.frequency for card in cards)
        export = {
            "input": str(input_path),
            "deck_name": deck_name,
            "output": str(output) if output else None,
            "chapters": len(chapters),
            "sentences": len(sentences),
            "total_tokens": stats.total_words,
            "unique_words": stats.unique_words,
            "multi_char_words": multi_char_word_count,
            "words_within_hsk_levels": len(multi_char_freq) if hsk_levels else None,
            "hsk_levels": list(hsk_levels) if hsk_levels else [],
            "words_selected": len(selected_words),
            "cards_created": len(cards),
            "skipped_no_definition": card_stats.get("skipped_no_definition", 0),
            "skipped_no_sentence": card_stats.get("skipped_no_sentence", 0),
            "known_words_excluded": known_in_book,
            "token_coverage": (
                round(covered_tokens / stats.total_words, 4) if stats.total_words else 0.0
            ),
            "translation_backend": translation_backend_name,
            "cards": [
                {"word": card.word, "frequency": card.frequency, "chapter": card.chapter}
                for card in cards
            ],
        }
        if review_path is not None:
            export["review_file"] = str(review_path)
        write_stats_json(stats_path, export)
        print(f"Stats exported to {stats_path}")

    # Step 8.3: Static HTML preview (optional) — written whether or not the
    # run continues, so it can accompany the CSV review or a normal build.
    if preview_file:
        preview_path = export_cards_to_html(
            cards, preview_file, cedict=cedict, deck_name=deck_name, cloze=cloze
        )
        print(f"\nPreview written to {preview_path}")

    # Step 8.4: Pre-import QC stop — write the review artifacts and end the
    # run before TTS/deck build, so dropped rows never cost audio downloads.
    # --review and --review-ui are the CSV and browser forms of the same
    # stop; either one alone ends the run, and both may be passed together.
    if review_file or review_ui_file:
        review_path = None
        if review_file:
            review_path = export_cards_to_csv(cards, review_file, cedict=cedict)
            print(f"\nReview file written to {review_path}")
        if review_ui_file:
            review_ui_path = export_cards_to_review_ui(
                cards, review_ui_file, cedict=cedict, deck_name=deck_name, cloze=cloze
            )
            print(f"\nReview page written to {review_ui_path}")
        if enable_tts or enable_sentence_tts:
            print(
                "Note: audio is not generated in review mode (dropped rows would "
                "cost downloads); pass --tts to the --from-review build instead."
            )
        # Stats describe selection/translation, all of which has happened by
        # now, so a review run still honours --stats.
        if stats_file:
            export_stats(stats_file, review_path=review_path)
        if review_file:
            print("Edit or delete rows (blank word/sentence = drop), then build with:")
            print(f'  uv run python main.py --from-review "{review_path}" --deck "{deck_name}"')
        else:
            print("Edit and drop cards in the browser, download the CSV, then build with:")
            print(f'  uv run python main.py --from-review "<downloaded>.csv" --deck "{deck_name}"')
        return

    # Step 8.5: Generate TTS audio (optional, requires internet)
    media_files = (
        generate_audio_files(cards, words=enable_tts, sentences=enable_sentence_tts)
        if (enable_tts or enable_sentence_tts)
        else []
    )

    # Step 9: Build Anki deck. The deck keeps its display name; only the
    # filename is sanitized (deck names like "A/B: test" are valid in Anki
    # but illegal or directory-nesting as paths).
    print("\nBuilding Anki deck...")
    output_path = Path(output_dir) / f"{sanitize_filename(deck_name)}.apkg"
    build_deck(deck_name, cards, cedict, str(output_path), cloze=cloze, media_files=media_files)

    # Step 10: Export stats if requested
    if stats_file:
        export_stats(stats_file, output=output_path)

    print("\n" + "=" * 60)
    print("✓ Deck generation complete!")
    print(f"✓ Output: {output_path}")
    print(f"✓ Total cards: {len(cards)}")
    print("=" * 60)


def build_from_review(
    review_file: str,
    deck_name: Optional[str] = None,
    output_dir: str = "output",
    cloze: bool = False,
    enable_tts: bool = False,
    enable_sentence_tts: bool = False,
    preview_file: Optional[str] = None,
):
    """
    Build a deck straight from a reviewed CSV — no extraction, selection,
    or translation. Every field the reviewer edited is authoritative.

    Args:
        review_file: CSV written by --review (and hand-edited)
        deck_name: Name for the Anki deck (default: review filename)
        output_dir: Output directory
        cloze: Build cloze-deletion cards instead of word-in-sentence cards
        enable_tts: Generate word audio with gTTS (requires internet + tts extra)
        enable_sentence_tts: Also generate example-sentence audio with gTTS
        preview_file: Write a static HTML preview of the reviewed cards
    """
    if deck_name is None:
        deck_name = Path(review_file).stem

    print("=" * 60)
    print(f"Building Anki deck from review file: {deck_name}")
    print("=" * 60)

    cards = load_cards_from_csv(review_file)
    print(f"Loaded {len(cards)} reviewed cards from {review_file}")

    # CEDICT still backs any blank pinyin/definition cells (e.g. rows the
    # reviewer added by hand).
    print("\nLoading CC-CEDICT dictionary...")
    cedict = load_cedict()

    if preview_file:
        preview_path = export_cards_to_html(
            cards, preview_file, cedict=cedict, deck_name=deck_name, cloze=cloze
        )
        print(f"Preview written to {preview_path}")

    media_files = (
        generate_audio_files(cards, words=enable_tts, sentences=enable_sentence_tts)
        if (enable_tts or enable_sentence_tts)
        else []
    )

    print("\nBuilding Anki deck...")
    output_path = Path(output_dir) / f"{sanitize_filename(deck_name)}.apkg"
    build_deck(deck_name, cards, cedict, str(output_path), cloze=cloze, media_files=media_files)

    print("\n" + "=" * 60)
    print("✓ Deck generation complete!")
    print(f"✓ Output: {output_path}")
    print(f"✓ Total cards: {len(cards)}")
    print("=" * 60)


def build_from_wordlist(
    wordlist_file: str,
    input_path: Optional[str] = None,
    deck_name: Optional[str] = None,
    output_dir: str = "output",
    min_sentence_length: int = 10,
    max_sentence_length: int = 100,
    cloze: bool = False,
    enable_tts: bool = False,
    enable_sentence_tts: bool = False,
    translation_config: Optional[dict] = None,
    preview_file: Optional[str] = None,
    known_words_file: Optional[str] = None,
):
    """
    Build a deck with one card per word in a word list (e.g. an HSK level),
    in list order, instead of selecting words by frequency.

    Example sentences come from the book when input_path is given, else from
    the list's sentence column, else the card is word-only. Word-only cards
    can't be cloze cards, so build_deck drops them in --cloze mode.

    Args:
        wordlist_file: TXT/CSV/TSV word list (see process.wordlist)
        input_path: Optional EPUB or PDF to take example sentences from
        deck_name: Name for the Anki deck (default: word list filename)
        output_dir: Output directory
        min_sentence_length: Minimum example-sentence length
        max_sentence_length: Maximum example-sentence length
        cloze: Build cloze-deletion cards instead of word-in-sentence cards
        enable_tts: Generate word audio with gTTS (requires internet + tts extra)
        enable_sentence_tts: Also generate example-sentence audio with gTTS
        translation_config: Raw config dict passed to the translation system
        preview_file: Write a static HTML preview of the cards to this path
        known_words_file: Text file of already-known words to leave out
    """
    if deck_name is None:
        deck_name = Path(wordlist_file).stem

    print("=" * 60)
    print(f"Building Anki deck from word list: {deck_name}")
    print("=" * 60)

    entries = load_wordlist(wordlist_file)
    print(f"Loaded {len(entries)} words from {wordlist_file}")

    if known_words_file:
        known = load_known_words(known_words_file)
        before = len(entries)
        entries = [entry for entry in entries if entry.word not in known]
        print(f"Excluding known words: {before - len(entries)} of the listed words are known")

    if not entries:
        print("ERROR: No words to build cards for.")
        sys.exit(1)

    sentences, sentence_chapters, word_freq = None, None, None
    if input_path:
        _, sentences, sentence_chapters, cleaned_text = read_book(input_path)
        word_freq = compute_word_frequency(tokenize_text(cleaned_text)).word_freq

    print("\nLoading CC-CEDICT dictionary...")
    cedict = load_cedict()

    # Only sentences need translating; a list with no sentences and no book
    # skips loading translation models entirely.
    translation_manager = None
    if sentences or any(entry.sentence for entry in entries):
        translation_manager = init_translation_manager(translation_config, cedict)

    print("\nCreating word cards...")
    cards = create_wordlist_cards(
        entries,
        sentences=sentences,
        word_freq=word_freq,
        cedict=cedict,
        translation_manager=translation_manager,
        sentence_chapters=sentence_chapters,
        min_sentence_length=min_sentence_length,
        max_sentence_length=max_sentence_length,
    )
    print(f"Created {len(cards)} cards")

    if translation_manager is not None:
        translation_manager.cleanup()

    if not cards:
        print("ERROR: No cards created. No listed word has a definition.")
        sys.exit(1)

    if preview_file:
        preview_path = export_cards_to_html(
            cards, preview_file, cedict=cedict, deck_name=deck_name, cloze=cloze
        )
        print(f"Preview written to {preview_path}")

    media_files = (
        generate_audio_files(cards, words=enable_tts, sentences=enable_sentence_tts)
        if (enable_tts or enable_sentence_tts)
        else []
    )

    print("\nBuilding Anki deck...")
    output_path = Path(output_dir) / f"{sanitize_filename(deck_name)}.apkg"
    build_deck(deck_name, cards, cedict, str(output_path), cloze=cloze, media_files=media_files)

    print("\n" + "=" * 60)
    print("✓ Deck generation complete!")
    print(f"✓ Output: {output_path}")
    print(f"✓ Total cards: {len(cards)}")
    print("=" * 60)


def main():
    """CLI entry point."""
    parser = argparse.ArgumentParser(
        description="Generate Anki flashcards for learning Chinese from books or word lists",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument(
        "--input",
        "-i",
        help="Input EPUB or PDF file (required unless --from-review or --wordlist; "
        "with --wordlist, the source of example sentences)",
    )

    parser.add_argument(
        "--wordlist",
        "-w",
        default=None,
        metavar="FILE",
        help="Build one card per word in this TXT/CSV/TSV list (e.g. an HSK level) "
        "instead of selecting words by frequency",
    )

    parser.add_argument("--deck", "-d", help="Deck name (default: filename)")

    # Defaults are None so we can tell whether the user actually passed a
    # flag; precedence (CLI > config.yaml > built-in default) is resolved below.
    parser.add_argument(
        "--top-words",
        "-n",
        type=int,
        default=None,
        help="Number of top words to select (default: 150)",
    )

    parser.add_argument(
        "--min-freq",
        "-m",
        type=int,
        default=None,
        help="Minimum word frequency (default: 2)",
    )

    parser.add_argument(
        "--output",
        "-o",
        default=None,
        help="Output directory (default: output)",
    )

    parser.add_argument(
        "--config",
        "-c",
        help="Config file (default: config.yaml)",
    )

    parser.add_argument(
        "--hsk",
        default=None,
        help="Only include HSK words: '3' (up to level 3), '2-4', or '1,3,5'; 7 = 7-9 band",
    )

    parser.add_argument(
        "--stats",
        default=None,
        help="Export pipeline stats to this JSON file (default: config stats_file)",
    )

    # BooleanOptionalAction (not store_true) so each flag has a --no- form:
    # a `cloze: true` / `enable_tts: true` in config.yaml must be switchable
    # off for a single run.
    parser.add_argument(
        "--cloze",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Build cloze-deletion cards (word blanked out of the sentence)",
    )

    parser.add_argument(
        "--tts",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Generate word audio with gTTS (requires internet and the tts extra)",
    )

    parser.add_argument(
        "--tts-sentences",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Also generate example-sentence audio with gTTS",
    )

    parser.add_argument(
        "--known-words",
        default=None,
        metavar="FILE",
        help="Text file of already-known words to exclude (one per line)",
    )

    parser.add_argument(
        "--preview",
        default=None,
        metavar="HTML",
        help="Write a static HTML preview of the cards (works with --review too)",
    )

    parser.add_argument(
        "--review",
        default=None,
        metavar="CSV",
        help="Write cards to this CSV for QC and stop before deck build "
        "(edit/delete rows, then use --from-review)",
    )

    parser.add_argument(
        "--review-ui",
        default=None,
        metavar="HTML",
        help="Write an editable HTML review page and stop before deck build "
        "(edit in a browser, download the CSV, then use --from-review)",
    )

    parser.add_argument(
        "--from-review",
        default=None,
        metavar="CSV",
        help="Build the deck from a reviewed CSV (skips extraction and translation)",
    )

    args = parser.parse_args()

    if args.from_review and args.input:
        parser.error("--from-review builds from the review file; do not also pass --input")
    if args.from_review and args.review:
        parser.error("--review and --from-review cannot be combined")
    if args.from_review and args.review_ui:
        parser.error("--review-ui and --from-review cannot be combined")
    if args.wordlist:
        for flag, value in (
            ("--from-review", args.from_review),
            ("--review", args.review),
            ("--review-ui", args.review_ui),
            ("--stats", args.stats),
            ("--hsk", args.hsk),
            ("--top-words", args.top_words),
            ("--min-freq", args.min_freq),
        ):
            if value is not None:
                parser.error(f"{flag} cannot be combined with --wordlist")
    if not args.from_review and not args.input and not args.wordlist:
        parser.error("--input is required (or use --from-review or --wordlist)")

    # Everything from config loading onward sits inside the error handler so
    # user-input problems (missing --config file, bad --hsk spec) print a
    # friendly ERROR line instead of a traceback.
    try:
        # Resolve settings with precedence: CLI > config.yaml > default
        config = load_config(args.config)

        def resolve(cli_value, config_keys, default):
            return resolve_setting(cli_value, config, config_keys, default)

        if args.from_review:
            build_from_review(
                args.from_review,
                deck_name=resolve(args.deck, ["deck_name"], None),
                output_dir=resolve(args.output, ["output_dir"], "output"),
                cloze=resolve(args.cloze, ["cloze"], False),
                enable_tts=resolve(args.tts, ["enable_tts"], False),
                enable_sentence_tts=resolve(args.tts_sentences, ["enable_sentence_tts"], False),
                preview_file=args.preview,
            )
            return

        if args.wordlist:
            build_from_wordlist(
                args.wordlist,
                input_path=args.input,
                deck_name=resolve(args.deck, ["deck_name"], None),
                output_dir=resolve(args.output, ["output_dir"], "output"),
                min_sentence_length=resolve(None, ["min_sentence_length"], 10),
                max_sentence_length=resolve(None, ["max_sentence_length"], 100),
                cloze=resolve(args.cloze, ["cloze"], False),
                enable_tts=resolve(args.tts, ["enable_tts"], False),
                enable_sentence_tts=resolve(args.tts_sentences, ["enable_sentence_tts"], False),
                translation_config=config,
                preview_file=args.preview,
                known_words_file=resolve(args.known_words, ["known_words_file"], None),
            )
            return

        params = {
            "input_path": args.input,
            "deck_name": resolve(args.deck, ["deck_name"], None),
            "top_words": resolve(args.top_words, ["top_words"], 150),
            "min_freq": resolve(args.min_freq, ["min_freq", "min_frequency"], 2),
            "output_dir": resolve(args.output, ["output_dir"], "output"),
            "enable_tts": resolve(args.tts, ["enable_tts"], False),
            "min_sentence_length": resolve(None, ["min_sentence_length"], 10),
            "max_sentence_length": resolve(None, ["max_sentence_length"], 100),
            "stats_file": resolve(args.stats, ["stats_file"], None),
            "cloze": resolve(args.cloze, ["cloze"], False),
            "hsk_levels": normalize_hsk_levels(
                resolve(parse_hsk_levels(args.hsk) if args.hsk else None, ["hsk_levels"], [])
            ),
            # The translation system reads its own keys (preferred_backend,
            # prefer_offline, translation_cache, model overrides) from the
            # raw config, so documented YAML keys actually reach the backends.
            "translation_config": config,
            "review_file": args.review,
            "review_ui_file": args.review_ui,
            "preview_file": args.preview,
            "known_words_file": resolve(args.known_words, ["known_words_file"], None),
            "enable_sentence_tts": resolve(args.tts_sentences, ["enable_sentence_tts"], False),
        }

        process_pipeline(**params)
    except Exception as e:
        print(f"\nERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
