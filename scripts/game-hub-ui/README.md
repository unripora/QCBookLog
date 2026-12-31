# 游戏库界面原型（小黑盒风格）

手机竖屏（430px 列）原型，含两个页面：

- **我的游戏**：平台图标行（Steam/Epic/Switch/PSN/Xbox）、账号资料、统计、好友头像、横向封面条、Tab（心愿单/拥有游戏/完美通关/我的评分）、筛选（搜索 / 总时长 / 两周内 / 成就）、游戏列表（封面、「不在库中」角标、彩色时长条、成就进度与完美达成奖章）
- **平台详情**：顶部可切换 Steam / Epic；资料头部、统计面板、Steam 好友、我的游戏列表（无年报 banner）；「我的游戏」资料行的 **›** 进入，**‹** 返回

## 预览

```powershell
# 1) 抓封面 & 账号信息（可选；不跑则用占位符）
python scripts/game-hub-ui/fetch_covers.py
python scripts/game-hub-ui/fetch_accounts.py

# 2) 启动静态服务
python -m http.server 8790 --directory scripts/game-hub-ui
# 打开 http://127.0.0.1:8790
```

## 脚本

| 文件 | 说明 |
|------|------|
| `fetch_covers.py` | 抓取 Steam（官方 CDN，`appdetails` 兜底）与 Epic（`catalog keyImages`）封面到 `assets/covers/`，限速 + 重试 + 幂等，生成 `assets/covers.js` |
| `fetch_accounts.py` | 抓取账号信息：Steam（昵称/头像/等级/在线状态/注册年限）、Epic（displayName/country/lastLogin），生成 `assets/account.js` |

## 素材与数据来源

- 界面布局与配色参考小黑盒 APK 反编译资源（`view_game_time_achieve_item.xml`、`item_my_game_title.xml`、`colors.xml` 等）
- 奖章 `assets/game_prefect_achievement_26x26.png`、平台图标 `assets/platform/*.png` 来自小黑盒 APK（仅本地学习演示，不再分发）
- 封面图片 `assets/covers/` 已加入 `.gitignore`（体积大，可用脚本重建）
- 页面数据为实测示例快照（Steam 98 库 / Epic 503 库 / 库外 46 条 / 成就等）

详见 [../GAME_DATA_SOURCES.md](../GAME_DATA_SOURCES.md)。
