# Agents, voice, photos and the chat experience

**Owner:** Adil Rumy (Team Leader) · **Last checked against the code:** 29 November 2026

This part of Maintenance Copilot covers what happens around an answer: the agents that react to it, the human review that follows it, and the ways a technician asks and reads it (photos, voice, follow-ups, pictures). How manuals are read in and searched is Andrei's part, in [`server/rag/README.MD`](../../server/rag/README.MD). Setting up a machine from scratch is in [`docs/SETUP.md`](../SETUP.md).

Air-conditioner manuals are only our test case. Nothing below is specific to them.

---

## What is in this part

### Back end (`backend-node/`)

| Feature | What it does | Where the code is |
|---|---|---|
| Alert agent | Plain keyword rules run on every answer. Critical words (lockout, tagout, high voltage, electrocution and similar) raise a critical alert in the Activity feed, and warning words (caution, PPE) a lower one. No model call, so its behaviour is fully testable. | `server.js`, `detectAlerts()` |
| Priority adjustment agent | On a critical alert, creates a high-priority task in `maintenance_tasks`, assigned to an expert and linked to the session and its sources. | `server/agents/priorityAdjustmentAgent.js` |
| Human review | Every exchange is logged as "pending review". An admin approves or rejects the session, and the record keeps who, when and why. This is shared work: Phillip built the audit log, Prince built the review screen, and I wired the approval into each session's record. | `POST /api/approve`, `POST /api/reject` in `server.js`; `server/services/auditLogger.js` |
| Role-based answers | Beginner, Intermediate and Expert get different system prompts. Beginner answers explain each term and give one action per step. | `ROLE_SYSTEM_PROMPTS` in `server.js` |
| Signed-in check for animations | Animations cost money, so `/api/animate` checks the caller's Firebase token. (The admin-only check, `requireAdmin.js`, is Phillip's.) | `server/middleware/requireUser.js` |
| Photo-and-ask | Reads the equipment's nameplate from a photo, confirms the model, and limits the search to that unit's manual. If it can't read the model, it asks for another photo instead of guessing. | `server/services/visionIntake.js` |
| Voice transcription | Whisper, told to expect English (it used to hear the client's English as Malay). Prince wrote the first version of this route; I added the language setting. | `server/routes/transcribe.js` |
| Spoken answers | Hands-free reads a short version aloud. If that version would drop a warning or a measurement, it is thrown away and the full answer stays on screen. | `server/services/spokenAnswer.js` |
| Answer detail | Standard or Detailed answers. Brief exists but is switched off, because it could not be shown to keep every safety detail. | `server/services/responseDetail.js`; [`docs/RESPONSE_DETAIL.md`](../RESPONSE_DETAIL.md) |
| Follow-ups | A follow-up carries the previous question and answer, so "explain it more simply" rewrites the same answer instead of starting again. | `server/services/followUp.js` |
| Step pictures | Pictures come only from the manual the answer used, labelled with manual and page. | `server/services/stepImages.js` |
| Answer model and effort | Which OpenAI model answers, and how much it reasons. Lowered after user testing: a typical answer went from 23 s to 13 s. | `server/services/answerModel.js`; `server.js` |
| Animations (off) | A feasibility test that turns a procedure into a short schematic animation. Off by default because each one costs money. | `server/services/animation/`; [`docs/ANIMATIONS.md`](../ANIMATIONS.md) |
| Firebase key from a variable | Railway has no key file, so the back end can read the Firebase service account from an environment variable. | `server/config/firebaseAdmin.js` |

### App (`LLM-Mobile/`)

| Feature | Where the code is |
|---|---|
| Chat screen, photos, follow-ups | `app/dashboard.jsx` |
| Answer card: copy, select, quote, "Explain more simply" | `components/BotMessage.jsx`, `QuoteChip.jsx`, `SelectTextSheet.jsx` |
| Chat options (answer detail, animations) | `components/ChatOptionsSheet.jsx` |
| Hands-free mode and the one mic button (tap to dictate, hold for hands-free), built on Prince's original voice recording | `components/MicButton.jsx`, `HandsFreeBar.jsx`, `hooks/useHandsFree.js`, `hooks/useVoiceRecording.js` (Andrei added the web version, `useVoiceRecording.web.js`) |
| Step pictures: tap to enlarge, "Doesn't match my unit" | `components/ExpandableImage.jsx`, `ProcedureViewer.jsx` |
| Wait screen that counts real seconds | `components/WaitStatus.jsx` |
| Admin review (approve or reject a session) and the Activity feed; Prince built both screens | `app/history.jsx`, `app/activity.jsx` |
| Feature switches | `constants/featureFlags.js` |
| iOS development build and TestFlight submit profile | `eas.json`, `app.json` (expo-dev-client) |

Every feature in the app can be switched off in `constants/featureFlags.js` without touching anything else.

---

## Settings

All of these are environment variables on the back end (Railway, or `backend-node/.env` locally). Defaults are what the code uses when the variable is not set.

| Variable | Default | What it controls |
|---|---|---|
| `ANSWER_MODEL` | `gpt-6-luna` | The OpenAI model that writes answers |
| `ANSWER_REASONING_EFFORT` | `low` | How long the answer model reasons. Higher is slower. |
| `STEPS_REASONING_EFFORT` | `low` | The same, for the call that builds the checklist |
| `MAX_RETRIEVAL_ROUNDS` | `2` | How many searches an answer may use. The second only happens if the first wasn't enough. |
| `EFFORT_LEVELS_ENABLED` | on | Set to `false` to force Standard answers |
| `BRIEF_ANSWERS_ENABLED` | off | Set to `true` to allow Brief answers (not recommended, see RESPONSE_DETAIL.md) |
| `TRANSCRIBE_LANGUAGE` | `en` | The language Whisper expects |
| `ANIMATIONS_ENABLED` | off | Set to `true` to allow animations |
| `ANIMATION_MODEL` | `gpt-6-sol` | The model that plans animations |
| `ANIMATION_DAILY_USD` | see `server/services/animation/service.js` | A daily spending cap for animations |
| `FIREBASE_SERVICE_ACCOUNT` | none | The Firebase service account as JSON. Use this on any host that can't hold `serviceAccountKey.json`. Never commit the key file. |
| `OPENAI_API_KEY` | none | Required. Kept in the host's variables, never in Git. |

---

## Checking that it works

**Automated tests** (29 November 2026: 387 back-end and 157 app tests, all passing):

```powershell
cd backend-node
npx jest

cd ..\LLM-Mobile
npx jest
```

The tests for this part are in `backend-node/tests/endpoints/` (`hitl`, `query.photo`, `query.voice`, `query.quote`, `query.usertesting`, `transcribe`), `backend-node/tests/unit/` (`visionIntake`, `spokenAnswer`, `stepImages`, `responseDetail`, `firebaseAdmin`) and `LLM-Mobile/tests/`. What each test covers is in [`backend-node/tests/TEST_DOCUMENTATION.md`](../../backend-node/tests/TEST_DOCUMENTATION.md), and every recorded run is in [`TEST_REGISTER.md`](../../backend-node/tests/TEST_REGISTER.md).

> **If the app tests say "No tests found":** Jest's file matching skips folders whose names start with a dot. If the repository sits under a path like `C:\.something\`, move it, or run Jest with a `testRegex` in place of the `testMatch` in `LLM-Mobile/package.json`.

**By hand, on a phone** (about ten minutes):

1. Sign in as a Beginner. Photograph a nameplate: the app should name the model and say it has the manual.
2. Ask a procedure question. Each step should cite a page, and pictures should be labelled with manual and page.
3. Tap "Explain more simply". The answer should get simpler and keep every warning.
4. Tap a picture: it opens full screen. "Doesn't match my unit" should show a confirmation.
5. Hold the mic and ask a follow-up hands-free. The spoken answer should match the screen.
6. Ask something involving high voltage. A critical alert should appear in the admin's Activity feed, and a high-priority task for an expert in Tasks.
7. Sign in as an admin and approve the session. The audit log should show who approved it and when.

---

## Known limits

These are open, and they are listed in the research paper and the handover report too.

- **The server trusts the role the app sends** for normal questions. Only admin actions check the Firebase token. A modified app could ask for Expert answers.
- **Approve and reject don't verify the reviewer.** The reviewer's name comes from the app. The server should take it from the signed-in user's token.
- **The audit log is not hashed**, so it is not tamper-evident. The plan called for this, and it was not built.
- **The alert agent works on keywords.** It catches "lockout" and "high voltage", but it will miss a hazard described in other words.
- **Voice, photos and answers use OpenAI's API.** The manual library and the records stay in the company's own systems, and only the extracts for each answer are sent. Keeping everything in-house means swapping in a self-hosted model.
