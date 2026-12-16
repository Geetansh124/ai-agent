"""Page-aware AgroArth retrieval, local index builder, and Cloudflare search adapter."""
import json
import logging
import os
import re
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from .rag_vectors import advisory_passages, database_path, nearest
from .sources import normalize

INDEX_VERSION = 1
DEFAULT_INDEX = Path(__file__).with_name(".adk") / "rag" / "index.json"
STOP = set("a about an and are as at be by can does for from how i in is it me of on or "
           "please say show tell that the their this to use was what which with would you".split())
RATE = re.compile(r"\b\d[\d., ]*(?:ml|g|kg|l|litres?|grams?)\s*(?:/|per\b)|"
                  r"\b(?:dosage|dilution|application rates?|mixing instructions)\b", re.I)
PRIVATE = re.compile(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|\b(?:\+?91[ -]?)?[6-9]\d{9}\b", re.I)
DIRECTED_USE = re.compile(
    r"\b(dose|dosage|dilut\w*|spray\w*|tank mix|application rates?|which pesticide|"
    r"how much.{0,35}(apply|use)|can (?:i|we) (?:apply|use))\b|खुराक|छिड़काव|मात्रा", re.I)


def index_path() -> Path:
    return Path(os.getenv("AGROARTH_RAG_INDEX") or DEFAULT_INDEX)


def load_index(path: Path) -> dict | None:
    try:
        with path.open(encoding="utf-8") as stream:
            data = json.load(stream)
        if data["version"] != INDEX_VERSION or not isinstance(data["documents"], dict):
            raise ValueError("Unsupported RAG index")
        return data["documents"]
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        logging.getLogger(__name__).warning("Could not load the AgroArth RAG index")
        return None


def product_scope(question: str, proposed: str, catalog: dict) -> tuple[str | None, list[str]]:
    """Resolve product names against the actual question and exact catalog records."""
    products = {normalize(source.path.name): source for source in catalog.values()
                if source.publisher == "CropTech"}
    for alias in ("\u091c\u093c\u0940\u0909\u0938", "\u095b\u0940\u0909\u0938", "\u091c\u0940\u0909\u0938"):
        question = question.replace(alias, "zeus")
    query = f" {normalize(question)} "
    explicit_files = [
        source for source in products.values()
        if re.search(r"(?<![\w.-])" + re.escape(source.path.name) + r"(?![\w.])", question, re.I)
    ]
    names = [name for name in products if f" {name} " in query]
    names = [name for name in names if not any(name != other and f" {name} " in f" {other} " for other in names)]
    if len(explicit_files) == 1 and len(names) <= 1:
        return explicit_files[0].identifier, []
    if len(names) == 1:
        name = names[0]
        family = sorted(source.path.name for key, source in products.items()
                        if key == name or key.startswith(name + " "))
        return (products[name].identifier, []) if len(family) == 1 else (None, family)
    if names:
        return None, sorted(products[name].path.name for name in names)
    return (None if proposed else ""), []


def cloudflare_keys(query: str) -> list[str] | None:
    """Use provider results for ranking only. The local manifest supplies all text."""
    account = os.getenv("AGROARTH_CF_ACCOUNT_ID")
    instance = os.getenv("AGROARTH_CF_AI_SEARCH_INSTANCE")
    token = os.getenv("AGROARTH_CF_AI_SEARCH_TOKEN")
    if not (account and instance and token):
        return None
    account, namespace, instance = (
        quote(value, safe="") for value in
        (account, os.getenv("AGROARTH_CF_AI_SEARCH_NAMESPACE", "default"), instance)
    )
    endpoint = (f"https://api.cloudflare.com/client/v4/accounts/{account}"
                f"/ai-search/namespaces/{namespace}/instances/{instance}/search")
    data = {"messages": [{"role": "user", "content": query}],
            "ai_search_options": {"retrieval": {"retrieval_type": "hybrid"}}}
    request = Request(endpoint, data=json.dumps(data).encode(),
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=7) as response:
            payload = json.load(response)
        result = payload.get("result", payload)
        return [row["item"]["key"] for row in result.get("chunks", [])
                if isinstance(row.get("item", {}).get("key"), str)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logging.getLogger(__name__).warning("Cloudflare AI Search retrieval unavailable")
        return None


def retrieve(documents: dict, query: str) -> tuple[list[dict], str]:
    candidates = advisory_passages(documents)
    semantic = nearest(database_path(index_path()), query, set(candidates))
    if semantic is None and any(not item["preview"] for item in candidates.values()):
        keys = cloudflare_keys(query)
        if keys is not None:
            keys = [key.removesuffix(".md") for key in dict.fromkeys(keys)]
            return [candidates[key] for key in keys if key in candidates and not candidates[key]["preview"]][:5], "cloudflare_hybrid"

    terms = set(normalize(query).split()) - STOP
    scored = []
    for key, passage in candidates.items():
        tokens = set(normalize(passage["text"]).split())
        overlap = len(terms & tokens)
        if overlap and overlap / len(terms) >= 0.25:
            scored.append((overlap, len(tokens), key))
    scored.sort(key=lambda hit: (-hit[0], hit[1], hit[2]))
    keyword = [key for _, _, key in scored[:18]]
    if semantic is None:
        return [candidates[key] for key in keyword[:5]], "local_keyword"

    # Reciprocal rank fusion combines the independent rankings.
    fused = {}
    for ranking in (keyword, [key for key in semantic if key in candidates]):
        for position, key in enumerate(ranking, 1):
            fused[key] = fused.get(key, 0) + 1 / (60 + position)
    keys = sorted(fused, key=lambda key: (-fused[key], key))
    return [candidates[key] for key in keys[:5]], "local_hybrid"


def clean_quote(text: str) -> str:
    return " ".join(text.split()).strip('“”"')


def verify_excerpt(text: str, passage: str) -> bool:
    excerpt = clean_quote(text)
    return (len(excerpt) >= 24 and excerpt in clean_quote(passage)
            and not RATE.search(excerpt) and not DIRECTED_USE.search(excerpt))
