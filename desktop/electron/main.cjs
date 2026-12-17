// Electron shell. It starts the local engine (python -m bcfee desktop) and shows the page
// the engine serves; everything stays on this computer. BCFEE_PYTHON picks the interpreter
// (default: the repository's .venv, else python / python3 on PATH).
const { app, BrowserWindow, dialog, shell } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const repo = path.join(__dirname, "..", "..");
let engine = null;

function pythonPath() {
  if (process.env.BCFEE_PYTHON) return process.env.BCFEE_PYTHON;
  const venv = process.platform === "win32" ? path.join(repo, ".venv", "Scripts", "python.exe") : path.join(repo, ".venv", "bin", "python");
  if (fs.existsSync(venv)) return venv;
  return process.platform === "win32" ? "python" : "python3";
}

function startEngine() {
  return new Promise((resolve, reject) => {
    engine = spawn(pythonPath(), ["-m", "bcfee", "desktop", "--port", "0", "--no-browser"], { cwd: repo, windowsHide: true });
    let out = "";
    const timer = setTimeout(() => reject(new Error("The engine did not start within 60 seconds.\n" + out)), 60000);
    const onData = (buf) => {
      out += buf.toString();
      const m = out.match(/http:\/\/127\.0\.0\.1:\d+\/\?t=[\w-]+/); // the address with its token
      if (m) { clearTimeout(timer); resolve(m[0]); }
    };
    engine.stdout.on("data", onData);
    engine.stderr.on("data", onData);
    engine.on("error", (err) => { clearTimeout(timer); reject(err); });
    engine.on("exit", (code) => { clearTimeout(timer); reject(new Error(`The engine stopped (exit ${code}).\n${out}`)); });
  });
}

// CI only (BCFEE_ELECTRON_SMOKE=1): once the page has loaded, check that it can call the
// engine and logged no script errors, print the result and exit 0 or 1.
function smokeTest(win) {
  const errors = [];
  win.webContents.on("console-message", (e, level, message) => {
    const lv = e.level ?? level; // Electron 35+ passes the details on the event
    if (lv === "error" || lv === 3) errors.push(e.message ?? message);
  });
  win.webContents.once("did-finish-load", () => setTimeout(async () => {
    let status = "no answer";
    try {
      status = await win.webContents.executeJavaScript(`(async () => {
        const t = sessionStorage.getItem("bcfee-token");
        const r = await fetch("/api/state", { headers: { "X-Bcfee-Token": t } });
        return r.status + " " + document.title;
      })()`);
    } catch (err) { status = String(err); }
    const ok = String(status).startsWith("200 ") && errors.length === 0;
    console.log(`electron smoke: ${ok ? "OK" : "FAILED"} (${status}; ${errors.length} script errors)`);
    for (const m of errors) console.log("  " + m);
    if (engine) engine.kill();
    app.exit(ok ? 0 : 1);
  }, 3000));
}

async function createWindow() {
  const win = new BrowserWindow({
    width: 1440, height: 920, minWidth: 1100, minHeight: 700, backgroundColor: "#0f1117",
    icon: path.join(__dirname, "..", "public", process.platform === "win32" ? "bcfee.ico" : "bcfee.png"),
    title: "Lekhāparīkṣā · BC Fee Analytics",
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  // Links that leave the app open in the default browser, never inside the app window.
  // Only web links are handed on: never file: or other schemes that can start programs.
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
    return { action: "deny" };
  });
  let origin = null; // the engine's own address: the window never navigates anywhere else
  win.webContents.on("will-navigate", (e, url) => { if (!origin || !url.startsWith(origin)) e.preventDefault(); });
  if (process.env.BCFEE_ELECTRON_SMOKE) smokeTest(win);
  try {
    const url = await startEngine();
    origin = new URL(url).origin + "/";
    win.loadURL(url);
  } catch (err) {
    dialog.showErrorBox("BC Fee Analytics could not start", String(err.message || err) + "\n\nCheck that the Python package is installed: pip install -e \".[desktop,pdf]\"");
    app.quit();
  }
}

if (!app.requestSingleInstanceLock()) app.quit();
else {
  if (process.platform === "win32") app.setAppUserModelId("LekhaparikhsaBCFee"); // taskbar uses our icon
  app.whenReady().then(createWindow);
  app.on("window-all-closed", () => app.quit());
  app.on("quit", () => { if (engine) engine.kill(); });
}
