"""抓取 Steam / Epic 账号信息（名字、头像、等级、在线状态、年限等），输出 assets/account.js。

用法：
  python scripts/game-hub-ui/fetch_accounts.py

Steam：公开资料 XML（昵称/头像/在线状态/注册时间）+ 资料页 HTML（等级 friendPlayerLevelNum）
Epic：refresh_token → account-public-service（displayName / country / lastLogin 等）；
      Epic 无公开「账号等级」「头像」字段，写 null，前端用首字母头像兜底。
"""

import json
import re
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
ASSETS = BASE / "assets"
AVATAR_DIR = ASSETS / "avatars"
PROBE_DIR = BASE.parent / "epic-galaxy-probe"
if str(PROBE_DIR) not in sys.path:
    sys.path.insert(0, str(PROBE_DIR))

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
STEAM_ID = "76561198885772441"


def http_get(url, referer=None, attempts=4, timeout=20):
    headers = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"}
    if referer:
        headers["Referer"] = referer
    last_error = None
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except Exception as error:
            last_error = error
            time.sleep(1.2 + attempt * 0.8)
    raise last_error


def tag(xml, name):
    match = re.search(rf"<{name}>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</{name}>", xml, re.S)
    return match.group(1).strip() if match else None


def parse_years(member_since):
    if not member_since:
        return None
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            created = datetime.strptime(member_since, fmt)
            days = (datetime.now() - created).days
            return round(days / 365.25, 1)
        except ValueError:
            continue
    return None


def fetch_steam():
    profile_url = f"https://steamcommunity.com/profiles/{STEAM_ID}/"
    xml = http_get(profile_url + "?xml=1").decode("utf-8", errors="replace")
    nickname = tag(xml, "steamID")
    avatar_url = tag(xml, "avatarFull")
    state = tag(xml, "stateMessage") or ""
    member_since = tag(xml, "memberSince")

    level = None
    html = http_get(profile_url).decode("utf-8", errors="replace")
    match = re.search(r"friendPlayerLevelNum[^>]*>(\d+)<", html)
    if match:
        level = int(match.group(1))

    avatar_local = None
    if avatar_url:
        try:
            data = http_get(avatar_url, referer=profile_url)
            if len(data) > 500:
                AVATAR_DIR.mkdir(parents=True, exist_ok=True)
                (AVATAR_DIR / "steam.jpg").write_bytes(data)
                avatar_local = "assets/avatars/steam.jpg"
        except Exception as error:
            print("[Steam] 头像下载失败：", error)

    result = {
        "steamid": STEAM_ID,
        "nickname": nickname,
        "level": level,
        "state": state,
        "online": "在线" if state and "on" in state.lower() and "offline" not in state.lower() else "离线",
        "years": parse_years(member_since),
        "memberSince": member_since,
        "avatarRemote": avatar_url,
        "avatar": avatar_local,
    }
    print(f"[Steam] {nickname} | 等级 {level} | {result['online']} | 年限 {result['years']} | 头像 {avatar_local}")
    return result


def fetch_epic():
    import epic_probe as ep

    stored = json.loads(ep.CRED_FILE.read_text(encoding="utf-8"))
    tokens = ep.oauth_token("refresh_token", "refresh_token", stored["refresh_token"])
    access = tokens["access_token"]
    account_id = tokens["account_id"]
    url = f"{ep.ACCOUNT_URL}/{account_id}"
    status, body, _ = ep.request_json(url, headers={"Authorization": "bearer " + access})
    info = body if isinstance(body, dict) else {}
    result = {
        "accountId": account_id,
        "displayName": info.get("displayName") or "",
        "country": info.get("country") or "",
        "language": info.get("preferredLanguage") or "",
        "lastLogin": info.get("lastLogin") or "",
        "level": None,
        "avatar": None,
        "note": "Epic 无公开账号等级/头像接口，前端使用首字母头像",
    }
    print(f"[Epic] {result['displayName']} | country {result['country']} | lastLogin {result['lastLogin'][:10]}")
    return result


def main():
    steam = fetch_steam()
    epic = fetch_epic()
    account = {"steam": steam, "epic": epic}
    ASSETS.mkdir(parents=True, exist_ok=True)
    (ASSETS / "account.json").write_text(json.dumps(account, ensure_ascii=False, indent=2), encoding="utf-8")
    (ASSETS / "account.js").write_text(
        "window.__ACCOUNT__ = " + json.dumps(account, ensure_ascii=False) + ";\n", encoding="utf-8"
    )
    print("[完成] 已写 assets/account.js")


if __name__ == "__main__":
    main()
