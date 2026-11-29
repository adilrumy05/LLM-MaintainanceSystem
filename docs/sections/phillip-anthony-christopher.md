# Records, repair reports, timers and the iPhone build

**Owner:** Phillip Anthony Christopher · **Drafted:** 29 November 2026, from the commit history and the code, for Phillip to check and correct

This part covers what the system keeps after a job (the audit log, the repair report) and two things that make it usable in the field: timers for the waits a manual prescribes, and the iOS build that puts the app on an iPhone. It also covers the admin-only checks on the server, and the scripts that loaded the manual images into Firebase.

---

## What is in this part

### Back end (`backend-node/`)

| Feature | What it does | Where the code is |
|---|---|---|
| Audit log | Saves every exchange to Firestore `audit_logs`, one document per chat session: question, answer, sources and time. Human review and the repair report both read from it. | `server/services/auditLogger.js` |
| Repair report | Reads one finished session from `audit_logs` and asks the model for a one-page summary of what was diagnosed and done, with the manual pages cited. It is a summary a supervisor can read in a minute, not a transcript. | `server/services/reportGenerator.js`; `POST /api/report`, `GET /api/report/:sessionId` |
| Admin-only actions | Deleting a user and resetting a password check the caller's Firebase token, then look up their role in Firestore. The app's own claim to be an admin is not trusted. | `server/middleware/requireAdmin.js`; `DELETE /api/users/:uid`, `PATCH /api/users/:uid/password` |
| Manual integrity check | Hashes a manual file with SHA-256 and compares it with a known-good hash. **Not wired into any request yet** (see Known limits). | `server/middleware/manualVerification.js` |
| Image and document upload scripts | One-off scripts that copied the OCR page images and manual documents into Firebase Storage and Firestore, with checkpoint files so an interrupted upload resumes. | `uploads/migrateImages.js`, `uploads/uploadToFirebase.js`, `uploads/uploadDocuments.js` |

### App (`LLM-Mobile/`)

| Feature | What it does | Where the code is |
|---|---|---|
| Procedure timers | When a manual says to wait (for example, before restarting), the answer model adds a `[[TIMER:seconds|label]]` marker. The app turns it into a countdown under that step and schedules a phone notification. The countdown works from an end time, not by counting down, so it stays right when the phone is locked or the app is in the background. | `services/procedureTimers.js`, `components/ProcedureTimer.jsx` |
| Repair report PDF | Turns the report into a PDF and opens the phone's share sheet (WhatsApp, Mail, Files). Checklist photos are shrunk to 820 px wide so a report stays small enough to send. | `services/reportPdf.js` |
| Session history per user | Chat history is stored in Firestore per user instead of on the device. | `app/history.jsx` |
| iOS build and TestFlight | EAS build profiles, the iOS bundle ID, the export-compliance setting, and the App Store Connect submit profile. Builds 2 to 7 went to testers and the client through TestFlight. | `eas.json`, `app.json` |
| App icon | The team artwork, replacing the placeholder icon. | `assets/icon.png` |

---

## Building and releasing the iPhone app

The build profiles are in `LLM-Mobile/eas.json`:

| Profile | Used for | Points at |
|---|---|---|
| `development` | Development build for testing on a device (expo-dev-client) | Whatever `EXPO_PUBLIC_API_URL` is set to locally |
| `preview` | Internal builds; Android gets an installable APK | The Railway back end |
| `production` | TestFlight and the App Store; the build number goes up by itself | The Railway back end |

To release a new iPhone build:

```powershell
cd LLM-Mobile
npx eas-cli build --platform ios --profile production
npx eas-cli submit --platform ios --profile production
```

Then add the build to the tester group in App Store Connect. Testers get it through the TestFlight app.

These steps need the Expo account that owns the project and an Admin role in App Store Connect. Both move to the project account at handover.

---

## Checking that it works

- **Automated:** `LLM-Mobile/tests/stepTimer.test.jsx` covers the timers. Run every app test with `npx jest` in `LLM-Mobile/`.
- **By hand:** ask a procedure question that includes a wait. A timer should appear under that step. Lock the phone, and the notification should still arrive. Finish the job and generate the repair report: it should list the steps done and the pages cited, and the share sheet should open with a PDF.

---

## Known limits

- **TestFlight builds expire 90 days after upload.** Build 7 (8 November) stops working around 6 February 2027. Releasing a new build means running the two commands above.
- **The back-end address is built into the app.** `EXPO_PUBLIC_API_URL` in `eas.json` points at the current Railway URL. If the Railway project moves or is renamed and the URL changes, update `eas.json` and release a new build.
- **The Android package name is still a placeholder** (`com.anonymous.LLMMobile` in `app.json`). Change it before any Play Store release.
- **The manual integrity check is written but not used.** Nothing calls `verifyManualIntegrity()` yet, so a changed manual would not be detected.
- **`migrateImages.js` has a hard-coded Google Drive path** (`INPUT_ROOT`). Change it before running the script on another machine.
- **The Apple developer account is Phillip's personal account.** The client already has access to App Store Connect, and the project account is added as Admin at handover. Moving the developer membership itself to another Apple ID isn't possible, so a long-term release needs the client's own developer account.

---

## Not in the repository

- **The operating cost estimate** (cloud hosting against a company-owned GPU workstation, for 20 technicians). It is summarised in the deployment and handover report: about US$172 a month on managed cloud, or US$168 on a workstation before hardware, backups and IT staff.
