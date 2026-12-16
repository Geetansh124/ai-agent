'''Build the local AgroArth page index and export reviewed passages.'''
import argparse
import hashlib
import io
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from .rag import INDEX_VERSION, index_path, load_index
from .rag_vectors import advisory_passages, build_vectors, database_path
from .sources import source_catalog

def page_chunks(text: str):
    pending = ""
    for line in text.splitlines():
        line = line.strip()
        for offset in range(0, len(line), 1100):
            piece = line[offset:offset + 1100]
            if pending and len(pending) + len(piece) + 1 > 1400:
                yield pending
                pending = ""
            pending = f"{pending}\n{piece}" if pending else piece
    if pending:
        yield pending


def extract(source, data: bytes, digest: str, status: str) -> dict:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    passages, needs_ocr = [], []
    for number, page in enumerate(reader.pages, 1):
        text = page.extract_text(extraction_mode="layout") or ""
        if len(re.sub(r"\W", "", text)) < 24:
            needs_ocr.append(number)
            continue
        for ordinal, snippet in enumerate(page_chunks(text), 1):
            identity = hashlib.sha256(f"{source.identifier}/{digest}/{number}/{ordinal}".encode()).hexdigest()
            passages.append({"id": identity, "filename": source.path.name, "page": number, "text": snippet})
    return {"digest": digest, "status": status, "publisher": source.publisher,
            "url": source.url, "pages": len(reader.pages), "needs_ocr": needs_ocr, "passages": passages}


def build(selections: dict[str, str], path: Path) -> dict:
    catalog = source_catalog()
    previous = load_index(path) or {}
    documents = {}
    for source_id, status in selections.items():
        source = catalog[source_id]
        data = source.path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        prior = previous.get(source_id, {})
        documents[source_id] = ({**prior, "status": status, "url": source.url}
                                if digest == prior.get("digest") else extract(source, data, digest, status))
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        json.dump({"version": INDEX_VERSION, "documents": documents}, handle, ensure_ascii=False)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return documents


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", action="append", default=[], help="Catalog ID for source lookup")
    parser.add_argument("--preview", action="append", default=[], help="ICAR local test only, pending provenance verification")
    parser.add_argument("--active", action="append", default=[], help="Independently verified ICAR catalog ID")
    parser.add_argument("--output", type=Path, default=index_path())
    parser.add_argument("--vectors", action="store_true", help="Build local semantic vectors")
    parser.add_argument("--export", type=Path, help="Write active ICAR passages for manual staging upload")
    args = parser.parse_args()
    selections = {name: "reference" for name in args.reference}
    selections.update({name: "preview" for name in args.preview})
    selections.update({name: "active" for name in args.active})
    if not selections:
        parser.error("Select at least one catalog ID")
    unknown = selections.keys() - source_catalog().keys()
    if unknown:
        parser.error("Unknown catalog IDs: " + ", ".join(sorted(unknown)))
    if any(not name.startswith("reference_pdfs/ICAR_") for name in (*args.active, *args.preview)):
        parser.error("Advisory retrieval is scoped to ICAR documents")
    if args.export and args.export.exists() and any(args.export.iterdir()):
        parser.error("Choose a new or empty export directory")
    documents = build(selections, args.output)
    if args.vectors:
        created, reused = build_vectors(database_path(args.output), advisory_passages(documents))
        print(f"Local vectors: {created} generated, {reused} reused")
    if args.export:
        args.export.mkdir(parents=True, exist_ok=True)
        for doc in documents.values():
            if doc["status"] == "active":
                for passage in doc["passages"]:
                    (args.export / (passage["id"] + ".md")).write_text(passage["text"], encoding="utf-8")
    for name, doc in documents.items():
        print(f"{name}: {doc['status']}, {doc['pages']} pages, {len(doc['passages'])} passages, "
              f"{len(doc['needs_ocr'])} pages needing OCR or review")


if __name__ == "__main__":
    main()
