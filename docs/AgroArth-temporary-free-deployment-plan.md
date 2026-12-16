# AgroArth temporary free deployment plan

## Recommendation

Use a **Render Free Web Service** for a small, invite-only preview that people can open on their own. Prove the live voice flow on Render first, including the first request after the host has gone idle. Add **Neon Free PostgreSQL** before inviting testers who need to reopen their conversations.

For a **single scheduled demo**, use an email-restricted **Cloudflare Quick Tunnel** from the working local machine. Keep Gemini for text and voice and Open-Meteo for voice-only weather in both paths.

**Status:** This is a deployment plan. AgroArth has been verified locally. The hosted voice path, authentication, and durable Postgres sessions still need to be implemented and tested.

## Services

| Service | Purpose |
| --- | --- |
| **Render Free Web Service** | Host the browser app, Python backend, and secure WebSocket for live voice. |
| **Neon Free PostgreSQL** | Save committed transcripts, the selected weather city, and explicitly saved preferences by account once database-backed sessions are implemented. |
| **Gemini and Gemini Live** | Generate answers and handle streaming voice using the existing integration. Verify that the configured models fit the preview account’s quotas. |
| **Open-Meteo** | Resolve the Indian city or postal code spoken by the user and fetch the forecast. Confirm the provider plan fits the preview’s intended use. |
| **Git repository** | Supply the deployment source. Store API keys and the database connection string in Render’s environment settings. |

[Render Free](https://render.com/docs/free) · [Render WebSockets](https://render.com/docs/websocket) · [Neon plans](https://neon.com/docs/introduction/plans) · [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) · [Open-Meteo plans](https://open-meteo.com/en/pricing)

## Implementation sequence

1. **Prepare a restricted test deployment.** Pin the Python runtime and dependencies. Configure Uvicorn to bind to `0.0.0.0` and read Render’s `PORT`. Allow the exact preview origin for HTTP and secure WebSockets. Restrict access to invited testers or existing AgroArth sign-in. Verify conversation ownership and store API keys in Render’s server-side environment.
2. **Prove hosted voice before adding persistence.** On Render, use a real microphone to ask “What’s the weather in Pune?” and listen for the spoken reply. Ask a follow-up in the same session. Repeat the voice test after the service has gone idle, measuring time to first audio on both a warm service and a cold start. The current in-memory sessions are sufficient for this test.
3. **Check usage and cost before sharing the link.** Verify the configured Gemini Live model’s quota and pricing, Open-Meteo’s preview terms, and Render’s bandwidth and build limits. Measure usage for a completed voice session. Set per-user request and voice limits based on the demo budget.
4. **Package the approved document snapshot.** Deploy the matching read-only pilot index and source manifest using documents cleared for hosted testing. Verify an exact product variant and an answer with the expected PDF page citation.
5. **Add Neon for a preview testers can revisit.** Move ADK session storage and the spoken weather city into PostgreSQL. Tie conversations to authenticated accounts and use stable turn IDs to deduplicate retries. Ask for Pune weather by voice, restart the service, reconnect to the same conversation, and ask “Will it rain tomorrow?” Confirm that the agent still uses Pune, fetches a fresh forecast, and shows the committed turns once. Verify that a second tester cannot access the first tester’s history.

[Render web service configuration](https://render.com/docs/web-services) · [ADK persistent sessions](https://adk.dev/sessions/session/)

## Free-tier limits that affect the demo

- **Cold starts.** Render Free sleeps after 15 minutes without incoming traffic. Waking it can take around a minute. Allow for a reconnect or a wait before the first voice turn.
- **Storage.** Render’s writable filesystem is ephemeral. The read-only document snapshot can be shipped with the build. Store live conversation history in PostgreSQL if testers need it after a restart. Render’s own free PostgreSQL database expires after 30 days, which is why this plan uses Neon for the continuity test.
- **Quota and spend.** Render, Neon, Gemini, and Open-Meteo each have their own limits. Free hosting only covers the eligible hosting usage. Confirm the Gemini Live model’s quota and pricing before inviting testers. Review Render’s bandwidth and build usage rules alongside the workspace billing configuration.
- **Scope.** Use a small, invite-only group and keep valuable user data out of the temporary preview until retention and export have been tested. Keep the existing Google Cloud plan for a production release with tested recovery and operational ownership.

[Render free-tier limits](https://render.com/docs/free) · [Neon plans and limits](https://neon.com/docs/introduction/plans)

## One-time alternative

For a short demo from the existing local machine, use a **Cloudflare Quick Tunnel** with an email allowlist. Configure the tunnel origin in the app, verify secure WebSocket voice through the link, and leave the computer and tunnel running during the demo. The tunnel gives testers a temporary URL, while history still follows the local app’s in-memory lifecycle. [Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)

## Done when

- [ ] A real microphone-to-speaker weather exchange works over Render’s secure WebSocket, including after a cold start.
- [ ] The agent recognizes the spoken city and uses it for follow-ups in the same session.
- [ ] An approved document query returns the expected PDF page citation.
- [ ] Gemini Live quotas, Open-Meteo terms, Render usage limits, and the demo’s per-user caps are checked before sharing the link.
- [ ] For a preview testers can revisit, Neon is connected and the Pune restart test preserves committed turns and the selected city.
- [ ] Invited access, account isolation, and teardown or data export are verified.
