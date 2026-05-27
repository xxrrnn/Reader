from __future__ import annotations

import csv
import hashlib
import html as _html
import json
import os
import re
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

# 允许直接执行 `python code/new_economist/main.py`
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.common.paths import BOOK_ROOT, NEW_ECONOMIST_DATA_DIR
from shared.anki import anki
from shared.dictionary import dict as dict_
from movie.import_to_anki import add_or_update_word_to_anki, build_blanked_example, store_media_file
from new_economist.clip_from_mp3 import clip_from_mp3
from new_economist.epub import Article, find_article_by_title, load_articles, normalize_text

try:
    from shared.NLP import NLP as nlp_mod
except Exception:
    nlp_mod = None

DECK = "NEW_ECONOMIST"
SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = NEW_ECONOMIST_DATA_DIR
CSV_DIR = DATA_DIR / "csv"
AUDIO_CACHE_DIR = DATA_DIR / "audio"
STATE_PATH = DATA_DIR / "imported_words.json"
ABBREVIATIONS = {
    "mr.",
    "mrs.",
    "ms.",
    "dr.",
    "prof.",
    "sr.",
    "jr.",
    "st.",
    "vs.",
    "etc.",
    "e.g.",
    "i.e.",
    "u.s.",
    "u.k.",
    "no.",
}
STOPWORDS = {
    "the",
    "and",
    "for",
    "that",
    "with",
    "from",
    "into",
    "this",
    "these",
    "those",
    "have",
    "your",
    "their",
    "there",
    "what",
    "when",
    "where",
    "which",
    "while",
    "why",
    "about",
    "would",
    "could",
    "should",
}
MONTH_MAP = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


@dataclass(frozen=True)
class Highlight:
    csv_file: str
    source_key: str
    fingerprint: str
    text: str
    chapter_title: str
    chapter_index: int
    chapter_href: str
    preview_text: str
    range_start: int
    range_end: int
    book_name: str
    export_date: str


@dataclass(frozen=True)
class SentenceCandidate:
    text: str
    source: str


@dataclass(frozen=True)
class Track:
    path: Path
    number: int | None
    stem: str
    section: str
    label: str


@dataclass
class IssueContext:
    book_name: str
    issue_code: str
    issue_dir: Path
    epub_path: Path
    audio_files: list[Track]
    articles: list[Article]
    article_by_source: dict[str, Article]
    article_by_alias: dict[str, Article]
    preferred_tracks_by_source: dict[str, Track]


@dataclass(frozen=True)
class ResolvedHighlight:
    highlight: Highlight
    article: Article
    sentence: str
    issue: IssueContext


def clean(value) -> str:
    return "" if value is None else str(value).strip()


def load_state() -> dict:
    default_state = {
        "version": 1,
        "records": {},
        "article_track_cache": {},
        "word_info_cache": {},
    }
    if not STATE_PATH.exists():
        return default_state

    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default_state

    for key, value in default_state.items():
        data.setdefault(key, value)
    return data


def save_state(state: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_json_field(raw: str) -> dict:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}


def build_highlight_fingerprint(
    source_key: str,
    book_name: str,
    chapter_title: str,
    chapter_href: str,
    range_start: int,
    range_end: int,
    text: str,
) -> str:
    payload = "|".join(
        [
            clean(source_key),
            normalize_text(book_name),
            normalize_text(chapter_title),
            clean(chapter_href),
            str(range_start),
            str(range_end),
            normalize_text(text),
        ]
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def load_highlights(csv_path: Path) -> list[Highlight]:
    highlights: list[Highlight] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            text = clean(row.get("text"))
            book_name = clean(row.get("bookName"))
            chapter_title = clean(row.get("chapterTitle") or row.get("chapter"))
            if not text or not chapter_title or not book_name:
                continue

            cfi = parse_json_field(row.get("cfi"))
            char_range = parse_json_field(row.get("range")).get("characterRange") or {}
            chapter_href = clean(cfi.get("chapterHref"))
            range_start = int(char_range.get("start") or 0)
            range_end = int(char_range.get("end") or 0)
            source_key = clean(row.get("key"))
            fingerprint = build_highlight_fingerprint(
                source_key,
                book_name,
                chapter_title,
                chapter_href,
                range_start,
                range_end,
                text,
            )
            highlights.append(
                Highlight(
                    csv_file=csv_path.name,
                    source_key=source_key,
                    fingerprint=fingerprint,
                    text=text.strip(),
                    chapter_title=chapter_title,
                    chapter_index=int(clean(row.get("chapterIndex")) or 0),
                    chapter_href=chapter_href,
                    preview_text=clean(cfi.get("text")),
                    range_start=range_start,
                    range_end=range_end,
                    book_name=book_name,
                    export_date=clean(row.get("date")),
                )
            )
    return highlights


def issue_code_from_book_name(book_name: str) -> str | None:
    match = re.search(r"\[([A-Za-z]{3})\s+(\d{1,2})(?:st|nd|rd|th)?\s+(\d{4})\]", book_name)
    if match:
        month = MONTH_MAP.get(match.group(1).lower())
        if month is None:
            return None
        day = int(match.group(2))
        year = int(match.group(3))
        return f"{year:04d}{month:02d}{day:02d}"

    numeric_match = re.search(r"(\d{4})[._-](\d{2})[._-](\d{2})", book_name)
    if numeric_match:
        year = int(numeric_match.group(1))
        month = int(numeric_match.group(2))
        day = int(numeric_match.group(3))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"{year:04d}{month:02d}{day:02d}"
    return None


def issue_code_from_export_date(export_date: str) -> str | None:
    if not export_date:
        return None
    digits = re.sub(r"[^\d]", "", export_date)
    return digits[:8] if len(digits) >= 8 else None


def discover_issue_dir(book_name: str, export_date: str) -> tuple[str, Path]:
    issue_code = issue_code_from_book_name(book_name) or issue_code_from_export_date(export_date)
    if not issue_code:
        raise FileNotFoundError(f"cannot derive issue code from bookName/date: {book_name!r} / {export_date!r}")

    candidates = [
        BOOK_ROOT / f"{issue_code}.epub",
        *sorted(BOOK_ROOT.glob(f"{issue_code}*")),
    ]
    for candidate in candidates:
        if candidate.exists() and candidate.is_dir():
            return issue_code, candidate
    raise FileNotFoundError(f"issue directory not found under {BOOK_ROOT} for {book_name}")


def discover_epub_path(issue_dir: Path, issue_code: str) -> Path:
    preferred = issue_dir / f"{issue_code}.epub.epub"
    if preferred.exists():
        return preferred

    epub_files = sorted(issue_dir.glob("*.epub"))
    if epub_files:
        return epub_files[0]
    raise FileNotFoundError(f"no epub file found in {issue_dir}")


def parse_track(path: Path) -> Track:
    match = re.match(r"^(?P<number>\d+)\s+(?P<rest>.+)$", path.stem)
    number = int(match.group("number")) if match else None
    stem = match.group("rest") if match else path.stem
    section = ""
    label = stem
    stem_parts = stem.split(" - ", 1)
    if len(stem_parts) == 2:
        section, label = stem_parts
    return Track(path=path, number=number, stem=stem, section=section.strip(), label=label.strip())


def discover_audio_files(issue_dir: Path) -> list[Track]:
    files = [parse_track(path) for path in issue_dir.rglob("*.mp3")]
    files.sort(key=lambda item: (item.number is None, item.number or 9999, item.path.name))
    if files:
        return files

    zip_candidates = sorted(issue_dir.parent.glob(f"{issue_dir.stem.replace('.epub', '')}*音频*.zip"))
    if zip_candidates:
        raise FileNotFoundError(f"audio files are not extracted for {issue_dir}; found zip instead: {zip_candidates[0].name}")
    raise FileNotFoundError(f"no mp3 files found under {issue_dir}")


def build_article_lookup(articles: list[Article]) -> tuple[dict[str, Article], dict[str, Article]]:
    by_source: dict[str, Article] = {}
    by_alias: dict[str, Article] = {}
    for article in articles:
        by_source[article.source_file] = article
        for alias in article.aliases:
            by_alias.setdefault(normalize_text(alias), article)
    return by_source, by_alias


def parse_article_source_indices(source_file: str) -> tuple[int, int] | None:
    match = re.match(r"feed_(\d+)/article_(\d+)/", source_file)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def primary_section_name(article: Article) -> str:
    return clean(article.kicker.split("|", 1)[0])


def normalize_section_name(value: str) -> str:
    value = clean(value).replace("&", "and")
    return normalize_text(value)


def build_audio_groups(audio_files: list[Track]) -> list[tuple[str, list[Track]]]:
    groups: list[tuple[str, list[Track]]] = []
    for track in audio_files:
        key = track.section or "__ungrouped__"
        if groups and groups[-1][0] == key:
            groups[-1][1].append(track)
        else:
            groups.append((key, [track]))
    return groups


def load_track_intro_text(track: Track, segment_limit: int = 8) -> str:
    cache_path = track.path.with_suffix(track.path.suffix + ".whisper.json")
    if not cache_path.exists():
        return ""
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""

    segments = payload.get("segments") or []
    early_text = " ".join(clean(segment.get("text")) for segment in segments[:segment_limit])
    return normalize_text(early_text)


def article_phrases(article: Article) -> list[str]:
    raw_values = [
        article.kicker,
        article.title,
        article.subtitle,
        " ".join(part for part in (article.kicker, article.title) if clean(part)),
        " ".join(part for part in (article.title, article.subtitle) if clean(part)),
    ]
    phrases: list[str] = []
    seen: set[str] = set()
    for value in raw_values:
        text = clean(value)
        key = normalize_text(text)
        if text and key and key not in seen:
            seen.add(key)
            phrases.append(text)
    return phrases


def score_track_intro(article: Article, intro_text: str) -> float:
    if not intro_text:
        return 0.0

    intro_tokens = keyword_tokens(intro_text)
    best = 0.0
    for phrase in article_phrases(article):
        phrase_norm = normalize_text(phrase)
        if not phrase_norm:
            continue
        phrase_tokens = keyword_tokens(phrase)
        contains = 1 if phrase_norm in intro_text else 0
        overlap = len(phrase_tokens & intro_tokens)
        similarity = SequenceMatcher(None, phrase_norm, intro_text[: max(len(phrase_norm), 1) * 2]).ratio()
        score = contains * 24 + overlap * 8 + similarity * 4
        if score > best:
            best = score
    return best


def article_track_score(article: Article, track: Track, intro_text: str) -> float:
    contains, overlap, ratio, partial = score_track(track, article_phrases(article))
    base = contains * 20 + overlap * 6 + ratio * 4 + partial * 2
    return base + score_track_intro(article, intro_text)


def align_articles_to_tracks(
    articles: list[Article],
    tracks: list[Track],
    intro_by_track: dict[Path, str],
    skip_penalty: float = 2.5,
) -> tuple[float, dict[str, Track]]:
    @lru_cache(maxsize=None)
    def dp(article_index: int, track_index: int) -> float:
        if article_index >= len(articles):
            return -skip_penalty * (len(tracks) - track_index)
        if track_index >= len(tracks):
            return -skip_penalty * (len(articles) - article_index)

        article = articles[article_index]
        track = tracks[track_index]
        pair = article_track_score(article, track, intro_by_track.get(track.path, ""))
        return max(
            pair + dp(article_index + 1, track_index + 1),
            -skip_penalty + dp(article_index + 1, track_index),
            -skip_penalty + dp(article_index, track_index + 1),
        )

    mapping: dict[str, Track] = {}
    article_index = 0
    track_index = 0
    while article_index < len(articles) and track_index < len(tracks):
        current = dp(article_index, track_index)
        article = articles[article_index]
        track = tracks[track_index]
        pair = article_track_score(article, track, intro_by_track.get(track.path, ""))
        if abs(current - (pair + dp(article_index + 1, track_index + 1))) < 1e-9:
            mapping[article.source_file] = track
            article_index += 1
            track_index += 1
            continue
        if abs(current - (-skip_penalty + dp(article_index + 1, track_index))) < 1e-9:
            article_index += 1
            continue
        track_index += 1

    return dp(0, 0), mapping


def build_feed_article_groups(articles: list[Article]) -> tuple[dict[int, list[Article]], list[Article]]:
    by_feed: dict[int, list[tuple[int, Article]]] = defaultdict(list)
    leftovers: list[Article] = []
    for article in articles:
        indices = parse_article_source_indices(article.source_file)
        if indices is None:
            leftovers.append(article)
            continue
        feed_index, article_index = indices
        by_feed[feed_index].append((article_index, article))

    ordered = {
        feed_index: [article for _, article in sorted(items, key=lambda item: item[0])]
        for feed_index, items in by_feed.items()
    }
    return ordered, leftovers


def build_section_article_groups(articles: list[Article]) -> list[tuple[str, list[Article]]]:
    groups: list[tuple[str, list[Article]]] = []
    for article in articles:
        key = primary_section_name(article) or "__ungrouped__"
        if groups and groups[-1][0] == key:
            groups[-1][1].append(article)
        else:
            groups.append((key, [article]))
    return groups


def choose_feed_group_mappings(
    feed_articles: dict[int, list[Article]],
    groups: list[tuple[str, list[Track]]],
    intro_by_track: dict[Path, str],
) -> tuple[dict[int, int], dict[tuple[int, int], dict[str, Track]]]:
    feed_candidates: list[tuple[float, float, int, int]] = []
    alignments: dict[tuple[int, int], dict[str, Track]] = {}
    scores_by_feed: dict[int, list[tuple[float, int]]] = {}

    for feed_index, articles in feed_articles.items():
        candidates: list[tuple[float, int]] = []
        for group_index, (_, tracks) in enumerate(groups):
            score, mapping = align_articles_to_tracks(articles, tracks, intro_by_track)
            alignments[(feed_index, group_index)] = mapping
            candidates.append((score, group_index))
        candidates.sort(reverse=True)
        scores_by_feed[feed_index] = candidates
        best_score, best_group = candidates[0]
        runner_up = candidates[1][0] if len(candidates) > 1 else float("-inf")
        margin = best_score - runner_up
        if best_score >= 18 and margin >= 8:
            feed_candidates.append((margin, best_score, feed_index, best_group))

    chosen: dict[int, int] = {}
    used_groups: set[int] = set()
    for _, _, feed_index, group_index in sorted(feed_candidates, reverse=True):
        if group_index in used_groups or feed_index in chosen:
            continue
        chosen[feed_index] = group_index
        used_groups.add(group_index)

    for feed_index, candidates in scores_by_feed.items():
        if feed_index in chosen:
            continue
        best_score, best_group = candidates[0]
        if best_group in used_groups or best_score < 26:
            continue
        chosen[feed_index] = best_group
        used_groups.add(best_group)

    return chosen, alignments


def build_preferred_track_lookup(articles: list[Article], audio_files: list[Track]) -> dict[str, Track]:
    intro_by_track = {track.path: load_track_intro_text(track) for track in audio_files}
    preferred_by_source: dict[str, Track] = {}
    groups = build_audio_groups(audio_files)
    feed_articles, leftovers = build_feed_article_groups(articles)
    chosen_groups, alignments = choose_feed_group_mappings(feed_articles, groups, intro_by_track)

    for feed_index, group_index in chosen_groups.items():
        preferred_by_source.update(alignments.get((feed_index, group_index), {}))

    audio_groups_by_section: dict[str, list[Track]] = {}
    for section, tracks in groups:
        audio_groups_by_section.setdefault(normalize_section_name(section), []).extend(tracks)

    section_groups = build_section_article_groups(leftovers)
    for section, section_articles in section_groups:
        normalized_section = normalize_section_name(section)
        matching_tracks = audio_groups_by_section.get(normalized_section)
        if not matching_tracks:
            continue
        _, mapping = align_articles_to_tracks(section_articles, matching_tracks, intro_by_track)
        preferred_by_source.update(mapping)

    assigned_sources = set(preferred_by_source)
    for article in leftovers + [
        article
        for grouped_articles in feed_articles.values()
        for article in grouped_articles
        if article.source_file not in assigned_sources
    ]:
        scored_tracks = [
            (
                article_track_score(article, track, intro_by_track.get(track.path, "")),
                track,
            )
            for track in audio_files
        ]
        scored_tracks.sort(key=lambda item: item[0])
        if not scored_tracks:
            continue
        best_score, best_track = scored_tracks[-1]
        runner_up = scored_tracks[-2][0] if len(scored_tracks) > 1 else float("-inf")
        if best_score >= 8 and best_score - runner_up >= 4:
            preferred_by_source[article.source_file] = best_track

    return preferred_by_source


def build_issue_context(book_name: str, export_date: str, cache: dict[str, IssueContext]) -> IssueContext:
    issue_code = issue_code_from_book_name(book_name) or issue_code_from_export_date(export_date)
    if not issue_code:
        raise FileNotFoundError(f"cannot build issue context for {book_name}")
    if issue_code in cache:
        return cache[issue_code]

    actual_issue_code, issue_dir = discover_issue_dir(book_name, export_date)
    epub_path = discover_epub_path(issue_dir, actual_issue_code)
    audio_files = discover_audio_files(issue_dir)
    articles = load_articles(epub_path)
    article_by_source, article_by_alias = build_article_lookup(articles)
    preferred_tracks_by_source = build_preferred_track_lookup(articles, audio_files)
    context = IssueContext(
        book_name=book_name,
        issue_code=actual_issue_code,
        issue_dir=issue_dir,
        epub_path=epub_path,
        audio_files=audio_files,
        articles=articles,
        article_by_source=article_by_source,
        article_by_alias=article_by_alias,
        preferred_tracks_by_source=preferred_tracks_by_source,
    )
    cache[actual_issue_code] = context
    return context


def find_article_for_highlight(highlight: Highlight, issue: IssueContext) -> Article:
    if highlight.chapter_href and highlight.chapter_href in issue.article_by_source:
        return issue.article_by_source[highlight.chapter_href]

    exact = issue.article_by_alias.get(normalize_text(highlight.chapter_title))
    if exact is not None:
        return exact

    return find_article_by_title(highlight.chapter_title, issue.epub_path)


def split_into_sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", clean(text))
    if not text:
        return []

    sentences: list[str] = []
    start = 0
    idx = 0
    while idx < len(text):
        char = text[idx]
        if char not in ".?!":
            idx += 1
            continue

        end = idx + 1
        while end < len(text) and text[end] in "\"'”’)]}":
            end += 1

        fragment = text[start:end].strip()
        last_token = fragment.split()[-1].lower() if fragment.split() else ""
        next_index = end
        while next_index < len(text) and text[next_index].isspace():
            next_index += 1
        next_char = text[next_index] if next_index < len(text) else ""

        should_break = False
        if char in "?!":
            should_break = True
        elif next_char == "":
            should_break = True
        elif last_token not in ABBREVIATIONS and (
            next_char.isupper() or next_char.isdigit() or next_char in "\"'“‘(["
        ):
            should_break = True

        if should_break:
            sentences.append(fragment)
            start = next_index
            idx = next_index
            continue

        idx = end

    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences or [text]


def build_sentence_candidates(article: Article) -> list[SentenceCandidate]:
    candidates: list[SentenceCandidate] = []
    for label, value in (
        ("kicker", article.kicker),
        ("title", article.title),
        ("subtitle", article.subtitle),
    ):
        value = clean(value)
        if value:
            candidates.append(SentenceCandidate(value, label))

    for paragraph in article.paragraphs:
        for sentence in split_into_sentences(paragraph):
            candidates.append(SentenceCandidate(sentence, "paragraph"))

    seen: set[str] = set()
    unique: list[SentenceCandidate] = []
    for candidate in candidates:
        key = normalize_text(candidate.text)
        if key and key not in seen:
            seen.add(key)
            unique.append(candidate)
    return unique


def score_candidate(candidate: SentenceCandidate, needle: str, preview: str) -> tuple[int, int, int, float, int]:
    candidate_norm = normalize_text(candidate.text)
    contains = int(bool(needle) and needle in candidate_norm)
    preview_contains = int(bool(preview) and candidate_norm in preview)
    overlap = len(set(needle.split()) & set(candidate_norm.split()))
    similarity_base = preview or needle
    similarity = SequenceMatcher(None, similarity_base, candidate_norm).ratio() if similarity_base else 0.0
    return (contains, preview_contains, overlap, similarity, -len(candidate.text))


def find_sentence_for_highlight(highlight: Highlight, candidates: list[SentenceCandidate]) -> str:
    needle = normalize_text(highlight.text)
    preview = normalize_text(highlight.preview_text)
    if not needle:
        raise LookupError(f"empty highlight text for {highlight.chapter_title}")

    direct_matches = [item for item in candidates if needle in normalize_text(item.text)]
    paragraph_matches = [item for item in direct_matches if item.source == "paragraph"]
    pool = paragraph_matches or direct_matches or candidates
    best = max(pool, key=lambda item: score_candidate(item, needle, preview))
    if direct_matches:
        return best.text

    best_score = score_candidate(best, needle, preview)
    if best_score[2] == 0 and best_score[3] < 0.35:
        raise LookupError(f"cannot locate sentence for highlight: {highlight.text}")
    return best.text


def keyword_tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", normalize_text(text))
        if len(token) > 2 and token not in STOPWORDS
    }


def score_track(track: Track, phrases: list[str]) -> tuple[int, int, float, float]:
    best = (0, 0, 0.0, 0.0)
    track_texts = [normalize_text(track.label), normalize_text(track.stem)]
    track_tokens = keyword_tokens(track.label) | keyword_tokens(track.stem)
    for phrase in phrases:
        phrase_norm = normalize_text(phrase)
        if not phrase_norm:
            continue
        phrase_tokens = keyword_tokens(phrase)
        contains = 1 if any(phrase_norm in track_text or track_text in phrase_norm for track_text in track_texts if track_text) else 0
        overlap = len(phrase_tokens & track_tokens)
        ratio = max(SequenceMatcher(None, phrase_norm, track_text).ratio() for track_text in track_texts if track_text)
        partial = max(
            SequenceMatcher(None, phrase_norm[: min(len(phrase_norm), len(track_text))], track_text[: min(len(phrase_norm), len(track_text))]).ratio()
            for track_text in track_texts
            if track_text
        )
        score = (contains, overlap, ratio, partial)
        if score > best:
            best = score
    return best


def select_track_candidate(
    issue: IssueContext,
    article: Article,
    track_cache: dict[str, dict[str, str]],
) -> Track | None:
    cached_path = track_cache.get(issue.issue_code, {}).get(article.source_file)
    if cached_path:
        for track in issue.audio_files:
            if str(track.path) == cached_path and track.path.exists():
                return track

    return issue.preferred_tracks_by_source.get(article.source_file)


def run_clip_lookup(mp3: Path, sentence: str, text: str, out: Path | None) -> dict | None:
    try:
        return clip_from_mp3(
            mp3,
            sentence,
            out=out,
            pad=0.2,
            model="base",
            device="auto",
            must_contain=text,
        )
    except ModuleNotFoundError as exc:
        missing = getattr(exc, "name", None) or "required dependency"
        raise RuntimeError(
            f"clip extraction requires '{missing}'; install it in the current environment first"
        ) from exc


def try_clip_lookup(mp3: Path, sentence: str, text: str, out: Path | None) -> dict | None:
    result = run_clip_lookup(mp3, sentence, text, out=out)
    if result is not None:
        return result

    # Whisper can normalize punctuation or hyphenated tokens differently
    # (for example "love-ins" -> "lovins"), so retry once without must_contain.
    return run_clip_lookup(mp3, sentence, "", out=out)


def ensure_clip(
    resolved: ResolvedHighlight,
    stored_clips: set[str],
    clip_cache: dict[str, str],
    track_cache: dict[str, dict[str, str]],
    state: dict,
) -> tuple[str | None, Track | None]:
    key = f"{resolved.highlight.fingerprint}|{resolved.sentence}"
    if key in clip_cache:
        clip_name = clip_cache[key]
        cached_track_path = track_cache.get(resolved.issue.issue_code, {}).get(resolved.article.source_file)
        cached_track = None
        if cached_track_path:
            for track in resolved.issue.audio_files:
                if str(track.path) == cached_track_path:
                    cached_track = track
                    break
        return clip_name, cached_track

    clip_name = f"econ_{hashlib.md5(key.encode('utf-8')).hexdigest()[:10]}.mp3"
    clip_path = AUDIO_CACHE_DIR / clip_name

    chosen_track: Track | None = None
    if not clip_path.exists():
        chosen_track = select_track_candidate(resolved.issue, resolved.article, track_cache)
        if chosen_track is None:
            print(f"[skip] {resolved.highlight.text} | {resolved.article.title} | no mapped track")
            return None, None

        result = try_clip_lookup(chosen_track.path, resolved.sentence, resolved.highlight.text, out=None)
        if not result:
            print(f"[skip] {resolved.highlight.text} | {resolved.article.title} | no match in {chosen_track.path.name}")
            return None, chosen_track

        track_cache.setdefault(resolved.issue.issue_code, {})[resolved.article.source_file] = str(chosen_track.path)
        state["article_track_cache"] = track_cache
        result = try_clip_lookup(chosen_track.path, resolved.sentence, resolved.highlight.text, out=clip_path)
        if not result or not clip_path.exists():
            print(f"[skip] {resolved.highlight.text} | {resolved.article.title} | export failed from {chosen_track.path.name}")
            return None, None
    else:
        cached_track_path = track_cache.get(resolved.issue.issue_code, {}).get(resolved.article.source_file)
        if cached_track_path:
            for track in resolved.issue.audio_files:
                if str(track.path) == cached_track_path:
                    chosen_track = track
                    break

    if clip_name not in stored_clips:
        if not store_media_file(str(clip_path), clip_name):
            return None, chosen_track
        stored_clips.add(clip_name)

    clip_cache[key] = clip_name
    return clip_name, chosen_track


def build_word_info(term: str, sentence: str, word_cache: dict[str, dict]) -> dict:
    cache_key = normalize_text(term)
    if cache_key in word_cache:
        return word_cache[cache_key]

    if " " in term.strip():
        prototype = term.strip()
    else:
        if nlp_mod is not None:
            prototype = nlp_mod.analyze_word(sentence, term) or term.strip()
        else:
            prototype = term.strip()

    try:
        word_info = dict_.get_word_info(prototype, sleep=0)
    except Exception:
        word_info = {}

    if not word_info or not word_info.get("partOfSpeech"):
        word_info = {
            "word": prototype,
            "wordUrl": "",
            "partOfSpeech": [
                {
                    "type": "",
                    "wordPrototype": prototype,
                    "pronunciationUK": {"phonetic": "", "pronUrl": ""},
                    "pronunciationUS": {"phonetic": "", "pronUrl": ""},
                    "definitions": [],
                    "phrases": [],
                    "phraseDefinitions": [],
                }
            ],
        }
    else:
        word_info["word"] = prototype

    word_cache[cache_key] = word_info
    return word_info


def highlight_example_text(sentence: str, target_text: str) -> str:
    sentence = clean(sentence)
    target_text = clean(target_text)
    if not sentence or not target_text:
        return _html.escape(sentence)

    if " " in target_text:
        pattern = re.compile(re.escape(target_text), re.IGNORECASE)
    else:
        pattern = re.compile(r"\b" + re.escape(target_text) + r"\b", re.IGNORECASE)

    parts: list[str] = []
    last_end = 0
    for match in pattern.finditer(sentence):
        start, end = match.span()
        parts.append(_html.escape(sentence[last_end:start]))
        parts.append(f"<strong>{_html.escape(sentence[start:end])}</strong>")
        last_end = end

    if not parts:
        return _html.escape(sentence)

    parts.append(_html.escape(sentence[last_end:]))
    return "".join(parts)


def build_record_entry(
    resolved: ResolvedHighlight,
    clip_name: str,
    prototype: str,
    track: Track | None,
) -> dict:
    return {
        "csv_file": resolved.highlight.csv_file,
        "source_key": resolved.highlight.source_key,
        "book_name": resolved.highlight.book_name,
        "chapter_title": resolved.highlight.chapter_title,
        "chapter_href": resolved.highlight.chapter_href,
        "text": resolved.highlight.text,
        "sentence": resolved.sentence,
        "prototype": prototype,
        "issue_code": resolved.issue.issue_code,
        "article_source": resolved.article.source_file,
        "article_title": resolved.article.title,
        "clip_name": clip_name,
        "track_path": str(track.path) if track else "",
        "imported_at": datetime.now().isoformat(timespec="seconds"),
    }


def seed_track_cache_for_issue(issue: IssueContext, track_cache: dict[str, dict[str, str]]) -> int:
    issue_cache = track_cache.setdefault(issue.issue_code, {})
    added = 0
    for source_file, track in issue.preferred_tracks_by_source.items():
        path = str(track.path)
        if issue_cache.get(source_file) == path:
            continue
        issue_cache[source_file] = path
        added += 1
    return added


def main() -> None:
    if not CSV_DIR.exists():
        raise SystemExit(f"missing csv dir: {CSV_DIR}")
    if not BOOK_ROOT.exists():
        raise SystemExit(f"missing book root: {BOOK_ROOT}")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_CACHE_DIR.mkdir(parents=True, exist_ok=True)

    try:
        anki.ensure_model_and_deck(DECK, model_name="WordType")
    except Exception as exc:
        raise SystemExit(
            "AnkiConnect is not reachable at http://localhost:8765; start Anki with AnkiConnect enabled, then rerun main.py"
        ) from exc

    state = load_state()
    imported_records: dict[str, dict] = state.setdefault("records", {})
    track_cache: dict[str, dict[str, str]] = state.setdefault("article_track_cache", {})
    word_cache: dict[str, dict] = state.setdefault("word_info_cache", {})

    issue_cache: dict[str, IssueContext] = {}
    pending: dict[tuple[str, str], dict[str, ResolvedHighlight]] = defaultdict(dict)
    track_cache_changed = False

    csv_files = sorted(CSV_DIR.glob("*.csv"))
    if not csv_files:
        raise SystemExit(f"no csv files found under {CSV_DIR}")

    total_rows = 0
    new_rows = 0
    for csv_file in csv_files:
        highlights = load_highlights(csv_file)
        total_rows += len(highlights)
        print(f"[csv] {csv_file.name}: {len(highlights)} rows")
        for highlight in highlights:
            if highlight.fingerprint in imported_records:
                continue

            new_rows += 1
            try:
                issue = build_issue_context(highlight.book_name, highlight.export_date, issue_cache)
                if seed_track_cache_for_issue(issue, track_cache):
                    track_cache_changed = True
                article = find_article_for_highlight(highlight, issue)
                sentence = find_sentence_for_highlight(highlight, build_sentence_candidates(article))
            except Exception as exc:
                print(f"[skip] {highlight.csv_file} / {highlight.chapter_title}: {exc}")
                continue

            resolved = ResolvedHighlight(highlight=highlight, article=article, sentence=sentence, issue=issue)
            pending[(highlight.text, highlight.book_name)][highlight.fingerprint] = resolved

    if track_cache_changed:
        state["article_track_cache"] = track_cache
        save_state(state)

    if not pending:
        print(f"no new highlights to import; csv_rows={total_rows}, imported={len(imported_records)}")
        save_state(state)
        return

    print(f"queued: {sum(len(items) for items in pending.values())}")

    stored_clips: set[str] = set()
    clip_cache: dict[str, str] = {}

    total_groups = len(pending)
    for group_index, ((text, book_name), resolved_map) in enumerate(pending.items(), 1):
        resolved_items = list(resolved_map.values())
        sample = resolved_items[0]
        print(f"[word {group_index}/{total_groups}] {text}")
        word_info = build_word_info(text, sample.sentence, word_cache)
        prototype = (
            (word_info.get("partOfSpeech") or [{}])[0].get("wordPrototype")
            or word_info.get("word")
            or text
        )

        examples_html_parts: list[str] = []
        blanked_html_parts: list[str] = []
        successful: list[tuple[ResolvedHighlight, str, Track | None]] = []

        for resolved in resolved_items:
            clip_name, track = ensure_clip(resolved, stored_clips, clip_cache, track_cache, state)

            meta_name = f"{resolved.highlight.book_name} - {resolved.highlight.chapter_title}"
            audio_html = (
                f"<div style='margin-top: 10px; text-align: left;'><audio controls src='{clip_name}'></audio></div>"
                if clip_name
                else ""
            )
            examples_html_parts.append(
                "<div class='example'>"
                f"<div class='example-text' style='text-align: left; margin-top: 10px;'>{highlight_example_text(resolved.sentence, text)}</div>"
                f"<div class='example-meta' style='text-align: right; margin-top: 5px;'>- {_html.escape(meta_name)}</div>"
                f"{audio_html}"
                "</div>"
            )
            blanked_html_parts.append(
                build_blanked_example(resolved.sentence, text, book_name=meta_name, timestamp="")
            )
            successful.append((resolved, clip_name or "", track))

        if not successful:
            continue

        ok = add_or_update_word_to_anki(
            DECK,
            word_info,
            "".join(examples_html_parts),
            "".join(blanked_html_parts),
            audio_filename="",
            sentence=sample.sentence,
            book_name=book_name,
        )
        if not ok:
            print(f"[skip] anki update failed for {text}")
            continue

        for resolved, clip_name, track in successful:
            imported_records[resolved.highlight.fingerprint] = build_record_entry(
                resolved,
                clip_name,
                prototype,
                track,
            )
        save_state(state)

    save_state(state)
    print(f"done: imported_records={len(imported_records)}")


if __name__ == "__main__":
    main()
