# The app's screens, admin tools, first voice input and the test system

**Owner:** Prince Chikukwa · **Drafted:** 29 November 2026, from the commit history and the code, for Prince to check and correct

Prince built the mobile app's first version in April 2026, and most of the screens a user moves between still come from it: sign-in, the tab layout, the admin dashboard, user management, the Activity feed, session history, analytics and the profile. This part also covers the first voice input, the Report Issue button, the automated test system and its records, the one-click `start.bat`, and the Android build.

---

## What is in this part

### App screens (`LLM-Mobile/app/`, Expo Router: one file per screen)

| Screen | What it does |
|---|---|
| `login.jsx`, `index.jsx`, `_layout.jsx` | Sign-in with Firebase, then the tab layout. Admin-only tabs only appear for admins. |
| `admin.jsx` | Admin dashboard: users, analytics, audit logs and agent status, with a count of sessions waiting for review |
| `usermanagement.jsx`, `userform.jsx` | Add and edit users and set their role (Admin, Expert, Intermediate, Beginner) |
| `activity.jsx` | The Activity feed: alerts and technician reports, grouped and expandable, with search and pull-to-refresh |
| `history.jsx` | The audit log viewer, where an admin opens a session and approves or rejects it |
| `mysessions.jsx` | A technician's own past sessions |
| `analytics.jsx` | Session counts, approval rate and pending reviews |
| `documents.jsx` | The manual library, from `GET /api/documents` |
| `agentconfig.jsx` | System Agent Status: checks whether the back end, retrieval service and Qdrant answer |
| `profile.jsx` | The signed-in user's name, role and join date |

Roles: at sign-in, `login.jsx` reads the user's record from Firestore `Users`, `_layout.jsx` keeps it in a shared context, and `hooks/useRole.js` gives every screen `isAdmin`, `isExpert` and so on.

### Other features

| Feature | What it does | Where the code is |
|---|---|---|
| Report Issue | A technician flags an answer as wrong, unclear or unsafe. The report lands in the Activity feed for admins. | `app/dashboard.jsx` (Report Issue modal), written to Firestore `Alerts` |
| First voice input | Hold to record, then Whisper transcribes the question. Adil later built hands-free mode and the one mic button on top of it. | `hooks/useVoiceRecording.js`; `backend-node/server/routes/transcribe.js` |
| Web support | Added `react-native-web` and fixed Firebase sign-in on the web, so the same code runs in a browser. Andrei later reworked the web layout and deployed it on Railway for user testing. | `LLM-Mobile/package.json` |
| Android build | The `preview` EAS profile builds an installable APK against the Railway back end. A Play Store release was researched and deferred (it needs 12 testers for 14 days first). | `LLM-Mobile/eas.json` |
| One-click start | `start.bat` checks the ports and Docker, then starts the retrieval service, back end and app. With Qdrant Cloud in `.env`, it skips the Docker check. | `start.bat` (repository root) |

### Test system

| Item | Where it is |
|---|---|
| Retrieval service tests (pytest) | `server/rag/tests/test_rag_api.py` |
| App test setup (Jest with `jest-expo`) | `LLM-Mobile/package.json`, `LLM-Mobile/tests/` |
| What every automated test checks | `backend-node/tests/TEST_DOCUMENTATION.md` |
| Every recorded test run | `backend-node/tests/TEST_REGISTER.md` |
| One script that runs every suite | `run-all-tests.ps1`: **not in the repository** (see Known limits) |

---

## Checking that it works

Automated (29 November 2026: 387 back-end, 157 app and 4 retrieval tests, all passing):

```powershell
cd backend-node;  npx jest
cd ..\LLM-Mobile; npx jest
cd ..;            python -m pytest server/rag/tests -q
```

The retrieval tests call the real Qdrant collection, so they need `QDRANT_URL` and `QDRANT_API_KEY` in the root `.env`.

By hand: sign in as an admin and open each tab. User management should list users with their roles. The Activity feed should show alerts and Report Issue entries. History should let you approve a pending session. Analytics should count it.

---

## Known limits

- **`run-all-tests.ps1` was never committed.** `.gitignore` excludes every `*.ps1` file, but `TEST_DOCUMENTATION.md` and `TEST_REGISTER.md` both tell readers to run it. Either add it with `git add -f run-all-tests.ps1`, or replace those instructions with the three commands above.
- **System Agent Status only works on a local machine.** It finds the retrieval service and Qdrant by swapping the port in the back-end URL (8000 to 8001 and 6333). On Railway those services live at other addresses, so they always show as offline.
- **Report Issue writes straight to Firestore** from the phone, not through the back end, so the server never checks those writes. Each report also stores the reporter's email address, so think about who can read the `Alerts` collection.
- **Three early components are no longer used:** `components/AgentStatus.jsx` (replaced by `WaitStatus.jsx`), `components/RecommendationReview.jsx` (a prototype with sample steps) and `hooks/useShakeTrigger.js` (shake-to-talk, replaced by the one mic button). They can be deleted.

---

## Not in the repository

- **The research paper.** Prince led the writing: abstract, introduction, results and conclusion. It is in the handover folder.
- **The account transfer procedure.** The order of the handover steps is in the deployment and handover report.
