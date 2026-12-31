# 游戏数据源抓取工具（Steam / Epic）与界面原型

> 个人学习与本地实验用途。所有抓取均在本机执行，凭据只保存在本地 `.local/`（已被 `.gitignore` 忽略，不会入库）。

## 1. 目标

为 Savor Hub 接入游戏数据源，验证以下数据能否稳定获取：

- 用户层：游戏库、游玩时长、成就（含 DLC 集合）、入库时间
- 元数据层：评分、发售日、价格、封面、简介
- 账号信息：昵称、头像、等级、注册年限、在线状态

当前以独立脚本 + 原型页面完成可行性验证，后续再按 hub 的 `library-source` 插件契约插件化。

## 2. 目录总览

| 目录 | 作用 | 入口 |
|------|------|------|
| `scripts/game-data-probe/` | Node 零依赖探查页：Steam Web API + appdetails + IGDB | `node scripts/game-data-probe/server.js`（8787） |
| `scripts/steam-galaxy-probe/` | 基于 Galaxy Steam 集成（CM 协议）的登录 / 取数探针 | `web_probe.py`（8788）、`probe.py`（CLI）、`electron-capture/` |
| `scripts/epic-galaxy-probe/` | Epic 官网登录 + 新接口抓取探针 | `electron-capture/`（登录取授权码）→ `epic_probe.py` |
| `scripts/game-hub-ui/` | 小黑盒风格界面原型（我的游戏 / 平台详情） | `python -m http.server 8790 --directory scripts/game-hub-ui` |

## 3. 代码来源与改造说明

### 3.1 Steam（`scripts/steam-galaxy-probe/`）

- **上游来源**：<https://github.com/FriendsOfGalaxy/galaxy-integration-steam>（本地克隆到 `extenal/galaxy-integration-steam`，**未提交**）
- **许可**：仓库未声明 LICENSE（GitHub `license: null`）→ 仅本地运行研究，**未复制其源码进仓库**。仓库内的 `probe.py` / `web_probe.py` 是原创薄封装，通过 PyPI 包 `galaxy.plugin.api==0.69` 直接实例化上游的 `SteamNetworkBackend`。
- **改造 / 适配**：
  1. 绕过 GOG 的 `create_and_run_plugin` / `Plugin` IPC，直接调用 `SteamNetworkBackend` 的 `authenticate` → `pass_login_credentials` → `get_owned_games` → `prepare_game_times_context` / `get_game_time` → `prepare_achievements_context` / `get_unlocked_achievements`
  2. 依赖升级：`websockets 8.1 → 12.0`（Python 3.13 下报 `Lock.__init__() got an unexpected keyword argument 'loop'`）
  3. CM 节点预检：给 `SteamHttpClient.get_servers` 打补丁（去重 + TCP 可达性检查），规避部分 CM 节点被本网络屏蔽导致每个 5 秒超时
  4. 登录页面 Web 化：把 Galaxy 的 `NextStep`（`custom_login/index.html` + `end_uri` 回调）映射成网页表单（`/api/login`、`/api/step`），复用上游 `pass_login_credentials`
  5. 凭据持久化：`store_credentials` 得到的密文写入 `.local/steam-credentials.json`，下次启动用 `refresh_token` 自动登录；失败自动回退手动登录
  6. 补充能力：库外游玩记录（`Player.ClientGetLastPlayedTimes#1` 返回所有玩过的 app，不限库内）、AppID→游戏名解析（`store.steampowered.com/api/appdetails`，带缓存）
  7. 账号信息（`scripts/game-hub-ui/fetch_accounts.py`）：公开资料 XML（昵称/头像/在线状态/注册时间）+ 资料页 HTML（`friendPlayerLevelNum` 等级）

### 3.2 Epic（`scripts/epic-galaxy-probe/`）

- **上游来源**：<https://github.com/FriendsOfGalaxy/galaxy-integration-epic>（**MIT License**，克隆到 `extenal/galaxy-integration-epic`，未提交）
- **改造原因**：原集成（2019 年代码）的接口已大面积失效：
  - `POST /id/api/exchange/generate` → 404
  - `graphql.epicgames.com/graphql`（拉库 `libraryItems` / 拉时长）→ 404 Gone
- **改造方案**（`epic_probe.py` 重写抓取层，沿用原流程语义）：
  1. **登录**：Electron 打开 `https://www.epicgames.com/id/login?redirectUrl=https%3A%2F%2Fwww.epicgames.com%2Fid%2Fapi%2Fredirect%3FclientId%3D34a02cf8f4414e29b15921876da36f9a%26responseType%3Dcode`；登录后 `/id/api/redirect` 返回 JSON（含 `authorizationCode`），保存在 `.local/epic-auth.json`
  2. **token**：`oauth/token`（`grant_type=authorization_code`, `token_type=eg1`）→ access / refresh；后续用 `refresh_token` 刷新
  3. **游戏库**：`library-service.live.use1a.on.epicgames.com/library/api/public/items?includeMetadata=true`（分页 cursor；含 `acquisitionDate` 入库时间）
  4. **标题 / 分类 / 封面**：`catalog-public-service-prod06.ol.epicgames.com/catalog/api/shared/namespace/{ns}/bulk/items`（`id=` 可重复，按 namespace 分组、10 线程并发；封面取 `keyImages` 的 `DieselGameBox` 等横图）
  5. **游玩时长**：`launcher.store.epicgames.com/graphql` 的 `PlaytimeTracking.total(accountId)`（按 `appName` 与库记录关联）
  6. **成就**（原集成未实现，本次探出）：`store.epicgames.com/graphql` 的 `PlayerAchievement` / `Achievement` 服务
     - `playerAchievementGameRecords(epicAccountId, includeAchievements:false)` → 有成就记录的游戏
     - `productAchievementsRecordBySandbox(sandboxId, locale)` → 成就定义与总数
     - `playerAchievementGameRecordsBySandbox(epicAccountId, sandboxId)` → 解锁状态与 `unlockDate`
  7. **账号信息**：`account-public-service /account/api/public/account/{accountId}`（`displayName` / `country` / `lastLogin`）；Epic 无公开等级与头像接口 → 前端首字母头像兜底

### 3.3 元数据探查（`scripts/game-data-probe/`，全部自写）

- `server.js`：零依赖 Node HTTP 服务，代理 Steam Web API（`GetPlayerSummaries`、`ResolveVanityURL`、`GetOwnedGames`、`GetPlayerAchievements`、`GetSchemaForGame`、`GetGlobalAchievementPercentagesForApp`、`appdetails` 免 Key）+ IGDB v4（Twitch `client_credentials` → Apicalypse 查询评分/发售日/封面/简介）
- `public/index.html`：简陋测试页

### 3.4 界面原型与素材来源（`scripts/game-hub-ui/`）

- 结构与配色参考小黑盒 APK 反编译产物（仅本地学习）：
  - 布局：`res/layout/view_game_time_achieve_item.xml`、`item_my_game_title.xml`、`item_game.xml`、`fragment_games_library.xml` 等
  - 颜色：`colors.xml` 的 `color_value_gray_10 / 800 / 900 / 1000 / 1060`（深色模式）
- 直接复用的 APK 素材（仅本地原型演示，不再分发）：
  - 完美成就奖章：`game_prefect_achievement_26x26.png`
  - 平台图标：`common_platform_steam_filled.png`、`common_platform_epic.png`、`common_platform_xbox.png`、`common_platform_ps.png`、`common_platform_switch.png`
- 游戏封面：Steam 官方 CDN `header.jpg`（失败时用 `appdetails` 的 `header_image` 兜底），Epic `catalog keyImages`；全部由 `fetch_covers.py` 下载到 `assets/covers/`（**未提交**，可重新生成）
- 原型页面 HTML/CSS/JS 为自写；页面数据为本次实测示例快照（`assets/covers.js`、`assets/account.js` 由脚本生成）

## 4. 能力矩阵（实测数据）

| 数据 | Steam | Epic |
|------|-------|------|
| 游戏库 | ✅ 98 个 | ✅ 503 个 |
| 游玩时长 | ✅ 共 1557.8h（含库外 46 条记录） | ✅ 共 304.3h（27 条） |
| 成就 | ✅ 有（示例 Terraria 75/115） | ✅ 12 个游戏有记录（共解锁 211） |
| 入库时间 | ❌ 平台无 API（需 hub 自维护 `first_seen_at`） | ✅ `acquisitionDate` |
| 账号名 / 头像 / 等级 | ✅ 归鸟 / 头像 / 等级 7 / 注册 8.0 年 | ✅ ripora；❌ 无公开等级与头像 |
| 封面 | ✅ 官方 CDN | ✅ catalog `keyImages` |

## 5. 运行方式

### 5.1 Steam 探针（需独立 Python venv）

```powershell
python -m venv C:\Users\<you>\galaxy-steam-probe-venv
C:\Users\<you>\galaxy-steam-probe-venv\Scripts\python.exe -m pip install galaxy.plugin.api==0.69 `
  protobuf==3.20.3 vdf==3.4 websockets==12.0 dataclasses-json==0.6.7 rsa==4.9 cryptography==45.0.7

# 网页登录/取数（建议先克隆上游到 extenal/galaxy-integration-steam）
C:\Users\<you>\galaxy-steam-probe-venv\Scripts\python.exe scripts/steam-galaxy-probe/web_probe.py
# 打开 http://127.0.0.1:8788
```

> 说明：`probe.py` / `web_probe.py` 默认从 `extenal/galaxy-integration-steam/src` 加载上游代码；该目录不提交，需自行 `git clone --depth 1 https://github.com/FriendsOfGalaxy/galaxy-integration-steam extenal/galaxy-integration-steam`。

### 5.2 Epic 探针（系统 Python 即可）

```powershell
# 1) 官网登录取授权码（Electron 已在项目依赖中）
.\node_modules\.bin\electron.cmd scripts\epic-galaxy-probe\electron-capture
# 2) 换 token 并拉取库 / 时长 / 成就
python scripts/epic-galaxy-probe/epic_probe.py
```

### 5.3 原型页面

```powershell
# 生成封面（Steam 30 + Epic 20，限速 + 重试 + 本地缓存）与账号信息
python scripts/game-hub-ui/fetch_covers.py
python scripts/game-hub-ui/fetch_accounts.py
# 预览
python -m http.server 8790 --directory scripts/game-hub-ui
# 打开 http://127.0.0.1:8790
```

## 6. 安全与合规

- `.local/`（Cookie、授权码、refresh_token、Steam 凭据密文）已被各目录 `.gitignore` 忽略，**绝不入库**
- Steam 密码只用于当次请求，不写日志、不落盘；`.local` 仅本机保存
- 上游许可：**Steam 集成无 LICENSE（仅本地运行研究，不复制源码）**；**Epic 集成 MIT**
- 小黑盒 APK 素材仅作本地学习原型，不用于再分发或商用
- 所有接口均属非官方 / 非公开渠道（Steam CM 协议、Epic 私有 GraphQL），存在 ToS 与账号风控风险，仅个人账号本地低频使用
- 抓取脚本内置限速、随机抖动、失败重试、幂等跳过与本地缓存

## 7. 已知限制

- Steam 入库时间无 API（hub 自维护 `first_seen_at`）；Epic 有 `acquisitionDate`
- Epic 成就仅部分游戏有记录（12 款）；Epic 无公开账号等级 / 头像
- Steam 集成需要登录凭据（账号密码 / 手机确认或令牌码）；Epic 需要官网登录拿授权码
- Epic 库拉取需遍历各 namespace 查 catalog（并发 10 线程，约 30~60 秒）；已做本地缓存（`assets/covers`、`.local/epic-library-cache.json`）
- 原型页面为示例数据快照，尚未接入实时数据源
