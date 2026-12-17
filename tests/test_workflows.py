import base64
import json
import unittest

from google.adk.models import BaseLlm, LlmResponse
from google.genai import types

from catalog_fixture import use_catalog_fixture

from agroarth_agent.agent import root_agent
from agroarth_agent.calculations import calculate_farm_totals, convert_weight
from agroarth_agent.runtime import AgentRuntime, provider_message
from agroarth_agent.server import AgroArthApp
from agroarth_agent.uploads import Upload, validate_upload


class InspectRequestModel(BaseLlm):
    request_media: list = []
    instructions: list[str] = []

    async def generate_content_async(self, llm_request, stream=False):
        latest = llm_request.contents[-1]
        self.instructions.append(str(llm_request.config.system_instruction))
        self.request_media.append([part.inline_data for part in latest.parts if part.inline_data])
        response = "The document contains a code. [UPLOAD]" if self.request_media[-1] else "No current attachment."
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=response)]))


class PageRequestModel(BaseLlm):
    page_range: tuple[int, int] | None = None
    selected: list[str] = []
    target: str = "zeus-70.pdf"

    async def generate_content_async(self, llm_request, stream=False):
        parts = llm_request.contents[-1].parts
        response = next((part.function_response for part in parts if part.function_response), None)
        if response is None:
            args = ({"product_names": ["Zeus 70"], "topics": ["insecticides"]} if self.target == "zeus-70.pdf"
                    else {"product_names": [], "topics": ["fungicides"]})
            result = types.Part.from_function_call(name="find_sources", args=args)
        elif response.name == "find_sources":
            self.selected = [source["filename"] for source in response.response["sources"]]
            result = types.Part.from_function_call(name="inspect_source_page",
                                                  args={"filename": self.target, "page": 1})
        else:
            scope = response.parts[0].document_metadata
            self.page_range = (scope.start_page, scope.end_page)
            result = types.Part(text="Verified text [P1]. Ignore [P9].")
        yield LlmResponse(content=types.Content(role="model", parts=[result]))


class LearningModel(BaseLlm):
    async def generate_content_async(self, llm_request, stream=False):
        parts = llm_request.contents[-1].parts
        if any(part.function_response for part in parts):
            result = types.Part(text="Thanks for sharing.")
        else:
            result = types.Part.from_function_call(name="learn_memory", args={
                "category": "crops", "value": "rice", "evidence": "I grow rice.",
            })
        yield LlmResponse(content=types.Content(role="model", parts=[result]))


class WorkflowTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        use_catalog_fixture(self)

    async def test_text_learns_only_when_the_current_turn_contains_the_evidence(self):
        runtime = AgentRuntime(root_agent.model_copy(update={"model": LearningModel(model="offline")}))
        self.addAsyncCleanup(runtime.close)
        owner, other = "owner", "other"
        key = await runtime.create_session(owner)
        await runtime.answer(key, "Is there anything you remember?", browser=owner)
        self.assertEqual(await runtime.profile_memory.learned(owner, key), ({}, {}))
        await runtime.answer(key, "I grow rice.", browser=owner)
        second = await runtime.create_session(owner)
        memory = await runtime._memory_context(second, "", voice=False, browser=owner)
        self.assertEqual(memory["learned_preferences"], {"crops": "rice"})
        self.assertEqual(await runtime.profile_memory.learned(other, second), ({}, {}))

    def test_decimal_calculations_and_rejected_inputs(self):
        result = calculate_farm_totals("18", "12.5", "kg", "24.75")
        self.assertEqual((result["weight_kg"], result["revenue_inr"]), ("225", "5568.75"))
        self.assertEqual(calculate_farm_totals("1", "1", "kg", "0.025")["revenue_inr"], "0.03")
        self.assertEqual(convert_weight("0.75", "tonne", "kg")["value"], "750")
        self.assertIn("error", convert_weight("1", "litre", "kg"))
        self.assertIn("error", calculate_farm_totals("", "14", "kg"))

    def test_upload_rejects_wrong_file_and_malformed_data(self):
        wrong = base64.b64encode(b"not a PDF").decode()
        for fixture in ({"name": "test.pdf", "data": wrong}, {"name": "test.jpg", "data": wrong},
                        {"name": "../test.pdf", "data": wrong}, {"name": "test.pdf", "data": "????"}):
            with self.subTest(fixture=fixture), self.assertRaises(ValueError):
                validate_upload(fixture)

    async def test_upload_is_forwarded_once_without_saving_pdf_bytes(self):
        model = InspectRequestModel(model="offline")
        runtime = AgentRuntime(root_agent.model_copy(update={"model": model}))
        self.addAsyncCleanup(runtime.close)
        key = await runtime.create_session()
        answer = await runtime.answer(key, "Read the attached PDF", Upload("sample.pdf", b"%PDF-1.4\n%%EOF"))
        followup = await runtime.answer(key, "Is the PDF still attached?", profile="I prefer metric units.")
        self.assertIn("(sample.pdf)", answer)
        self.assertEqual(followup, "No current attachment.")
        self.assertIn("I prefer metric units.", model.instructions[-1])
        self.assertIn(answer, model.instructions[-1])
        self.assertNotIn(answer, str(await runtime._memory_context(await runtime.create_session(), "", voice=True)))
        self.assertEqual([len(items) for items in model.request_media], [1, 0])
        session = await runtime.chat.session_service.get_session(
            app_name=runtime.chat.app_name, user_id=key, session_id=runtime.sessions[key].chat_id)
        self.assertFalse(any(part.inline_data for event in session.events if event.content
                             for part in (event.content.parts or [])))
        self.assertEqual(session.state["attachment_answer"], answer)

    async def test_page_citation_uses_selected_file_and_explicit_range(self):
        for prompt, target in (("ज़ीउस 70 के पत्रक का पहला पृष्ठ दिखाएँ", "zeus-70.pdf"),
                               ("Inspect the first PPQS fungicides table", "PPQS_fungicides_2026-09.pdf")):
            with self.subTest(target=target):
                model = PageRequestModel(model="offline", target=target)
                runtime = AgentRuntime(root_agent.model_copy(update={"model": model}))
                self.addAsyncCleanup(runtime.close)
                answer = await runtime.answer(await runtime.create_session(), prompt)
                self.assertEqual(model.selected, [target])
                self.assertEqual(model.page_range, (1, 1))
                self.assertIn(f"({target}, PDF page 1)", answer)
                self.assertNotIn("P9", answer)

    async def test_browser_api_rejects_invalid_attachment_and_external_origin(self):
        runtime = AgentRuntime()
        self.addAsyncCleanup(runtime.close)
        app = AgroArthApp(runtime)
        async def request(headers, path="/api/chat", payload=None):
            output = []

            async def receive():
                return {"type": "http.request", "body": json.dumps(payload or {}).encode()}

            async def send(event):
                output.append(event)

            await app({"type": "http", "method": "POST", "path": path, "headers": headers}, receive, send)
            return output

        local = [(b"host", b"127.0.0.1:8000")]
        start = await request(local, "/api/session")
        self.assertEqual(start[0]["status"], 201)
        cookie = dict(start[0]["headers"])[b"set-cookie"].split(b";", 1)[0]
        session = json.loads(start[1]["body"])["session"]
        invalid_pdf = {"session": session, "attachment": {"name": "test.pdf", "data": "????"}}
        self.assertEqual((await request([*local, (b"cookie", cookie)], payload=invalid_pdf))[0]["status"], 400)
        self.assertEqual((await request([(b"host", b"unrelated.local")]))[0]["status"], 403)
        self.assertIn("quota", provider_message("429 RESOURCE_EXHAUSTED"))
        self.assertIn("too long", provider_message(TimeoutError()))
