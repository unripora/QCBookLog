"""读取 Electron 官网登录捕获的 Cookie，测试能用它拿到哪些 Steam 数据。

用法（用 venv 的 python 或系统 python 均可，无第三方依赖）：
  python scripts/steam-galaxy-probe/cookie_probe.py

测试项：
  1) dynamicstore/userdata：用 Cookie 拿拥有的 AppID 列表
  2) access_token（取自 steamLoginSecure Cookie 的 JWT）：调 IPlayerService 拿库/时长
  3) access_token 调 GetPlayerSummaries：确认账号身份
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

COOKIE_FILE = Path(__file__).resolve().parent / ".local" / "steam-cookies.json"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def request_json(url, headers=None, timeout=30):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "application/json, text/plain, */*",
            **(headers or {}),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        status = error.code
        body = error.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    return status, body, data


def cookie_header_for(cookies, host):
    parts = []
    for cookie in cookies:
        domain = str(cookie.get("domain", "")).lstrip(".")
        if not domain or host == domain or host.endswith("." + domain):
            parts.append(f"{cookie['name']}={cookie['value']}")
    return "; ".join(parts)


def extract_access_token(cookies):
    for cookie in cookies:
        if cookie.get("name") == "steamLoginSecure":
            value = urllib.parse.unquote(str(cookie.get("value", "")))
            if "||" in value:
                steam_id, token = value.split("||", 1)
                return token, steam_id
    return "", ""


def main():
    if not COOKIE_FILE.exists():
        print("未找到 Cookie 文件：", COOKIE_FILE)
        print("请先运行：.\\node_modules\\.bin\\electron.cmd scripts/steam-galaxy-probe/electron-capture")
        return

    payload = json.loads(COOKIE_FILE.read_text(encoding="utf-8"))
    cookies = payload.get("cookies", [])
    token, cookie_steam_id = extract_access_token(cookies)
    steam_id = payload.get("steamId") or cookie_steam_id

    print("Cookie 文件：", COOKIE_FILE)
    print("SteamID：", steam_id or "(未解析到)")
    print("Cookie 数量：", len(cookies))
    print("Cookie 名称：", ", ".join(sorted({cookie["name"] for cookie in cookies})))
    print("access_token 长度：", len(token))
    print("-" * 60)

    # 1) dynamicstore：Cookie 方式拿拥有的 AppID
    headers = {"Cookie": cookie_header_for(cookies, "store.steampowered.com")}
    status, body, data = request_json(
        f"https://store.steampowered.com/dynamicstore/userdata/?id={steam_id}", headers
    )
    owned_apps = []
    if isinstance(data, dict):
        owned = data.get("rgOwnedApps")
        if isinstance(owned, list):
            owned_apps = owned
    print(f"[1] dynamicstore/userdata HTTP {status}，拥有 AppID 数量：{len(owned_apps)}")
    if not owned_apps:
        print("    响应片段：", body[:200].replace("\n", " "))

    # 2) access_token 调 IPlayerService
    games = []
    if token and steam_id:
        url = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/?" + urllib.parse.urlencode(
            {
                "access_token": token,
                "steamid": steam_id,
                "include_appinfo": 1,
                "include_played_free_games": 1,
                "format": "json",
            }
        )
        status, body, data = request_json(url)
        response = (data or {}).get("response") if isinstance(data, dict) else None
        games = (response or {}).get("games") or []
        print(f"[2] IPlayerService/GetOwnedGames（access_token）HTTP {status}，游戏数：{len(games)}")
        if games:
            for game in games[:5]:
                print(
                    f"    {game.get('appid')}  {game.get('name')}  "
                    f"{round(game.get('playtime_forever', 0) / 60, 1)} 小时"
                )
        else:
            print("    响应片段：", body[:200].replace("\n", " "))

    # 3) 账号身份校验
    if token and steam_id:
        url = "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/?" + urllib.parse.urlencode(
            {"access_token": token, "steamids": steam_id}
        )
        status, body, data = request_json(url)
        players = (data or {}).get("response", {}).get("players", []) if isinstance(data, dict) else []
        print(f"[3] ISteamUser/GetPlayerSummaries（access_token）HTTP {status}，账号数：{len(players)}")
        if players:
            print("    昵称：", players[0].get("personaname"), "｜SteamID：", players[0].get("steamid"))
        else:
            print("    响应片段：", body[:200].replace("\n", " "))

    print("-" * 60)
    print("结论提示：能拿到 GetOwnedGames 说明 Cookie 里的 access_token 可用；")
    print("         只有 dynamicstore 可用时，则时长/成就需要另找 Cookie 端点。")


if __name__ == "__main__":
    main()
