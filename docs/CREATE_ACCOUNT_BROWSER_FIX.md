# Create Account Browser Crash Fix — Investigation & Report

## 1. Root Cause & Evidence

All four macOS crash reports for Brave share a **byte-for-byte identical native browser-process crash signature**:

- `~/Library/Logs/DiagnosticReports/Retired/Brave Browser-2026-12-22-102532.ips`
- `~/Library/Logs/DiagnosticReports/Retired/Brave Browser-2026-12-22-102624.ips`
- `~/Library/Logs/DiagnosticReports/Retired/Brave Browser-2026-12-22-102639.ips`
- `~/Library/Logs/DiagnosticReports/Brave Browser-2026-12-26-223924.ips`

Common signature across all four reports:
- **Browser / OS:** `Brave Browser 158.1.100.62` (ARM64) on `macOS 27.0.1 (26A434)`
- **Faulting Thread:** `Thread 0 — CrBrowserMain` (the native browser process, **not** a renderer/JavaScript thread)
- **Exception:** `EXC_BREAKPOINT / SIGTRAP` (`code 5`, `Trace/BPT trap`)
- **Identical Framework Offset Stack:** `0xbaca070 → 0xbb82cf8 → 0x980544c → 0x980bc1c → 0x97fda58 → 0x97ffde0 → 0x2eb390 → 0x3e18be0`

### Why Brave Crashed
- The crash happens inside **Brave's native `CrBrowserMain` process** rather than React, CSS animations, StrictMode, or API logic.
- Prior commit `439784b` added explicit semantic autofill tokens (`autoComplete="name"`, `autoComplete="email"`, `autoComplete="new-password"`, `autoComplete="address-level2"` on `<select>`, and `autoComplete="street-address"`). Brave crashed again on **2026-12-26 22:39:24** at the exact same binary offset (`0xbaca070`), confirming those tokens did **not** eliminate the crash and actively opted the Create Account form into Brave's native address / password / Email Aliases autofill pipeline.
- Upstream Brave tracking issues (`brave/brave-browser` #60126, #62144, #62760) document `SIGTRAP` browser-process crashes triggered by Brave's **Email Aliases / `"New Alias"` hint** and autofill popups on email/signup fields.
- Clean isolated Brave `158.1.100.62` and Google Chrome `159.0.8154.113` profiles did **not** reproduce the native crash during CDP typing or `Autofill.setAddresses` tests (even with `--enable-features=EmailAliases`), indicating the trap depends on state present in the user's real Brave profile (saved Autofill/Web Data/passwords, account-backed Email Aliases, or installed extensions). macOS TCC blocked reading `~/Library/Application Support/BraveSoftware/Brave-Browser/Default/Preferences` (`PermissionError`), so the real profile's settings/extensions could not be inspected directly.
- No macOS accessibility helper apps (Raycast, 1Password, Bitwarden, Grammarly, etc.) were running during diagnosis.

---

## 2. Files Changed

| File | Purpose |
|---|---|
| `frontend/src/components/AuthScreen.tsx` | Suppress browser/extension autofill popups on Create Account (`autoComplete="off"` + `data-lpignore`, `data-1p-ignore`, `data-bwignore`, `data-form-type="other"`, removed `address-level2` from `<select>`), preserve login autofill (`email` / `current-password`), add accessible password visibility toggle, synchronous `useRef` duplicate-submit guard, client-side validation (`noValidate`), clear network/422 error display, and URL-synced reload persistence (`/signup`, `/register`, `?mode=signup`). |
| `frontend/src/utils/authValidation.ts` | Pure, zero-dependency helpers: `getInitialAuthMode`, `validateAuthForm`, and `formatAuthError`. |
| `frontend/src/components/ErrorBoundary.tsx` | Minimal React class error boundary providing a calm recovery UI (`Try again` / `Reload page`). |
| `frontend/src/App.tsx` | Wrap `AuthScreen` in `ErrorBoundary` and navigate customers from `/signup`/`/register`/`?mode=signup` to `/` after authentication. |
| `backend/tests/test_auth.py` | Add registration edge-case tests (`test_signup_validation_rejects_invalid_inputs`, `test_signup_trims_fields_and_accepts_optional_address_null`). |
| `docs/CREATE_ACCOUNT_BROWSER_FIX.md` | This report. |

Backend authentication logic, password hashing (Argon2id), JWT handling, and server-side validation rules were **not** weakened or bypassed.

---

## 3. Summary of Fixes Implemented

1. **Brave Autofill Popup Mitigation (Create Account only):**
   - Disabled browser autofill heuristics on the signup `<form>` and signup fields (`full_name`, `email`, `password`, `city`, `default_budget`, `delivery_address`), including removing `autoComplete="address-level2"` from `<select id="auth-city">` and adding password-manager popup ignore flags (`data-lpignore="true"`, `data-1p-ignore="true"`, `data-bwignore="true"`, `data-form-type="other"`).
   - Login mode continues to support `autoComplete="email"` and `autoComplete="current-password"`.
2. **Password Visibility Toggle:**
   - Added accessible `Eye` / `EyeOff` button (`aria-label`, `aria-pressed`) toggling `type="password"` ↔ `type="text"`.
3. **Duplicate Submission Protection:**
   - Added synchronous `submittingRef` guard in addition to `disabled={loading}` so rapid repeated submits send only one request.
4. **Validation & Error Resilience:**
   - Client-side validation matching backend rules (non-blank full name `1..150`, valid email format, password `8..128` on signup / `1..128` on login, positive finite budget when set, address `<= 500`).
   - Friendly handling for `TypeError` network failures, `409` duplicate emails, `429` rate limits, and `422 VALIDATION_ERROR` field details.
   - Wrapped `AuthScreen` in `ErrorBoundary`.
5. **Full Reload Support:**
   - Direct navigation or full reload on `/signup`, `/register`, or `/?mode=signup` stays on Create Account and clears back to `/` once a customer authenticates.

---

## 4. Tests Executed & Results

| Check | Result |
|---|---|
| `cd frontend && npx tsc -b --noEmit && npm run build` | **PASS** (0 TS errors, Vite built in `979ms`) |
| `authValidation.ts` unit assertions (Node v26) | **PASS** (all assertions passed) |
| `cd backend && pytest tests/test_auth.py tests/test_profiles.py -v` (isolated SQLite) | **PASS** (`11 passed in 0.99s`) |
| E2E CDP suite — **Brave Browser `158.1.100.62`** (11 checks) | **PASS** (reload persistence on `/signup`, autofill attrs, login/signup switch, password toggle, blank name/invalid email/short password/negative budget blocked client-side, `409` duplicate error, network failure recovery, desktop `1280×900` & mobile `390×844` zero horizontal overflow, rapid 3× submit sent only `1` request, navigated to `/`, 0 uncaught exceptions, no crash) |
| E2E CDP suite — **Google Chrome `159.0.8154.113`** (11 checks) | **PASS** (all 11 checks passed, 0 uncaught exceptions, no crash, 1 submit call, reload persisted, desktop/mobile clean) |

---

## 5. Browser Compatibility & Remaining Limitations

- **Cannot guarantee elimination of Brave `158.1.100.62`'s internal native bug from web code alone.** Web pages cannot patch a `CHECK`/`SIGTRAP` inside `CrBrowserMain`, and macOS TCC prevents automated inspection of the user's real Brave profile (`Web Data`, saved passwords, Email Aliases state, extensions).
- **Recommended user-side mitigation if Brave still crashes on your real profile:**
  1. Update Brave (`brave://help`) to a newer release beyond `158.1.100.62`.
  2. Disable **Email Aliases / "Show 'New Alias' hint on email fields"** at `brave://settings/autofill` (or test launching Brave with `--disable-features=EmailAliases`).
  3. Clear corrupted **Autofill form data** in `brave://settings/clearBrowserData` if needed.
- **Deployment note:** This fix is committed on `release/final-submission` (not yet deployed to the live Railway frontend service — redeploy `twiggy-genie-frontend-staging` when ready to ship this fix to the public HTTPS URL).
- **Preserved untouched local files:** `frontend/.env.example` and `remediation.diff` remain excluded from Git.
