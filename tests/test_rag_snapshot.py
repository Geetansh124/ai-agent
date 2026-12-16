import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from agroarth_agent.rag_snapshot import extract_snapshot


class SnapshotTest(unittest.TestCase):
    def test_private_snapshot_writes_only_index_and_known_sources(self):
        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("index.json", "{}")
            archive.writestr("croptech_leaflets/fixture.pdf", "%PDF-fixture")
        with TemporaryDirectory() as temp:
            root = Path(temp)
            extract_snapshot(buffer.getvalue(), root)
            self.assertEqual((root / "index.json").read_text(), "{}")
            self.assertTrue((root / "croptech_leaflets" / "fixture.pdf").is_file())

    def test_snapshot_rejects_paths_outside_the_catalog(self):
        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("index.json", "{}")
            archive.writestr("../unsafe", "no")
        with TemporaryDirectory() as temp, self.assertRaises(ValueError):
            extract_snapshot(buffer.getvalue(), Path(temp))
