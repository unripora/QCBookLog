# Epic 探针（新版授权码流程 + 新接口）

## 代码来源

- 上游参考：<https://github.com/FriendsOfGalaxy/galaxy-integration-epic>（**MIT License**，克隆到 `extenal/galaxy-integration-epic`，未提交）
- 原集成（2019 年代码）的接口已失效，抓取层由 `epic_probe.py` 重写（沿用原流程语义）：
  - `POST /id/api/exchange/generate` → 404
  - `graphql.epicgames.com/graphql` → 404 Gone

改造详情见 [../GAME_DATA_SOURCES.md](../GAME_DATA_SOURCES.md) §3.2。

## 现行接口

| 步骤 | 接口 |
|------|------|
| 登录 | Electron 打开 `https://www.epicgames.com/id/login?redirectUrl=. . . /id/api/redirect?clientId=...&responseType=code` → 读取 `authorizationCode` |
| token | `oauth/token`（`grant_type=authorization_code`，之后用 `refresh_token`） |
| 游戏库 | `library-service.live.use1a.on.epicgames.com/library/api/public/items?includeMetadata=true`（含 `acquisitionDate` 入库时间） |
| 标题/封面 | `catalog-public-service-prod06.../namespace/{ns}/bulk/items`（`keyImages`） |
| 时长 | `launcher.store.epicgames.com/graphql` → `PlaytimeTracking`（按 `appName` 关联） |
| 成就 | `store.epicgames.com/graphql` → `PlayerAchievement` / `Achievement` |

## 运行

```powershell
# 1) 官网登录取授权码（使用项目 node_modules 里的 Electron）
.\node_modules\.bin\electron.cmd scripts\epic-galaxy-probe\electron-capture

# 2) 换 token 并拉取库 / 时长 / 成就
python scripts/epic-galaxy-probe/epic_probe.py
```

- `.local/`（`epic-auth.json`、`epic-credentials.json`、`epic-cookies.json`）已被本目录 `.gitignore` 忽略
- Epic 无公开账号等级 / 头像接口；成就仅部分游戏有记录
- 非官方接口，存在 ToS 与风控风险，仅个人账号本机低频使用
