const { app, BrowserWindow, Menu, shell, ipcMain } = require('electron')
const path = require('path')
const fs = require('fs')
const os = require('os')
const { spawn, spawnSync } = require('child_process')
const http = require('http')

// ── Locate-PC over IPC (macOS) ──────────────────────────────────────
//
// Windows-only PowerShell + System.Device.Location was removed during
// the macOS port. macOS exposes Wi-Fi positioning via CoreLocation,
// but a sandboxed CLI cannot trigger the user-consent dialog without
// being inside an .app bundle with the right Info.plist. We try in
// order:
//   1. CoreLocationCLI (https://github.com/fulldecent/corelocationcli),
//      if the user has installed it via brew. Returns lat,lng,accuracy.
//   2. IP geolocation fallback chain (ipwho.is → ipapi.co →
//      freeipapi.com), same as the Windows build.
const tryCoreLocationCLI = () => {
  return new Promise((resolve) => {
    const candidates = [
      '/opt/homebrew/bin/CoreLocationCLI',
      '/usr/local/bin/CoreLocationCLI',
      'CoreLocationCLI',
    ]
    const bin = candidates.find((p) => {
      try { return p === 'CoreLocationCLI' || fs.existsSync(p) } catch { return false }
    })
    if (!bin) return resolve({ ok: false, code: 'NOT_INSTALLED' })

    let settled = false
    const finish = (payload) => { if (!settled) { settled = true; resolve(payload) } }
    let child
    try {
      // -once: print one fix and exit. -format makes parsing trivial.
      child = spawn(bin, ['-once', '-format', '%latitude,%longitude,%horizontalAccuracy'])
    } catch (e) {
      return finish({ ok: false, code: 'SPAWN_FAILED', message: e.message })
    }
    let out = ''
    child.stdout.on('data', (d) => { out += d.toString('utf8') })
    child.stderr.on('data', (d) => console.error('[locate-pc] CoreLocationCLI stderr:', d.toString('utf8')))
    child.on('error', (e) => finish({ ok: false, code: 'SPAWN_FAILED', message: e.message }))
    child.on('exit', () => {
      const line = out.trim().split('\n').pop() || ''
      const parts = line.split(',')
      if (parts.length >= 2) {
        const lat = parseFloat(parts[0])
        const lng = parseFloat(parts[1])
        const acc = parseFloat(parts[2])
        if (Number.isFinite(lat) && Number.isFinite(lng)) {
          return finish({ ok: true, lat, lng, accuracy: Number.isFinite(acc) ? acc : 100 })
        }
      }
      finish({ ok: false, code: 'NODATA', message: line.slice(0, 200) || 'no output' })
    })
    setTimeout(() => {
      try { child.kill() } catch { /* ignore */ }
      finish({ ok: false, code: 'TIMEOUT', message: 'CoreLocationCLI timed out' })
    }, 12000)
  })
}

const httpsGetJson = (url) => {
  return new Promise((resolve) => {
    const https = require('https')
    const req = https.get(url, { headers: { 'User-Agent': 'LocWarp-Electron' }, timeout: 6000 }, (res) => {
      if (res.statusCode !== 200) { res.resume(); return resolve(null) }
      let chunks = []
      res.on('data', (c) => chunks.push(c))
      res.on('end', () => {
        try { resolve(JSON.parse(Buffer.concat(chunks).toString('utf8'))) }
        catch { resolve(null) }
      })
    })
    req.on('error', () => resolve(null))
    req.on('timeout', () => { try { req.destroy() } catch {} ; resolve(null) })
  })
}

const ipFallback = async () => {
  const a = await httpsGetJson('https://ipwho.is/')
  if (a && typeof a.latitude === 'number' && typeof a.longitude === 'number') {
    return { ok: true, lat: a.latitude, lng: a.longitude, accuracy: 5000, via: 'ipwho.is' }
  }
  const b = await httpsGetJson('https://ipapi.co/json/')
  if (b && b.latitude != null && b.longitude != null) {
    const lat = parseFloat(b.latitude); const lng = parseFloat(b.longitude)
    if (Number.isFinite(lat) && Number.isFinite(lng)) {
      return { ok: true, lat, lng, accuracy: 5000, via: 'ipapi.co' }
    }
  }
  const c = await httpsGetJson('https://freeipapi.com/api/json/')
  if (c && c.latitude != null && c.longitude != null) {
    const lat = parseFloat(c.latitude); const lng = parseFloat(c.longitude)
    if (Number.isFinite(lat) && Number.isFinite(lng)) {
      return { ok: true, lat, lng, accuracy: 5000, via: 'freeipapi.com' }
    }
  }
  return null
}

ipcMain.handle('locate-pc', async () => {
  const cli = await tryCoreLocationCLI()
  if (cli.ok) return { ...cli, via: 'corelocation' }
  const ip = await ipFallback()
  if (ip) return ip
  return {
    ok: false,
    code: 'ALL_FAILED',
    message: `CoreLocationCLI: ${cli.code}${cli.message ? ' (' + cli.message + ')' : ''} | IP fallback: all 3 services unreachable. Install CoreLocationCLI via 'brew install corelocationcli' for native positioning.`,
  }
})

// ── Desktop token bridge ────────────────────────────────────────────
//
// The backend persists a 64-hex token in ~/.locwarp/desktop_token. The
// renderer fetches it via this IPC handler at bootstrap, then attaches
// it to every HTTP request and the WebSocket handshake. This blocks
// LAN attackers from reaching the device-control API while keeping the
// phone-control feature reachable (phone routes have their own PIN).
ipcMain.handle('get-desktop-token', async () => {
  const tokenFile = path.join(os.homedir(), '.locwarp', 'desktop_token')
  for (let i = 0; i < 40; i++) {
    try {
      const raw = fs.readFileSync(tokenFile, 'utf8').trim()
      if (raw && /^[0-9a-fA-F]{32,}$/.test(raw)) return { ok: true, token: raw }
    } catch (e) { /* file not yet written */ }
    await new Promise((r) => setTimeout(r, 250))
  }
  return { ok: false, code: 'TOKEN_TIMEOUT', message: 'desktop_token not found after 10s' }
})

Menu.setApplicationMenu(null)

let mainWindow
let backendProc = null

function resolveBackendExe() {
  // In a packaged build, extraResources places files under
  // process.resourcesPath (.../Contents/Resources/backend/locwarp-backend
  // on macOS). In dev we don't spawn — the developer runs `python3
  // main.py` manually.
  if (app.isPackaged) {
    return path.join(process.resourcesPath, 'backend', 'locwarp-backend')
  }
  return null
}

function startBackend() {
  const exe = resolveBackendExe()
  if (!exe) return
  console.log('[electron] spawning backend:', exe)
  try { fs.chmodSync(exe, 0o755) } catch { /* read-only fs in DMG, ignore */ }
  backendProc = spawn(exe, [], {
    cwd: path.dirname(exe),
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  backendProc.stdout.on('data', (d) => process.stdout.write(`[backend] ${d}`))
  backendProc.stderr.on('data', (d) => process.stderr.write(`[backend] ${d}`))
  backendProc.on('exit', (code) => {
    console.log('[electron] backend exited with code', code)
    backendProc = null
  })
}

function stopBackend() {
  if (!backendProc) return
  try { backendProc.kill() } catch {}
  backendProc = null
}

function waitForBackend(timeoutMs = 30000) {
  const started = Date.now()
  return new Promise((resolve, reject) => {
    const tick = () => {
      const req = http.get('http://127.0.0.1:8777/docs', (res) => {
        res.destroy()
        resolve()
      })
      req.on('error', () => {
        if (Date.now() - started > timeoutMs) return reject(new Error('backend timeout'))
        setTimeout(tick, 500)
      })
    }
    tick()
  })
}

async function createWindow() {
  // OSM tile policy requires an identifying User-Agent.
  try {
    const { session } = require('electron')
    const OSM_HOSTS = [
      'tile.openstreetmap.org',
      'a.tile.openstreetmap.org',
      'b.tile.openstreetmap.org',
      'c.tile.openstreetmap.org',
      'tile.openstreetmap.fr',
      'a.tile.openstreetmap.fr',
      'b.tile.openstreetmap.fr',
      'c.tile.openstreetmap.fr',
    ]
    session.defaultSession.webRequest.onBeforeSendHeaders((details, cb) => {
      try {
        const u = new URL(details.url)
        if (OSM_HOSTS.includes(u.hostname)) {
          details.requestHeaders['User-Agent'] =
            'LocWarp/0.3.0 (+https://github.com/keezxc1223/locwarp)'
          details.requestHeaders['Referer'] = 'https://github.com/keezxc1223/locwarp'
        }
      } catch {}
      cb({ requestHeaders: details.requestHeaders })
    })
  } catch (e) { console.error('[electron] UA hook failed:', e) }

  mainWindow = new BrowserWindow({
    width: 1280,
    height: 800,
    minWidth: 900,
    minHeight: 600,
    title: 'LocWarp',
    backgroundColor: '#0f1117',
    show: false,
    titleBarStyle: 'hiddenInset',  // macOS native traffic-light buttons inset
    trafficLightPosition: { x: 12, y: 14 },
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, 'preload.js'),
    },
  })
  mainWindow.once('ready-to-show', () => { mainWindow.show() })

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('http://') || url.startsWith('https://')) {
      shell.openExternal(url)
      return { action: 'deny' }
    }
    return { action: 'deny' }
  })

  const isDev = process.argv.includes('--dev') || !app.isPackaged
  if (isDev) {
    mainWindow.loadURL('http://localhost:5173')
  } else {
    startBackend()
    mainWindow.loadFile(path.join(__dirname, '../dist/index.html'))
  }
}

app.whenReady().then(createWindow)
app.on('window-all-closed', () => {
  stopBackend()
  if (process.platform !== 'darwin') app.quit()
})
app.on('before-quit', stopBackend)
app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow() })
