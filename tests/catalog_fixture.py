"""Build a minimal catalog so tests can run without third-party source files."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pypdf import PdfWriter


def use_catalog_fixture(test_case):
    temporary = TemporaryDirectory()
    test_case.addCleanup(temporary.cleanup)
    root = Path(temporary.name).resolve()
    croptech = root / "croptech_leaflets"
    reference = root / "reference_pdfs"
    croptech.mkdir()
    reference.mkdir()
    references = ("PPQS_biofungicides_2026-09.pdf", "PPQS_fungicides_2026-09.pdf")
    for path in [croptech / "zeus.pdf", croptech / "zeus-70.pdf", *(reference / name for name in references)]:
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        with path.open("wb") as output:
            writer.write(output)
    (reference / "README.md").write_text(
        "".join(f"| `{name}` | 1 | https://ppqs.gov.in/ |\n" for name in references),
        encoding="utf-8",
    )
    test_case.enterContext(patch("agroarth_agent.sources.SOURCE_ROOT", root))
