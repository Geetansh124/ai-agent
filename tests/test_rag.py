import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from google.genai import types

from catalog_fixture import use_catalog_fixture

from agroarth_agent import rag, rag_vectors
from agroarth_agent.agent import render_rag_answer, retrieve_document_evidence
from agroarth_agent.sources import source_catalog

PASSAGE = {"id": "official", "text": "Inspect young rice fields for emerging weeds after rainfall.",
           "filename": "advisory.pdf", "page": 14}


class RagTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        use_catalog_fixture(self)

    def test_exact_variant_and_ambiguous_family(self):
        docs = source_catalog()
        self.assertEqual(rag.product_scope("Find Zeus 70 leaflet", "Zeus 70", docs)[0],
                         "croptech_leaflets/zeus-70.pdf")
        self.assertIsNone(rag.product_scope("Find Zeus leaflet", "Zeus 70", docs)[0])
        self.assertEqual(rag.product_scope("Open zeus.pdf", "Zeus", docs)[0],
                         "croptech_leaflets/zeus.pdf")
        self.assertEqual(rag.product_scope("Find an unknown brand", "Zeus 70", docs), (None, []))

    def test_cloud_result_is_filtered_against_manifest(self):
        documents = {
            "active": {"publisher": "ICAR", "status": "active", "passages": [PASSAGE]},
            "preview": {"publisher": "ICAR", "status": "preview",
                        "passages": [{**PASSAGE, "id": "preview"}]},
        }
        with patch.object(rag, "cloudflare_keys", return_value=["stale.md", "preview.md", "official.md"]):
            results, backend = rag.retrieve(documents, "rice weeds")
        self.assertEqual([item["id"] for item in results], ["official"])
        self.assertEqual(backend, "cloudflare_hybrid")

    def test_local_hybrid_finds_semantic_only_candidate_without_cloud(self):
        documents = {"pilot": {"publisher": "ICAR", "status": "preview", "passages": [PASSAGE]}}
        with patch.object(rag, "nearest", return_value=["stale", "official"]), patch.object(
            rag, "cloudflare_keys"
        ) as cloud:
            results, backend = rag.retrieve(documents, "paddy vegetation control")
        self.assertEqual(backend, "local_hybrid")
        self.assertEqual([item["id"] for item in results], ["official"])
        cloud.assert_not_called()

    def test_persistent_vector_index_supports_synonyms(self):
        passages = {
            "rice": {"text": "Rice weed control. Rice fields benefit from monitoring weed growth."},
            "wheat": {"text": "Monitor wheat fields. Wheat crop scouting improves wheat outcomes."},
        }
        with TemporaryDirectory() as directory:
            db = Path(directory) / "vectors.sqlite3"
            self.assertEqual(rag_vectors.build_vectors(db, passages), (2, 0))
            self.assertEqual(rag_vectors.nearest(db, "paddy unwanted vegetation", set(passages))[0], "rice")
            self.assertEqual(rag_vectors.nearest(db, "धान खरपतवार", set(passages))[0], "rice")
            self.assertIsNone(rag_vectors.nearest(db, "paddy", {"retired"}))
            self.assertEqual(rag_vectors.build_vectors(db, passages), (0, 2))

    def test_page_claim_requires_an_exact_current_passage(self):
        state = {"passages": {"R1": PASSAGE}}
        self.assertIn("advisory.pdf, PDF page 14", render_rag_answer(PASSAGE["text"] + " [R1]", state))
        for answer in ("Rice grows best on Mars [R1]", PASSAGE["text"] + " [R2]",
                       PASSAGE["text"] + " [R1]\nAn unsupported second claim"):
            self.assertIn("couldn’t verify", render_rag_answer(answer, state))

    async def test_tool_allows_only_one_refinement(self):
        context = SimpleNamespace(state={}, user_content=types.Content(parts=[types.Part(text="Rice weeds")]))
        with patch.object(rag, "load_index", return_value={}), patch.object(
            rag, "retrieve", side_effect=[([], "local_keyword"), ([PASSAGE], "local_keyword")]
        ) as retrieve:
            initial = await retrieve_document_evidence("rice weeds", "", context)
            retry = await retrieve_document_evidence("rice weed management", "", context)
            extra = await retrieve_document_evidence("rice field", "", context)
        self.assertTrue(initial["retry_allowed"])
        self.assertFalse(retry["retry_allowed"])
        self.assertEqual(retry["passages"][0]["citation"], "[R1]")
        self.assertEqual(extra["status"], "search_complete")
        self.assertEqual(retrieve.call_count, 2)
