# Steam 探针（基于 Galaxy 集成，本地实验）

## 代码来源

- 上游：<https://github.com/FriendsOfGalaxy/galaxy-integration-steam>（克隆到 `extenal/galaxy-integration-steam`，**未提交**）
- 该仓库**未声明 LICENSE** → 仅本地运行研究，未复制其源码入本仓库
- 本目录的 `probe.py` / `web_probe.py` 是原创薄封装：通过 PyPI 包 `galaxy.plugin.api==0.69` 直接调用上游 `SteamNetworkBackend`

## 改造与适配

1. 绕过 GOG `create_and_run_plugin` / `Plugin` IPC，直接驱动 `SteamNetworkBackend`
2. `websockets 8.1 → 12.0`（Python 3.13 兼容）
3. `SteamHttpClient.get_servers` 打补丁：CM 节点去重 + TCP 可达性预检
4. 把 Galaxy 的 `NextStep` 登录页映射成网页表单（`web_probe.py`）
5. 凭据加密持久化（`.local/steam-credentials.json`，重启自动用 refresh_token 登录）
6. 补全：库外游玩记录（`ClientGetLastPlayedTimes`）、AppID→名称解析（`appdetails` + 缓存）

详细说明见 [../GAME_DATA_SOURCES.md](../GAME_DATA_SOURCES.md) §3.1。

## 依赖（Python 3.13 venv）

```powershell
pip install galaxy.plugin.api==0.69 protobuf==3.20.3 vdf==3.4 websockets==12.0 dataclasses-json==0.6.7 rsa==4.9 cryptography==45.0.7
```

## 运行

```powershell
# 网页方式（推荐）：http://127.0.0.1:8788
<venv>\python.exe scripts/steam-galaxy-probe/web_probe.py

# CLI 方式
<venv>\python.exe scripts/steam-galaxy-probe/probe.py --username <Steam 账号>
```

- 需要上游源码：`git clone --depth 1 https://github.com/FriendsOfGalaxy/galaxy-integration-steam extenal/galaxy-integration-steam`
- `.local/`（凭据密文、Cookie）已被本目录 `.gitignore` 忽略；密码仅当次请求使用，不落盘、不写日志
- 非官方渠道（Steam 客户端 CM 协议），有 ToS 与风控风险，仅个人账号本机使用
