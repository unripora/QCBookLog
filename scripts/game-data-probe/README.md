# 游戏数据源探查页（Node，零依赖）

用于验证「凭据 → 取数 → 归一化」链路的最小本地服务 + 测试页，全部自写。

## 启动

```powershell
node scripts/game-data-probe/server.js
# 打开 http://127.0.0.1:8787
```

## 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查 |
| GET | `/api/steam/summary?key=&steamid=` | 账号校验（`GetPlayerSummaries`） |
| GET | `/api/steam/resolve?key=&vanity=` | 自定义网址解析 SteamID |
| GET | `/api/steam/library?key=&steamid=` | 游戏库 + 时长（`GetOwnedGames`） |
| GET | `/api/steam/achievements?key=&steamid=&appid=` | 玩家成就 + 定义 + 全球解锁率 |
| GET | `/api/steam/appdetails?appid=` | 价格/发售日/封面/简介（免 Key） |
| POST | `/api/igdb/search` | IGDB 评分/发售日/封面/简介（Twitch client_credentials） |

## 凭据

- Steam Web API Key（<https://steamcommunity.com/dev/apikey>）
- Twitch Client ID / Secret（IGDB）
- 只保存在浏览器 `localStorage`，不上传

更多背景与数据源改造说明见 [../GAME_DATA_SOURCES.md](../GAME_DATA_SOURCES.md)。
