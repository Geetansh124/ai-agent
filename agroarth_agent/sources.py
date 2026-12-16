import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path


SOURCE_ROOT = Path(__file__).resolve().parents[1] / "RAG docs"
REFERENCE_LINK = re.compile(r"`([^`]+\.pdf)`\s*\|[^|]+\|\s*(https://\S+)")
TOPIC_FILES = {
    "kharif advisory": "ICAR_kharif_agro_advisory_2025.pdf",
    "agricultural technologies": "ICAR_selected_agricultural_technologies.pdf",
    "insecticides": "PPQS_insecticides_2026-09.pdf",
    "bioinsecticides": "PPQS_bioinsecticides_2026-09.pdf",
    "fungicides": "PPQS_fungicides_2026-09.pdf",
    "biofungicides": "PPQS_biofungicides_2026-09.pdf",
    "herbicides": "PPQS_herbicides_2026-09.pdf",
    "plant growth regulators": "PPQS_plant_growth_regulators_2026-09.pdf",
}
FOLDERS = {"croptech_leaflets": "CropTech", "reference_pdfs": "Reference"}
MAX_DOCUMENTS = 4
MAX_PDF_BYTES = 20_000_000


@dataclass(frozen=True)
class Source:
    path: Path
    publisher: str
    url: str | None = None

    @property
    def identifier(self) -> str:
        return f"{self.path.parent.name}/{self.path.name}"


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold().removesuffix(".pdf")
    return re.sub(r"[\W_]+", " ", value).strip()


def source_root() -> Path:
    return Path(os.getenv("AGROARTH_RAG_SOURCE_ROOT") or SOURCE_ROOT).resolve()


def source_catalog() -> dict[str, Source]:
    root = source_root()
    reference_readme = root / "reference_pdfs" / "README.md"
    try:
        links = dict(REFERENCE_LINK.findall(reference_readme.read_text(encoding="utf-8")))
    except (OSError, UnicodeError):
        links = {}

    catalog = {}
    for folder_name, default_publisher in FOLDERS.items():
        folder = root / folder_name
        if folder.resolve() != folder:
            continue
        for path in sorted(folder.glob("*.pdf")):
            if not path.is_file() or path.resolve() != path:
                continue
            publisher = default_publisher
            if folder_name == "reference_pdfs":
                publisher = path.stem.split("_", 1)[0]
            source = Source(path, publisher, links.get(path.name))
            catalog[source.identifier] = source
    return catalog


def select_sources(
    catalog: dict[str, Source], product_names: list[str], topics: list[str]
) -> tuple[list[Source], list[str]]:
    products = {
        normalize(source.path.stem): source
        for source in catalog.values()
        if source.publisher == "CropTech"
    }
    references = {
        normalize(source.path.stem): source
        for source in catalog.values()
        if source.publisher != "CropTech"
    }
    for topic, filename in TOPIC_FILES.items():
        if source := catalog.get(f"reference_pdfs/{filename}"):
            references[topic] = source

    selected = {}
    unmatched = []
    for terms, lookup in ((product_names, products), (topics, references)):
        for term in terms:
            if source := lookup.get(normalize(term)):
                selected[source.identifier] = source
            else:
                unmatched.append(term)
    return list(selected.values()), unmatched
