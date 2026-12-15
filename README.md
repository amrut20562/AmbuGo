# AmbuGo demo dispatch

One FastAPI web service handles dispatch for the Patient app. Driver continues to use Firebase directly. All devices can use separate internet connections. Use staged coordinates and test accounts only.

## API

| Request | Behavior |
| --- | --- |
| GET /health | Returns `{"status":"ok","service":"ambugo-backend"}`. This checks the HTTP process only. |
| POST /dispatch | Requires `Authorization: Bearer <Firebase ID token>` and JSON `{"bookingId":"<20-character Firestore auto-ID>"}`. |

Firebase Admin verifies the ID token. Only the owning PATIENT with the matching active pointer may dispatch. An existing ASSIGNED reservation is returned unchanged. SEARCHING uses one [ORS driving matrix](https://giscience.github.io/openrouteservice/api-reference/endpoints/matrix/) for eligible drivers. The body sent to ORS contains coordinates and indices only. Firebase stores the assignment and the Patient listens there.

The success response includes status ASSIGNED, driverId, ambulanceId and etaSeconds. NO_AVAILABLE_DRIVER leaves the booking SEARCHING. Errors include 401 for authentication, 403 for ownership or role, 404 for missing booking, 409 for conflicts, 422 for malformed input, 429 for routing quota, 504 for routing timeout and 503 for service failures. Retry the same booking after checking Firestore. Never submit credentials through a URL.

## Deploy on Render Free

1. Use a private GitHub repository with this directory named `AmbuGoBackend` at its root. Commit only the backend source, tests, requirements and configuration templates. Include the dotfiles .gitignore, .env.example and .python-version. Exclude the virtual environment, .env, all credential files and both reference repositories. Keep the service account file outside the repo.
2. In Render choose **New → Web Service** and connect that repository and branch. Choose Python 3, **Free**, root directory `AmbuGoBackend`, build command `pip install -r requirements.txt`, start command `uvicorn main:app --host 0.0.0.0 --port $PORT`, health check `/health`. The included render.yaml describes these same settings for a Blueprint with path `AmbuGoBackend/render.yaml`. Choose one deployment method.
3. Set the following in Render's Environment panel. Use the same Firebase project as Android.
   - `ORS_API_KEY` — the OpenRouteService API key.
   - `FIREBASE_DATABASE_URL` — exact RTDB root HTTPS URL from the Data tab, matching Driver.
   - `FIREBASE_SERVICE_ACCOUNT_JSON` — entire service account JSON object as one environment value. Preserve the escaped newlines inside private_key. Do not add surrounding shell quotes. The service identity needs Firestore read/write and RTDB read access.
4. Deploy and copy the public HTTPS origin. From PowerShell run the following commands. Expect status ok and service ambugo-backend. A request without a token should return 401. A successful health check does not validate the service account or ORS quota.

~~~powershell
$origin = (Read-Host "Render HTTPS origin").TrimEnd('/')
Invoke-RestMethod "$origin/health"
Invoke-RestMethod "$origin/dispatch" -Method Post -ContentType 'application/json' -Body '{"bookingId":"abcdefghijklmnopqrst"}'
~~~

5. In Firebase Console confirm the [Firestore rules](../firebase/firestore.rules) and [RTDB rules](../firebase/database.rules.json) from the AmbuGo workspace are published. Confirm driverUids contains the demo drivers, each mapped to boolean true. No new client permissions are needed.
6. In the Android workspace add `BACKEND_BASE_URL=` followed by the exact Render HTTPS origin to `AmbuGoAndroid/local.properties`. No quotes, credentials, /health or /dispatch suffix. Keep MAPS_API_KEY and RTDB_URL. From AmbuGoAndroid run `.\gradlew.bat :patient:assembleDebug` and use the rebuilt Patient APK. A build without an origin preserves SEARCHING and shows a setup message. Reopen and tap Retry after configuring it.
7. [Render Free](https://render.com/docs/free) can sleep after 15 idle minutes. Open /health before the presentation. Patient allows 30 seconds to connect and 120 seconds to read. If the first attempt times out, check the booking and retry only if still SEARCHING.

## Local verification

Use Python 3.12. Run these commands in PowerShell from this directory.

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
~~~

Tests use mocks and need no live credentials. For local server use, copy .env.example to .env. Set the ORS key and database URL. Leave FIREBASE_SERVICE_ACCOUNT_JSON empty and set FIREBASE_SERVICE_ACCOUNT_PATH to an absolute file path outside the repository. Inline JSON takes precedence. Start with `.\.venv\Scripts\python.exe -m uvicorn main:app`. Do not enable request header or body logging.
