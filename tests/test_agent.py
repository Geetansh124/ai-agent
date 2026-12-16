import unittest

from google.adk.models import BaseLlm, LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types

from catalog_fixture import use_catalog_fixture

from agroarth_agent.agent import root_agent
from agroarth_agent.sources import select_sources, source_catalog


class DocumentRoundTripModel(BaseLlm):
    requests: list = []
    queries: int = 0

    async def generate_content_async(self, llm_request, stream=False):
        self.requests.append(llm_request)
        parts = llm_request.contents[-1].parts
        if any(part.function_response for part in parts):
            part = types.Part(text="Example response with a citation to the PDF.")
        else:
            self.queries += 1
            part = types.Part.from_function_call(
                name="find_sources",
                args={"product_names": ["Zeus 70"] if self.queries == 1 else [],
                      "topics": [] if self.queries == 1 else ["fungicides"]},
            )
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


def document_parts(contents):
    return [media for content in contents for part in content.parts or []
            if part.function_response for media in part.function_response.parts or []]


class AgentTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        use_catalog_fixture(self)

    def test_catalog_matches_exact_variants_and_reference_topics(self):
        selected, unmatched = select_sources(
            source_catalog(), ["Zeus 70", "ZEUS-70.pdf", "../README.md"], ["biofungicides"]
        )
        self.assertEqual([source.path.name for source in selected], ["zeus-70.pdf", "PPQS_biofungicides_2026-09.pdf"])
        self.assertEqual(unmatched, ["../README.md"])
        self.assertTrue(selected[1].url.startswith("https://ppqs.gov.in/"))

    async def test_adk_attaches_only_current_turn_pdf_without_persisting_media(self):
        model = DocumentRoundTripModel(model="test-model")
        runner = InMemoryRunner(agent=root_agent.model_copy(update={"model": model}))
        async with runner:
            session = await runner.session_service.create_session(app_name=runner.app_name, user_id="test-user")
            for question in ("Find the Zeus 70 leaflet", "Find the PPQS fungicides source"):
                events = [event async for event in runner.run_async(
                    user_id=session.user_id, session_id=session.id,
                    new_message=types.Content(role="user", parts=[types.Part(text=question)]),
                )]
                self.assertTrue(events[-1].is_final_response())
                self.assertFalse(document_parts(event.content for event in events if event.content))

        self.assertEqual(len(model.requests), 4)
        for initial, followup, expected in zip(model.requests[::2], model.requests[1::2],
                                              ("zeus-70.pdf", "PPQS_fungicides_2026-09.pdf")):
            self.assertFalse(document_parts(initial.contents))
            pdf, = document_parts(followup.contents)
            self.assertEqual(pdf.inline_data.display_name, expected)
            self.assertEqual(pdf.inline_data.mime_type, "application/pdf")
            self.assertTrue(pdf.inline_data.data.startswith(b"%PDF-"))
