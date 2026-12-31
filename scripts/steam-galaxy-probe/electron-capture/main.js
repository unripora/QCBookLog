// 用 Electron 打开 Steam 官网登录页；登录成功后读取 Cookie 并保存到本地文件。
// 运行（仓库根目录）：
//   .\node_modules\.bin\electron.cmd scripts/steam-galaxy-probe/electron-capture
//
// 说明：仅本地实验，Cookie 保存在 scripts/steam-galaxy-probe/.local/steam-cookies.json（已被 .gitignore 忽略）

const { app, BrowserWindow, session } = require('electron')
const fs = require('fs')
const path = require('path')

const OUT_DIR = path.resolve(__dirname, '..', '.local')
const OUT_FILE = path.join(OUT_DIR, 'steam-cookies.json')
const LOGIN_URL = 'https://store.steampowered.com/login/'
const TARGET_DOMAINS = ['steampowered.com', 'steamcommunity.com']

let captured = false

function domainMatches(cookieDomain, suffix) {
  const domain = String(cookieDomain || '').replace(/^\./, '')
  return domain === suffix || domain.endsWith('.' + suffix)
}

async function collectCookies() {
  const all = await session.defaultSession.cookies.get({})
  return all.filter((cookie) => TARGET_DOMAINS.some((domain) => domainMatches(cookie.domain, domain)))
}

function parseSteamId(cookieValue) {
  if (!cookieValue) return ''
  const decoded = decodeURIComponent(cookieValue)
  const separatorIndex = decoded.indexOf('||')
  return separatorIndex > 0 ? decoded.slice(0, separatorIndex) : ''
}

async function tryCapture(win) {
  if (captured) return
  const cookies = await collectCookies()
  const loginCookie = cookies.find((cookie) => cookie.name === 'steamLoginSecure' && cookie.value && cookie.value.length > 10)
  if (!loginCookie) return

  captured = true
  const steamId = parseSteamId(loginCookie.value)
  fs.mkdirSync(OUT_DIR, { recursive: true })
  fs.writeFileSync(
    OUT_FILE,
    JSON.stringify({ capturedAt: new Date().toISOString(), steamId, cookies }, null, 2),
    'utf8'
  )
  console.log('[capture] 登录成功，SteamID =', steamId || '(未解析到)')
  console.log('[capture] Cookie 数量 =', cookies.length)
  console.log('[capture] Cookie 名称 =', [...new Set(cookies.map((cookie) => cookie.name))].join(', '))
  console.log('[capture] 已写入：', OUT_FILE)
  if (win && !win.isDestroyed()) {
    win.setTitle('登录成功，Cookie 已保存')
  }
  setTimeout(() => app.quit(), 1500)
}

app.whenReady().then(async () => {
  const win = new BrowserWindow({
    width: 1040,
    height: 820,
    title: 'Steam 官网登录（登录成功后自动抓取 Cookie）',
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true
    }
  })
  if (win.removeMenu) win.removeMenu()

  try {
    await win.loadURL(LOGIN_URL)
  } catch (error) {
    console.error('[capture] 打开登录页失败：', error.message)
  }

  const timer = setInterval(() => {
    tryCapture(win).catch((error) => console.error('[capture] 检查 Cookie 失败：', error.message))
  }, 2000)

  win.on('closed', () => {
    clearInterval(timer)
    app.quit()
  })
})

app.on('window-all-closed', () => {
  app.quit()
})
