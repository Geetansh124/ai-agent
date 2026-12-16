# AgroArth cloud deployment plan

**Status:** Proposed architecture. The existing app has been tested locally. A cloud deployment, cross-instance session recovery, and production load testing are pending.

## Recommendation and honest assessment

Deploy the existing Python and Google ADK app on **Google Cloud Run**. Start with **Cloud SQL for PostgreSQL** for account-to-conversation mappings, committed turns, and durable memory. Keep the current Gemini text and Live configuration, Open-Meteo, and the four-PDF search implementation for private staging. Move document search to PostgreSQL and `pgvector` after voice recovery and the database restore drill pass.

This approach preserves the voice stack that already recognized a synthetic spoken request and returned audio. The local app is a pilot with in-memory conversations and a four-PDF index. Cloud reliability, retrieval quality across the full corpus, and disaster recovery still need validation. The earlier architecture document proposed a Cloudflare-first target. Record the Cloud Run and PostgreSQL choice before provisioning.

**First milestone:** A signed-in staging buyer can continue the same voice conversation after the server instance is replaced. Verify that two tabs cannot write to the conversation at the same time and that committed history, the weather city, and saved preferences survive.

## 1. Current capabilities and cloud scope

| Area | Current local behavior | First cloud release |
| --- | --- | --- |
| Text and voice | ADK text chat and Gemini Live voice. A synthetic spoken weather request was recognized and returned audio. | Keep the existing flows. Validate the configured Gemini models, project quotas, browser behavior, and latency in staging. |
| Weather and location | Voice-only weather. Users say an Indian city or postal code, and the voice session remembers the city. | Keep the same voice experience. Store the conversation’s selected city durably and refresh forecasts on request. Device location stays disabled. |
| Documents | Local SQLite hybrid search, exact product matching, bounded retry, and page citations. Four PDFs were used in the pilot. | Stage the four-PDF index as a versioned, read-only artifact. After voice recovery passes, migrate to PostgreSQL full-text search and pgvector, test retrieval parity, and publish approved documents in batches. |
| PDF uploads | An attachment is supplied to the agent on the relevant turn. | Preserve attachment handling. Separate private attachments from shared retrieval. Tell the user when recovery requires uploading the attachment again. |
| Conversation memory | Application sessions and the weather city are held in memory. | Use signed-in ownership, durable conversation history, resumable voice context, and explicitly saved account preferences. |
| Marketplace workflows | The local agent answers document, weather, and calculation questions. | Reuse the AgroArth sign-in contract. Treat orders, stock, pricing, and support integrations as a later milestone with separate authorization and tests. |

## 2. Cloud services

| Service | Responsibility |
| --- | --- |
| **Cloud Run service** | Serve the browser app, text API, and voice WebSocket from the same HTTPS origin. Run the existing Python and ADK app. |
| **Cloud SQL for PostgreSQL** | Keep durable ADK events, app state, and memories in the first staging release. Add the document publication records, full-text search, and pgvector in the later retrieval migration. Separate public knowledge and private conversation data by schema and permissions. |
| **Private Cloud Storage** | Store approved source PDFs, immutable versions, and ingestion artifacts. Use narrowly scoped access for source review and publishing. |
| **Cloud Run Jobs** | Extract PDF pages, flag OCR or table-review gaps, build embeddings, and prepare index generations for review. |
| **Artifact Registry and a CI/CD workflow** | Build versioned container images, run tests, deploy to staging, and promote reviewed revisions. |
| **Secret Manager and service accounts** | Grant the running application only the credentials and resources it needs. Store provider and database credentials server-side. |
| **Cloud Logging, Monitoring, and Billing** | Track voice reliability, retrieval quality, application limits, database capacity, and spend. |
| **Google Gemini** | Keep the current text and Live integration for staging. Select the production model and endpoint after verifying availability, quotas, and data handling for the chosen configuration. |
| **Open-Meteo** | Run city geocoding and forecast requests from the voice tool on the server. Configure an appropriate commercial plan before a commercial release. |

References: [Cloud Run WebSockets](https://docs.cloud.google.com/run/docs/triggering/websockets) · [Cloud Run Jobs](https://docs.cloud.google.com/run/docs/create-jobs) · [Cloud SQL vector search](https://docs.cloud.google.com/sql/docs/postgres/generate-manage-vector-embeddings) · [Secret Manager with Cloud Run](https://docs.cloud.google.com/run/docs/configuring/services/secrets) · [Open-Meteo plans](https://open-meteo.com/en/pricing)

## 3. Memory and recovery

Use the existing marketplace’s verified account ID as the owner of a stable AgroArth conversation ID. Replace the current in-memory runner persistence with ADK’s database session service and persist the application’s own conversation-to-session mapping separately. The mapping must survive a restart even when the browser reconnects to a different instance.

| Data | Storage and behavior |
| --- | --- |
| **Conversation history** | Persist finalized user and assistant messages with stable turn IDs, ordering, timestamps, and citations. Keep inputs and responses distinguishable when a turn is interrupted. |
| **Short-term context** | Save the current crop, product or formulation, and the weather city under the conversation. Use the stored city to answer follow-up weather questions and fetch a current forecast. |
| **Working context for the model** | Load a versioned summary and recent turns when opening a conversation. Preserve source turn IDs for the summary so the app can recover details from the original records. |
| **Long-term preferences** | Save explicitly requested facts under the signed-in account. Provide view, edit, and delete operations. Treat an automatically selected weather city as conversation context, and save it across conversations only on request. |
| **Voice continuity** | Store connection state needed for resumption server-side with appropriate expiry. If provider resumption fails, open a new Live session using committed app state. Resume tokens are credentials and should be scoped and protected. |
| **Audio and attachments** | Retain finalized transcript text. Keep raw audio transient by default. Use a separate private lifecycle if the product later requires saved attachments or recordings. |

### Reconnect and crash behavior

1. Commit a finalized user turn before marking it accepted. Persist the assistant reply before marking it complete. Use a stable turn ID and database constraints so retries cannot create duplicate turns.
2. Give each conversation one active voice writer across Cloud Run instances. Use a PostgreSQL lease with expiry and an increasing generation number. Require the current lease generation when committing voice turns so a replaced writer cannot make stale writes. Test two tabs reconnecting at once.
3. On disconnect, recover the last committed turn from PostgreSQL. Use bounded reconnect retries and show connection status. Try Gemini Live resumption, then create a new Live session from the saved summary, recent turns, and conversation state when needed.
4. If the connection drops mid-utterance, ask the user to repeat the unfinished part. Verify that committed turns survive instance replacement and appear exactly once.
5. Enable backups and point-in-time recovery in staging. Restore a backup to a fresh database and check conversations and preferences. Record the time to restore and the latest recoverable commit before setting a recovery promise. Test application replacement, database failover, and disaster recovery separately.

**Migration limit:** Existing conversations held only in RAM may be recoverable while the original process is alive and export is possible. Sessions already lost to prior restarts cannot be reconstructed from the app. Inventory and export recoverable history before cutover, with the user’s approval and verified ownership.

References: [ADK persistent sessions](https://adk.dev/sessions/session/) · [Gemini Live reconnect and session resumption](https://aistudio.google.com/docs/live-api/session-management) · [Cloud SQL high availability](https://docs.cloud.google.com/sql/docs/postgres/configure-ha) · [Point-in-time recovery](https://docs.cloud.google.com/sql/docs/postgres/backup-recovery/pitr)

## 4. Document ingestion and release controls

- Keep the current corpus and embedding behavior fixed during private voice staging. Use a matching, read-only index and source manifest that are authorized for staging use.
- After the voice recovery gate passes, export the pilot passages with document ID, file hash, source version, PDF page, chunk ID, and embedding generation. Compare local and cloud results on the same queries before changing the embedding model.
- Keep exact formulation lookup structured. Ask for clarification on ambiguous names before searching. Require a source passage to support the cited page, and allow one targeted retrieval retry.
- Build and validate a new index generation before switching the active pointer. Keep a previous generation available for rollback and support revocation of withdrawn sources.
- Review source rights, provenance, and extraction quality before publication. The local ICAR copy was marked preview-only after certificate verification failed, and one pilot page was flagged for OCR or manual review. Verify the source independently before making it eligible for production indexing.
- Keep agricultural product-use recommendations outside the first release until qualified reviewers approve the exact, current records. Keep private transcripts and uploads outside the shared knowledge index.

## 5. Deployment phases

| Phase | Work | Exit criteria |
| --- | --- | --- |
| **1. Private staging** | Containerize the app, configure HTTPS and the existing sign-in, and enforce a production origin allowlist. Keep the current Gemini configuration and the four-PDF index. | Signed-in text and voice work over HTTPS. Another account cannot access the same conversation or voice WebSocket. |
| **2. Durable voice and recovery** | Move session mappings, transcripts, preferences, and the weather city to PostgreSQL. Add a single-writer lease, turn deduplication, Live resumption, and backup restoration. | A buyer resumes the same conversation on another instance. A two-tab race produces one writer. A restored database contains the expected committed turns and preferences. |
| **3. RAG migration** | Move the pilot index to PostgreSQL full-text search and pgvector. Add the versioned ingestion pipeline. | Exact formulations and page citations match the pilot baseline. Revoked sources stay out of results. The active index can be rolled back independently of the app. |
| **4. Buyer pilot** | Release to a limited group. Test real mobile networks in India, provider outages, and English and Hindi retrieval. | Measure time to first audio, reconnect success, citation accuracy, forecast failures, and cost per completed voice session before sizing production. |
| **5. Public rollout** | Promote the reviewed revision, expand traffic gradually, and rehearse rollback. | Confirm the production budget, provider configuration, source approvals, retention settings, and operational ownership. |

### Required test before moving the index

Sign in as a buyer, say “Use Pune as my weather city,” ask a cited document question, and save an explicit preference. Interrupt a new utterance, replace the running instance, then reconnect to the same conversation from two tabs. Verify that only one tab can write, the agent asks for the unfinished speech again, and committed turns and citations appear exactly once. Ask “Will it rain tomorrow?” to verify that the agent remembers Pune and fetches a fresh forecast. Confirm that a second account cannot see the history or preference. Restore a backup to a fresh database and verify the expected committed records.

## 6. Operations and costs

- Start with separate staging and production projects. Choose a region after checking voice latency from India, model availability, and data-location requirements.
- Track Gemini text and audio usage, Cloud Run instance and connection time, Cloud SQL compute and backups, storage, and forecast calls. Price the rollout using measured pilot usage and expected concurrent voice sessions.
- Configure budget alerts and independent service controls for instance counts, connection pools, per-account sessions, and provider calls. An alerts-only budget provides notification. Operational limits need their own configuration. [Google Cloud budgets](https://docs.cloud.google.com/billing/docs/how-to/budgets)
- Keep logs free of raw audio, provider keys, resume tokens, and default full transcript capture. Track operational identifiers, timings, failures, and index versions.
- Agree on transcript and memory retention. Test account deletion and export before release. During rollback, keep the data schema compatible and preserve committed history and memory.

## Open decisions before provisioning

Confirm the cloud project and approved pilot budget, production domain and identity integration, first region, retention rules, and who owns document approval and recovery tests. Fund private staging and the durable voice and restore tests first. Start the document index migration after those tests pass. Use the mobile pilot measurements to size the public release.
