# Lekhāparīkṣā · BC Fee Analytics desktop (React)

The BC fee audit in the Loans Analytics desktop design: Overview plus the eleven steps
(Start, Load data, Column mapping, Data readiness, Find records, Analytics settings, Run
tests, Exceptions, BC fee and portfolio, Review and sign-off, Outputs) and two tools (SQL
workbench, System monitor). Every screen shows the engagement's real data from the local Python engine
(`python -m bcfee desktop`, module `bcfee.api`); nothing leaves the computer.

## Use it

```bash
cd desktop
npm install
npm run build            # once, and after pulling changes to desktop/
cd ..
python -m bcfee desktop  # opens http://127.0.0.1:8512/?t=<token for this run> in your browser
```

On Windows, double-click `start-bcfee-desktop.bat` in the repository folder: it builds the
screens the first time and starts the engine with `.venv\Scripts\python.exe` (works with
Smart App Control).

Electron window instead of a browser tab: `npm start` (builds, then starts the engine with
the repository's `.venv` Python, or `BCFEE_PYTHON`). `electron.exe` is not signed, so
Windows Smart App Control blocks it; where it is on, use the browser (the Windows package
does). CI checks the Electron window with `BCFEE_ELECTRON_SMOKE=1 npx electron .`, which
loads the app, calls the engine, and exits 0 only if that worked with no script errors.

## Develop

```bash
python -m bcfee desktop --no-browser --token dev     # engine on :8512
VITE_BCFEE_TOKEN=dev npm run dev                    # Vite proxies /api to the engine
```

The API calls are in `src/api.js` and documented in `docs/INTERFACES.md` (section 5c).
