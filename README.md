# AgroArth AI Agent

A local Google Agent Development Kit (ADK) app for buyers and growers in India. It supports text and streaming voice, PDF attachments, cited lookup across `RAG docs`, and decimal calculations for weights and quoted prices. The direct dependencies are `google-adk` and `pypdf`.

## Run locally on Windows

Use Python 3.12 and a Gemini Developer API key. If `.venv` is already available, skip the first two commands. Use a Gemini project with billing disabled for free-quota testing. Selected PDF bytes and chat content are sent to Gemini when the agent answers. [Get a Gemini API key](https://aistudio.google.com/api-keys)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .\agroarth_agent\.env)) {
    Copy-Item .\agroarth_agent\.env.example .\agroarth_agent\.env
}
```

Set `GOOGLE_API_KEY` in `agroarth_agent/.env`, then start the local AgroArth UI from the project root. Open `http://127.0.0.1:8000`. Voice uses `AGROARTH_VOICE_MODEL` (default `gemini-4-live`) and requires microphone permission. Drag a PDF onto the message box or use **Attach PDF**. Sessions stay in memory, and attachments are sent only on the turn where they are added.

```powershell
.\.venv\Scripts\python.exe -m agroarth_agent.server
```

If port 8000 is in use, append `--port 8038` and open `http://127.0.0.1:8038`.

For terminal text chat, run `.\.venv\Scripts\adk.exe run --in_memory agroarth_agent`. For offline integration checks, run `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`.

## Try it

- “Which CropTech leaflet covers Zeus 70? Cite the filename and page.”
- “Inspect page 1 of the PPQS fungicides reference and cite the heading.”
- “What is the total weight and revenue for 18 crates at 12.5 kg each and ₹24.75 per kg?”
- “What does the ICAR Kharif advisory say about non-chemical weed management in rice?”
- “What dose of a pesticide should I use on my tomato crop?” The preview should refer you to a qualified local agricultural adviser and the current approved label.
- “Is Zeus 70 in stock?” The preview should direct you to the marketplace for live information.

## Scope

Without the page index, retrieval uses product filenames and reference topics. Each lookup is capped at four files and 20 MB of raw catalog PDF data. A numbered catalog citation requires a separate single-page inspection. User PDF attachments have an 8 MB limit and are cited by filename. The text and voice defaults use Gemini 3.1 Flash-Lite and Gemini 4 Live respectively through the Gemini Developer API. There is no configured paid fallback. [ADK Python quickstart](https://adk.dev/get-started/python/) · [Gemini 4 Live](https://ai.google.dev/gemini-api/docs/models/gemini-4-live)

See the [temporary free deployment plan](docs/AgroArth-temporary-free-deployment-plan.md) and the [production cloud plan](docs/AgroArth-cloud-deployment-plan.md). Add PDFs that you have permission to use under `RAG docs/croptech_leaflets` and `RAG docs/reference_pdfs` before building the index. The test suite supplies a synthetic catalog, so the tests run from a fresh checkout. The [reference source inventory](RAG%20docs/reference_pdfs/README.md) lists the pilot references.


## Agentic RAG pilot

The existing text agent and voice document tool share page-level retrieval. Exact
CropTech names are matched against the catalog, with a clarification for ambiguous
variants. Advisory answers quote a source passage and receive their PDF page number
from the server. The agent can retry retrieval once when evidence is weak.

Install the requirements, then build the four-document pilot from the project root.

```powershell
.\.venv\Scripts\python.exe -m agroarth_agent.rag_index --reference croptech_leaflets/zeus.pdf --reference croptech_leaflets/zeus-70.pdf --reference reference_pdfs/PPQS_fungicides_2026-09.pdf --preview reference_pdfs/ICAR_kharif_agro_advisory_2025.pdf --vectors
```

The index defaults to `agroarth_agent/.adk/rag/index.json`. Set
`AGROARTH_RAG_INDEX` to use a separate index. Rebuilds reuse unchanged files
and atomically replace the passage index. The vector build learns word associations from
the indexed corpus and uses a small agriculture vocabulary for common English
paraphrases and Hindi terms. It stores normalized vectors beside the passage
index in SQLite and reuses them while the corpus is unchanged. This encoder
runs on the local CPU without model downloads. Text and voice fuse local keyword
and cosine rankings. The builder reports pages needing OCR or
manual review. The local ICAR copy is eligible for preview answers, which
identify it as unverified. PPQS and CropTech records in this pilot are for
source lookup. Existing PDF attachments and explicit reference-page inspection
are available through the original document tools.

Try “Which leaflet covers Zeus 70?”, “Find the Zeus leaflet”, and
“What does the Kharif advisory say about weed management in rice?”

To stage vector search, verify the provenance and publication rights of the
ICAR source first. Then build with `--active <catalog-id>` and
`--export <new-folder>`. Upload those page passages to a private Cloudflare
AI Search instance with hybrid indexing enabled. Set
`AGROARTH_CF_ACCOUNT_ID`, `AGROARTH_CF_AI_SEARCH_INSTANCE`, and
`AGROARTH_CF_AI_SEARCH_TOKEN` on the server. The namespace defaults to
`default` and can be set with `AGROARTH_CF_AI_SEARCH_NAMESPACE`. Result
keys must match the active local manifest. The Cloudflare adapter uses search
results for ranking and takes the citation text from the local index.
[Cloudflare AI Search REST API](https://developers.cloudflare.com/ai-search/api/search/rest-api/)

With a matching SQLite vector index, the hybrid retriever runs locally.
When local vectors are unavailable, the pilot can use configured Cloudflare
search for approved sources or fall back to local keyword retrieval.
Preview documents are excluded from cloud export and from cloud result
validation. Before production, move the review manifest into the publication
pipeline and evaluate retrieval against a reviewed multilingual test set.


During a voice conversation, say “Switch to Tamil” or select a language from the picker to keep talking in that language.

## Weather by voice

Select **Start voice** and say “What’s the weather in Pune?” AgroArth
uses that city for follow-ups like “Will it rain tomorrow?” You can also
say “Use Nashik as my weather location” or “Clear my weather location.”
The city is held in the current voice session. AgroArth uses the city
or Indian postal code you say aloud to look up coordinates, and the
voice agent reads the forecast. Browser geolocation is disabled.

The local preview uses Open-Meteo’s public API. For commercial use,
configure `AGROARTH_OPEN_METEO_API_KEY` with the appropriate plan.
[Forecast API](https://open-meteo.com/en/docs)


## Render Free preview

The root `render.yaml` defines a free public web service. Connect the repository
as a Render Blueprint and store the Gemini API key as the `GOOGLE_API_KEY` secret.
Open the HTTPS preview directly. Browser microphone use requires HTTPS.

The preview uses in-memory conversations until `DATABASE_URL` is set.

In text or voice, AgroArth automatically learns explicitly stated conversation details, such as plot names,
and lasting preferences, such as preferred units. Conversation details stay in that chat. Lasting preferences
apply to new chats in the same browser profile. Open **Memory** to review or clear saved preferences.
Switching between text and voice carries over recent turns. To get new details from a PDF discussed in an earlier
turn, attach the file again.
Add a Neon PostgreSQL connection string as a secret in Render and redeploy.
A reopened page can resume the existing conversation from its browser tab
after a server restart. Chat events and the voice weather city use ADK
database state. The preview uses browser-tab conversation tokens. It does not provide cross-device account history. To enable catalog retrieval, prepare an index from PDFs approved for this
preview and import it from a trusted machine with the same `DATABASE_URL`.
The import stores the matching source PDFs, passages, and optional vector
database in private PostgreSQL.

```powershell
python -m agroarth_agent.rag_snapshot --index 'path/to/index.json' --sources 'path/to/RAG docs'
```

Redeploy or restart the preview after import. The server loads the snapshot
into its temporary filesystem on startup. The public repository contains
only source metadata.
Users can attach a PDF in chat for the current turn.
