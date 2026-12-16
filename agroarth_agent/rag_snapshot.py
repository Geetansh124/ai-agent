"""Move a reviewed RAG snapshot through private PostgreSQL, outside public Git."""
import argparse
import hashlib
import hmac
import io
import os
import re
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from .rag import index_path, load_index
from .rag_vectors import database_path
from .sources import source_root

MAX_BUNDLE = 48 * 1024 * 1024
MAX_EXTRACTED = 96 * 1024 * 1024
INDEX = "index.json"
VECTORS = "index.vectors.sqlite3"
SOURCE_NAME = re.compile(r"(?:croptech_leaflets|reference_pdfs)/[\w .()-]+\.pdf", re.I)


def _connect(database_url: str):
    import psycopg

    return psycopg.connect(database_url, connect_timeout=12)


def make_snapshot(index: Path, sources_dir: Path) -> bytes:
    manifest = load_index(index)
    if not manifest:
        raise ValueError("Build the reviewed RAG index before importing a snapshot.")
    vectors = database_path(index)
    body = io.BytesIO()
    with ZipFile(body, "w", compression=ZIP_DEFLATED, compresslevel=4) as archive:
        archive.write(index, INDEX)
        if vectors.is_file():
            archive.write(vectors, VECTORS)
        for name, document in sorted(manifest.items()):
            if not SOURCE_NAME.fullmatch(name):
                raise ValueError("Unexpected document path in the index.")
            source = sources_dir / PurePosixPath(name)
            data = source.read_bytes()
            if hashlib.sha256(data).hexdigest() != document["digest"]:
                raise ValueError(f"PDF differs from the indexed version: {name}")
            archive.writestr(name, data)
        reference = sources_dir / "reference_pdfs" / "README.md"
        if reference.is_file():
            archive.write(reference, "reference_pdfs/README.md")
    snapshot = body.getvalue()
    if len(snapshot) > MAX_BUNDLE:
        raise ValueError("The private snapshot exceeds the preview size limit.")
    return snapshot


def extract_snapshot(snapshot: bytes, destination: Path) -> None:
    if len(snapshot) > MAX_BUNDLE:
        raise ValueError("The private snapshot exceeds the preview size limit.")
    with ZipFile(io.BytesIO(snapshot)) as archive:
        entries = {entry.filename: entry for entry in archive.infolist()}
        if len(entries) != len(archive.infolist()) or INDEX not in entries:
            raise ValueError("The private snapshot has an invalid file list.")
        if sum(entry.file_size for entry in entries.values()) > MAX_EXTRACTED:
            raise ValueError("The extracted snapshot exceeds the preview size limit.")
        for name, entry in entries.items():
            if name not in {INDEX, VECTORS, "reference_pdfs/README.md"} and not SOURCE_NAME.fullmatch(name):
                raise ValueError("Unexpected path in the private snapshot.")
            if any(part in {".", ".."} for part in PurePosixPath(name).parts):
                raise ValueError("Unsafe path in the private snapshot.")
            target = destination / PurePosixPath(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open("xb") as output:
                while chunk := source.read(65536):
                    output.write(chunk)


def bootstrap_signature(database_url: str, digest: str) -> str:
    message = f"agroarth-private-corpus-bootstrap-v1:{digest}".encode()
    return hmac.digest(database_url.encode(), message, "sha256").hex()


def validate_snapshot(snapshot: bytes) -> str:
    with TemporaryDirectory(prefix="agroarth-corpus-check-") as directory:
        root = Path(directory)
        try:
            extract_snapshot(snapshot, root)
        except (BadZipFile, OSError, RuntimeError) as error:
            raise ValueError("Invalid private corpus archive.") from error
        documents = load_index(root / INDEX)
        if not documents:
            raise ValueError("The private corpus index is empty or invalid.")
        for name, entry in documents.items():
            if not SOURCE_NAME.fullmatch(name) or not (root / name).is_file():
                raise ValueError("A source PDF is missing from the corpus.")
            if hashlib.sha256((root / name).read_bytes()).hexdigest() != entry.get("digest"):
                raise ValueError("A source PDF differs from the indexed version.")
    return hashlib.sha256(snapshot).hexdigest()


def upload_snapshot(database_url: str, snapshot: bytes, *, replace: bool = True) -> bool:
    with _connect(database_url) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS agroarth_rag_snapshot (
                        slot INTEGER PRIMARY KEY CHECK (slot = 1),
                        payload BYTEA NOT NULL)""")
        if replace:
            statement = """INSERT INTO agroarth_rag_snapshot (slot, payload) VALUES (1, %s)
                           ON CONFLICT (slot) DO UPDATE SET payload = EXCLUDED.payload"""
        else:
            statement = """INSERT INTO agroarth_rag_snapshot (slot, payload) VALUES (1, %s)
                           ON CONFLICT (slot) DO NOTHING"""
        return db.execute(statement, (snapshot,)).rowcount == 1


@contextmanager
def private_catalog(database_url: str | None):
    if not database_url:
        yield
        return
    with _connect(database_url) as db:
        present = db.execute("SELECT to_regclass('agroarth_rag_snapshot')").fetchone()[0]
        result = db.execute("SELECT payload FROM agroarth_rag_snapshot WHERE slot = 1").fetchone() if present else None
    if not result:
        yield
        return

    with TemporaryDirectory(prefix="agroarth-catalog-") as temporary:
        location = Path(temporary).resolve()
        extract_snapshot(bytes(result[0]), location)
        environment = {"AGROARTH_RAG_INDEX": str(location / INDEX), "AGROARTH_RAG_SOURCE_ROOT": str(location)}
        prior = {key: os.environ.get(key) for key in environment}
        os.environ.update(environment)
        try:
            yield
        finally:
            for key, value in prior.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=index_path())
    parser.add_argument("--sources", type=Path, default=source_root())
    args = parser.parse_args()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("Set DATABASE_URL through your secure environment before importing.")
    snapshot = make_snapshot(args.index, args.sources)
    upload_snapshot(database_url, snapshot)
    print("The private RAG snapshot was saved to PostgreSQL. Restart the preview to load it.")


if __name__ == "__main__":
    main()
