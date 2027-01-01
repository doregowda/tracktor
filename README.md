# TrackTor

A FastAPI web app for timing customer sessions and calculating fares from an hourly rate.

## Run locally

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. Enter a name, phone number and hourly rate, then start and end a session. The meter updates live.

## Device-local sessions

The web interface stores active and completed sessions, payments, remarks and balances in the browser's localStorage. Session operations run on the device and are not sent to the FastAPI server. Data persists across page reloads and app restarts while that browser/WebView storage remains available. Each device and origin has its own history. Clearing app/browser data or uninstalling the app may erase it.

For an Android APK that loads this website in a WebView, the Android project must enable DOM storage (`WebSettings.setDomStorageEnabled(true)`) and use a persistent WebView profile. The Android project is not included here. The hosted page and its scripts still need to load from the website; fully offline startup requires packaging the web assets in the APK.

Existing records in the server's `fares.sqlite3` are not automatically imported or synced. The original FastAPI session endpoints remain available at /docs for legacy use. Reset in the web interface erases only the current device's local history.

Run the device storage tests with `node --test tests/local-sessions.test.cjs`.

Amounts are displayed in INR (₹). Fare is calculated from actual elapsed seconds and rounded to the nearest paise.

## Reset sessions

Select **Reset sessions & balance** beside Yet to receive. The confirmation dialog warns that all sessions, including running sessions, and their payments and remarks will be permanently erased. Confirming resets Yet to receive to ₹0. Cancel leaves all data unchanged.

## Payments

Ending a session opens a payment dialog. Enter the amount received and save it, or close the dialog and record it later from Recent sessions. Choose Save Permanently to lock the payment. A payment saved this way cannot be edited again.

Each completed session stores its own balance. The next session for the same phone carries forward the most recently completed session's balance, then adds its fare and subtracts its payment. Changing a payment updates only that session's balance. Other saved balances remain unchanged. A negative balance indicates credit. Existing records are migrated using their original per-session fare minus payment as the starting snapshot.

## Editing during development

Run from the project root with:

```sh
python -m uvicorn app.main:app --reload --reload-include '*.html' --reload-include '*.js' --reload-include '*.css'
```

The installed `uvicorn[standard]` includes the file watcher. Python changes trigger a restart with `--reload`. The include options also watch templates and static files. JavaScript and CSS URLs include their modification times to refresh cached assets when the page is reloaded. Restart the server once after updating the asset versioning code.

If changes still do not appear, check that VS Code has opened this project folder and that the browser is using the port printed by Uvicorn. Stop any older server with Ctrl+C in its terminal before starting the current one.

## Editing elapsed time

In Recent sessions, select the duration's Edit button for a completed session. Enter hours, minutes and seconds, then choose Save Permanently to lock the duration. The fare and balance for that session are recalculated using the saved hourly rate and payment. Other session balances remain unchanged. The original start and end timestamps are retained. Payment and duration locks are independent.

## Search and remarks

Search Recent sessions by customer name, phone number or remarks. Search checks the full history and returns up to 50 matching sessions. Select Add remarks or an existing remark to save a note of up to 1,000 characters per session.
