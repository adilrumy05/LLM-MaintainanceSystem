# Checklists, photo evidence and the Expo SDK 57 upgrade

**Owner:** Aichner Anak Abert Achilles Nunong · **Drafted:** 29 November 2026, from the commit history and the code, for Aichner to check and correct

This part turns an answer into a procedure a technician works through one step at a time. Each step can show the manual's reference picture, hold a timer, or require a fresh photo as evidence before it can be ticked off. It also covers the upgrade that kept the app running on current phones (Expo SDK 57), and Aichner's early work on the input-checking middleware.

---

## What is in this part

### App (`LLM-Mobile/`)

| Feature | What it does | Where the code is |
|---|---|---|
| Guided procedure | Shows a procedure one step at a time, with its warning level, the manual's reference picture and any timer. | `components/ProcedureViewer.jsx` |
| Interactive checklist | The whole procedure as a list. Steps can be opened in any order, and moving around the list is kept separate from ticking steps done. It reuses the guided step's controls, so photos and timers behave the same in both views. | `components/ChecklistViewer.jsx`, shown from `components/BotMessage.jsx` |
| Photo evidence | Some steps need the technician's own photo before they can be ticked, for example a reading on a meter. That photo must come from the camera, not the photo library, so it's a fresh record of the actual unit. | `ProcedureViewer.jsx` (`photoRequired`), `services/photo.js` (`cameraOnly`) |
| Expo SDK 57 | The app and all its Expo modules were moved from SDK 54 to 57 after Expo Go on iPhone stopped supporting 54. | `LLM-Mobile/package.json`, `app.json` |

### Back end (`backend-node/`)

| Feature | What it does | Where the code is |
|---|---|---|
| Which steps need a photo | The steps agent sets `photo_required` on a step only when it produces something a photo can usefully record. The prompt tells it to be conservative. | The steps prompt in `server.js` (search for `photo_required`) |
| Reference pictures that keep their timers | Matching a manual picture to a step used to strip the step's `[[TIMER:...]]` marker. Now both survive. | `server/services/stepImages.js` |
| Input checking | Early work, with Adil and Andrei, on the middleware that rejects script, SQL and oversized input before it reaches the model | `server/middleware/sanitize.js`, `validate.js`, `outputSanitize.js` |

---

## Checking that it works

**Automated tests** for this part:
- `LLM-Mobile/tests/`: `ChecklistViewer.test.jsx`, `checklistPhotoRequirement.test.jsx`, `requiredCameraPhoto.test.js`
- `backend-node/tests/unit/stepImages.test.js`

Run them with `npx jest` in `LLM-Mobile/` and in `backend-node/`. On 29 November 2026 every test passed.

**By hand:** ask for a procedure, such as cleaning the air filters.
1. Open the checklist. Each step should have its warning level, and pictures where the manual has them.
2. Jump to a later step and back: what is ticked shouldn't change.
3. On a step that asks for a photo, the tick should stay locked until a photo is taken. The button should open the camera, not the gallery.
4. A step with a wait should still show its timer when it also has a reference picture.

---

## Known limits

- **On the web, a required photo can't be taken**, because the camera-only capture is phone-only. A step that needs a photo can't be completed in the browser build.
- **Whether a step needs a photo is the model's call.** The prompt asks it to be conservative, but it can still ask for a photo where one isn't useful, or skip one where it would be.

---

## Not in the repository

- **The automated RAG evaluation** (Sprint 6, item SB8), which checks that answers stay grounded in the manual and fall back safely when the manual has no answer. *[Aichner: add where the evaluation scripts and results live, or commit them.]*
- **The document-ingestion research** comparing PDF extraction methods for text, tables and images.
- **The project account** used for the handover. Aichner created it and made it Owner on Firebase on 29 November 2026. Its login details go to the client privately, never through the repository.
