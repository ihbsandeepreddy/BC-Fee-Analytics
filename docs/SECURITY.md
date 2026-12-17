# Security review: desktop app and Windows package (1.0)

BC Fee Analytics uses the desktop app and package of Lekhāparīkṣā Loans Analytics 1.0, whose
review this is, with the BC programs. The controls below were carried over unchanged and the
same tests (`tests/test_api.py`) run here.

Scope: `bcfee.api` (the local HTTP server), `bcfee desktop` in `cli.py`, the React client
(`desktop/src/api.js`), the Electron shell (`desktop/electron/main.cjs`) and the Windows
package (`packaging/`). Reviewed December 2026 for the 1.0 release.

## What is protected, and from whom

The workspace holds the client's BC files and the review results. The app must keep them from:

1. **Web sites** open in the auditor's browser (cross-site requests, DNS rebinding).
2. **Other users of the same computer** who can reach `127.0.0.1` but not the auditor's
   files.
3. **Malformed or hostile input files** from the client.

Out of scope: malware running as the auditor's own Windows user (it can read the workspace
directly), and a stolen or unlocked computer (use BitLocker).

## Controls

| Threat | Control | Where |
|---|---|---|
| Other machines | Listens on `127.0.0.1` only | `serve` |
| DNS rebinding | `Host` must be `127.0.0.1:<port>` or `localhost:<port>` | `make_handler` |
| Cross-site requests | Every `/api/` call needs `X-Bcfee-Token`; a custom header needs a CORS preflight, which is never granted | `make_handler` |
| Other local users reading the token | Token is never in a served file; it reaches the browser in the launch address (`/?t=`), is kept in `sessionStorage` and removed from the address bar; the token file for a second launch is in the user's own `%LOCALAPPDATA%` (mode 0600 elsewhere) | `serve`, `api.js` |
| Port hijacking / a second server on the same port | Port bound with `SO_EXCLUSIVEADDRUSE` on Windows (Python's default `SO_REUSEADDR` allows a second bind there) | `LocalServer` |
| Path traversal | Engagement names validated (no `..`, no Windows device names); export downloads only under `exports/` with `.xlsx`/`.pdf` suffix; upload file names reduced to their base name | `Service.eng`, `export_file`, `upload` |
| Memory exhaustion by a request | Body limited to 1 GiB; negative or non-numeric `Content-Length` refused with 413 and the connection closed | `_body` |
| Script injection in the page | CSP `default-src 'self'`, no inline scripts, no third-party origins; `X-Frame-Options: DENY`; `nosniff` | `_static` |
| Formula injection in working papers | Client and reviewer text starting with `=` is stored as a text cell, never a formula (an `.xlsx` text cell is never evaluated, whatever it starts with); characters Excel cannot hold are removed | `reporting/workbook.py` (`_cell`) |
| Markup injection in the PDF | Client text escaped before ReportLab paragraphs | `reporting/pdf.py` |
| PII | Names, PAN, phone and account numbers tokenised with a keyed hash at load; the key is never stored (only a check value) | `bcfee.intake` |
| Electron window | `contextIsolation`, `sandbox`, no `nodeIntegration`; navigation limited to the engine's origin; only `http(s)` links handed to the system browser | `main.cjs` |
| Package integrity | Embedded interpreter must carry the Python Software Foundation's valid Authenticode signature; libraries are pinned binary wheels; no custom `.exe` | `build_windows.py` |

## Findings fixed in the Loans Analytics 1.0 review

1. **Token readable by any local user (high on shared computers).** The server wrote its
   token into `index.html`, which anyone who can connect to `127.0.0.1:<port>` can fetch;
   with it they had the full API, including file listing and loading. Fixed: the token is no
   longer served (see Controls).
2. **Second server on the same port (medium).** On Windows, Python's `HTTPServer` sets
   `SO_REUSEADDR`, which lets a second process bind a port that is in use. A second launch
   started a second engine beside the first, and any local program could do the same to
   intercept the browser's requests. Fixed with an exclusive bind; a second launch now
   reopens the running app.
3. **`--port 0` refused every request (functional).** The `Host` check compared against port
   0 instead of the port the system picked, so the Electron shell could not work. Fixed.
4. **Electron passed any URL to `shell.openExternal` (low).** Now only `http(s)` links.
5. **Engagement names that Windows maps to devices (low).** `CON`, `NUL`, `COM1` and names
   ending in `.` are refused.

Fixed earlier in the 1.0 work (and, for BC Fee Analytics, in this port): formula injection and control characters in Excel exports,
markup in PDF text, unused Google Fonts origins removed from the CSP, malformed or oversized
uploads.

## Residual risks and advice

- **The launch address holds the token** while the browser shows it, and it is printed in
  the app's own console window. Both belong to the auditor's session. The browser history
  keeps the first address of each run; the token is useless once that run ends.
- **Same-user malware** can read the workspace and the token file. Keep Windows updated and
  do not run the app from a shared Windows account.
- **No TLS on localhost.** Traffic never leaves the computer; another user cannot sniff
  loopback traffic on Windows without administrator rights.
- **`electron.exe` is unsigned**, so Smart App Control blocks it; the package uses the
  browser instead. Signing it would need a code-signing certificate.
- **Workspace location.** If the workspace is put on a shared or synced folder, its access
  control is that folder's. The user guide says to avoid this.
