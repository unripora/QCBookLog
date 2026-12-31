// 用 Electron 打开 Epic 官网登录页；登录后 Epic 会跳到 /id/api/redirect 返回 JSON（含 authorizationCode）。
// 本脚本读取该 JSON 并保存到 scripts/epic-galaxy-probe/.local/epic-auth.json（已 gitignore）。
//
// 运行（仓库根目录）：
//   .\node_modules\.bin\electron.cmd scripts/epic-galaxy-probe/electron-capture

const { app, BrowserWindow, session } = require('electron')
const fs = require('fs')
const path = require('path')

const OUT_DIR = path.resolve(__dirname, '..', '.local')
const AUTH_FILE = path.join(OUT_DIR, 'epic-auth.json')
const COOKIE_FILE = path.join(OUT_DIR, 'epic-cookies.json')

const LAUNCHER_CLIENT_ID = '34a02cf8f4414e29b15921876da36f9a'
const REDIRECT_TARGET = `https://www.epicgames.com/id/api/redirect?clientId=${LAUNCHER_CLIENT_ID}&responseType=code`
const LOGIN_URL = `https://www.epicgames.com/id/login?redirectUrl=${encodeURIComponent(REDIRECT_TARGET)}`

let captured = false

async function collectEpicCookies() {
  const all = await session.defaultSession.cookies.get({})
  return all.filter((cookie) => {
    const domain = String(cookie.domain || '').replace(/^\./, '')
    return domain === 'epicgames.com' || domain.endsWith('.epicgames.com')
  })
}

async function tryCapture(win) {
  if (captured || !win || win.isDestroyed()) return
  const currentUrl = win.webContents.getURL()
  if (!currentUrl.includes('/id/api/redirect')) return

  let pageText = ''
  try {
    pageText = await win.webContents.executeJavaScript('document.body ? document.body.innerText : ""')
  } catch (error) {
    console.error('[capture] 读取页面内容失败：', error.message)
    return
  }

  let payload = null
  try {
    payload = JSON.parse(pageText)
  } catch {
    return
  }

  const authCode = payload && (payload.authorizationCode || payload.exchangeCode)
  if (!authCode) {
    console.log('[capture] 已到 redirect 页，但未返回授权码：', pageText.slice(0, 200))
    return
  }

  captured = true
  const cookies = await collectEpicCookies()
  fs.mkdirSync(OUT_DIR, { recursive: true })
  fs.writeFileSync(
    AUTH_FILE,
    JSON.stringify({ capturedAt: new Date().toISOString(), url: currentUrl, auth: payload }, null, 2),
    'utf8'
  )
  fs.writeFileSync(COOKIE_FILE, JSON.stringify({ capturedAt: new Date().toISOString(), url: currentUrl, cookies }, null, 2), 'utf8')
  console.log('[capture] 已获取授权码，authorizationCode 长度 =', String(payload.authorizationCode || '').length,
    '，exchangeCode 长度 =', String(payload.exchangeCode || '').length)
  console.log('[capture] 已写入：', AUTH_FILE)
  if (!win.isDestroyed()) win.setTitle('登录成功，授权码已保存')
  setTimeout(() => app.quit(), 1000)
}

app.whenReady().then(async () => {
  const win = new BrowserWindow({
    width: 1040,
    height: 820,
    title: 'Epic 官网登录（登录成功后自动获取授权码）',
    webPreferences: { nodeIntegration: false, contextIsolation: true }
  })
  if (win.removeMenu) win.removeMenu()

  try {
    await win.loadURL(LOGIN_URL)
  } catch (error) {
    console.error('[capture] 打开登录页失败：', error.message)
  }

  const timer = setInterval(() => {
    tryCapture(win).catch((error) => console.error('[capture] 检查页面失败：', error.message))
  }, 1000)

  win.on('closed', () => {
    clearInterval(timer)
    app.quit()
  })
})

app.on('window-all-closed', () => {
  app.quit()
})
