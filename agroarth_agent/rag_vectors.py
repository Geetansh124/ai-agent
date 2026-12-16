"""Offline domain embeddings with persisted local cosine search."""
import hashlib
import json
import logging
import math
import re
import sqlite3
from array import array
from collections import Counter, defaultdict
from contextlib import closing
from functools import lru_cache
from pathlib import Path

DIMENSIONS = 512
MODEL_VERSION = "agroarth-distributional-v1"
LOG = logging.getLogger(__name__)
STOP = set("a about after all an and are as at be been before by can do does for from had has have how "
           "i if in is it its may more of on or other should some that the their them then there these "
           "they this those to until through use was we were what when where which while who will with "
           "would you your during please tell say apply avoid show recommend recommended to be also".split())
ALIASES = {
    "rice": ("paddy", "धान", "चावल"),
    "weed": ("weeds", "weeding", "unwanted plants", "unwanted vegetation", "खरपतवार", "निराई"),
    "rain": ("rains", "rainfall", "precipitation", "बारिश", "वर्षा"),
    "monsoon": ("kharif", "rainy season", "खरीफ", "मानसून"),
    "irrigation": ("watering", "irrigate", "सिंचाई"),
    "seedling": ("seedlings", "young plants", "पौध"),
    "drainage": ("waterlogging", "standing water", "जलभराव"),
    "insect": ("insects", "bugs", "कीट"),
    "disease": ("diseases", "रोग"),
    "wheat": ("गेहूं", "गेहूँ"),
    "maize": ("corn", "मक्का"),
    "millet": ("millets", "बाजरा"),
    "soybean": ("soybeans", "soyabean", "सोयाबीन"),
}
CANONICAL = {alias: term for term, aliases in ALIASES.items() for alias in aliases}
ALIAS_PATTERN = re.compile(
    r"(?<![\w\u0900-\u097f])(?:" + "|".join(re.escape(alias) for alias in sorted(CANONICAL, key=len, reverse=True))
    + r")(?![\w\u0900-\u097f])"
)
WORDS = re.compile(r"[a-z][a-z0-9-]*|[\u0900-\u0963]+")


def database_path(index: Path) -> Path:
    return index.with_suffix(".vectors.sqlite3")


def advisory_passages(documents: dict) -> dict:
    return {
        passage["id"]: dict(passage, preview=doc["status"] == "preview")
        for doc in documents.values()
        if doc["publisher"] == "ICAR" and doc.get("status") in {"active", "preview"}
        for passage in doc["passages"]
    }


def tokens(text: str) -> list[str]:
    canonical = ALIAS_PATTERN.sub(lambda match: CANONICAL[match[0]], text.casefold())
    return [word for word in WORDS.findall(canonical) if len(word) > 1 and word not in STOP]


@lru_cache(maxsize=12000)
def coordinate(term: str) -> tuple[int, float]:
    digest = hashlib.blake2s(term.encode(), digest_size=4).digest()
    return int.from_bytes(digest[:2], "little") % DIMENSIONS, (-1.0 if digest[2] & 1 else 1.0)


def train(passages: list[list[str]]) -> dict:
    """Learn topical proximity with positive pointwise mutual information."""
    usage = Counter(word for passage in passages for word in passage)
    vocabulary = {word for word, count in usage.items() if count >= 2}
    neighbors = defaultdict(Counter)
    for passage in passages:
        for position, word in enumerate(passage):
            if word not in vocabulary:
                continue
            for neighbor in passage[position + 1:position + 5]:
                if neighbor in vocabulary and word != neighbor:
                    neighbors[word][neighbor] += 1
                    neighbors[neighbor][word] += 1

    totals = {word: sum(neighbors[word].values()) for word in neighbors}
    windows = sum(totals.values())
    token_count = sum(usage.values())
    profile = {}
    for word in sorted(vocabulary):
        scores = [
            (neighbor, math.log(count * windows / (totals[word] * totals[neighbor])))
            for neighbor, count in neighbors[word].items() if count >= 2
        ]
        ranked = sorted((pair for pair in scores if pair[1] > 0), key=lambda pair: (-pair[1], pair[0]))[:8]
        subtotal = sum(score for _, score in ranked)
        profile[word] = [math.log1p(token_count / usage[word]),
                         [(neighbor, score / subtotal) for neighbor, score in ranked]]
    return profile


def encode(words: list[str], profile: dict) -> array:
    counts = Counter(word for word in words if word in profile)
    vector = [0.0] * DIMENSIONS
    for word, count in counts.items():
        importance, neighbors = profile[word]
        weight = math.log1p(count) * importance
        position, sign = coordinate(word)
        vector[position] += sign * weight
        for neighbor, strength in neighbors:
            position, sign = coordinate(neighbor)
            vector[position] += sign * weight * strength * 0.75
    norm = math.sqrt(math.fsum(value * value for value in vector))
    return array("f", (value / norm for value in vector)) if norm else array("f")


def build_vectors(path: Path, passages: dict) -> tuple[int, int]:
    """Train once per corpus generation and replace its SQLite vectors atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fingerprint = hashlib.sha256("\n".join(sorted(passages)).encode()).hexdigest()
    version = f"{MODEL_VERSION}:{fingerprint}"
    with closing(sqlite3.connect(path, timeout=20)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS vector_profile (
            version TEXT PRIMARY KEY, vocabulary TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS embedding (
            passage_id TEXT NOT NULL, model TEXT NOT NULL, vector BLOB NOT NULL,
            PRIMARY KEY (passage_id, model))""")
        count, = db.execute("SELECT count(*) FROM embedding WHERE model = ?", (version,)).fetchone()
        if count == len(passages) and db.execute(
            "SELECT 1 FROM vector_profile WHERE version = ?", (version,)
        ).fetchone():
            return 0, count

        parsed = {key: tokens(passage["text"]) for key, passage in passages.items()}
        profile = train(list(parsed.values()))
        db.execute("DELETE FROM vector_profile")
        db.execute("DELETE FROM embedding")
        db.execute("INSERT INTO vector_profile VALUES (?, ?)",
                   (version, json.dumps(profile, separators=(",", ":"), ensure_ascii=False)))
        db.executemany("INSERT INTO embedding VALUES (?, ?, ?)",
                       ((key, version, encode(words, profile).tobytes()) for key, words in parsed.items()))
    return len(passages), 0


def nearest(path: Path, query: str, eligible: set[str], limit: int = 18) -> list[str] | None:
    if not eligible or not path.is_file():
        return None
    try:
        fingerprint = hashlib.sha256("\n".join(sorted(eligible)).encode()).hexdigest()
        version = f"{MODEL_VERSION}:{fingerprint}"
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            record = db.execute("SELECT vocabulary FROM vector_profile WHERE version = ?", (version,)).fetchone()
            if not record:
                return None
            query_vector = encode(tokens(query), json.loads(record[0]))
            if not query_vector:
                return []
            ranked = []
            for key, blob in db.execute("SELECT passage_id, vector FROM embedding WHERE model = ?", (version,)):
                if key not in eligible or len(blob) != DIMENSIONS * query_vector.itemsize:
                    continue
                stored = array("f")
                stored.frombytes(blob)
                similarity = sum(left * right for left, right in zip(query_vector, stored))
                if similarity >= 0.22:
                    ranked.append((similarity, key))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        return [key for _, key in ranked[:limit]]
    except (OSError, ValueError, sqlite3.Error):
        LOG.warning("Local vector retrieval unavailable. Using the configured retrieval fallback.")
        return None
