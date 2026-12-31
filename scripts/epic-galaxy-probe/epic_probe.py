"""用 Electron 捕获的 Epic 授权码/已保存 refresh_token，换取 token 并拉取库/时长。

用法：
  python scripts/epic-galaxy-probe/epic_probe.py

流程（新版 Epic 接口）：
  1) Electron 打开官网登录页（redirectUrl=/id/api/redirect?clientId=...&responseType=code）
  2) 登录后该接口返回 JSON（含 authorizationCode）→ 存 .local/epic-auth.json
  3) oauth/token（grant_type=authorization_code, token_type=eg1）拿 access_token / refresh_token
  4) 库：library-service /library/api/public/items（含 acquisitionDate 入库时间）
  5) 标题/分类：catalog-public-service /catalog/api/shared/namespace/{ns}/bulk/items
  6) 时长：launcher.store.epicgames.com/graphql 的 PlaytimeTracking

说明：旧集成的 graphql.epicgames.com 已 404（Gone）；成就不在该集成范围；仅本地实验。
"""

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
AUTH_FILE = BASE_DIR / ".local" / "epic-auth.json"
COOKIE_FILE = BASE_DIR / ".local" / "epic-cookies.json"
CRED_FILE = BASE_DIR / ".local" / "epic-credentials.json"

LAUNCHER_LOGIN = "34a02cf8f4414e29b15921876da36f9a"
LAUNCHER_PASSWORD = "daafbccc737745039dffe53d94fc76cf"
LAUNCHER_BASIC = base64.b64encode(f"{LAUNCHER_LOGIN}:{LAUNCHER_PASSWORD}".encode()).decode()
LAUNCHER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "EpicGamesLauncher/9.11.2-5710144+++Portal+Release-Live "
    "UnrealEngine/4.21.0-5710144+++Portal+Release-Live Safari/537.36"
)
OAUTH_URL = "https://account-public-service-prod03.ol.epicgames.com/account/api/oauth/token"
ACCOUNT_URL = "https://account-public-service-prod03.ol.epicgames.com/account/api/public/account"
LIBRARY_URL = "https://library-service.live.use1a.on.epicgames.com/library/api/public/items?includeMetadata=true"
CATALOG_ITEM_URL = (
    "https://catalog-public-service-prod06.ol.epicgames.com/catalog/api/shared/"
    "namespace/{namespace}/bulk/items?country=US&locale=en-US&{ids}"
)
GRAPHQL_URL = "https://launcher.store.epicgames.com/graphql"

PLAYTIME_QUERY = """
query playtimeTrackingQuery($accountId: String!) {
  PlaytimeTracking {
    total(accountId: $accountId) {
      artifactId
      totalTime
    }
  }
}
"""


def request_json(url, method="GET", headers=None, data=None, json_body=None, timeout=15, attempts=3):
    request_headers = {"User-Agent": LAUNCHER_UA, "Accept": "application/json, text/plain, */*"}
    if headers:
        request_headers.update(headers)

    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    elif data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8")
        request_headers["Content-Type"] = "application/x-www-form-urlencoded"

    status = 0
    text = ""
    for attempt in range(attempts):
        request = urllib.request.Request(url, data=body, headers=request_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = response.status
                text = response.read().decode("utf-8", errors="replace")
            break
        except urllib.error.HTTPError as error:
            status = error.code
            text = error.read().decode("utf-8", errors="replace")
            break
        except Exception:
            if attempt < attempts - 1:
                time.sleep(1.0)
                continue
            raise

    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    return status, parsed, text


def oauth_token(grant_type, field, value):
    data = {"grant_type": grant_type, "token_type": "eg1", field: value}
    status, token_json, text = request_json(
        OAUTH_URL,
        method="POST",
        headers={"Authorization": "basic " + LAUNCHER_BASIC},
        data=data,
    )
    if status != 200 or not isinstance(token_json, dict) or "access_token" not in token_json:
        raise RuntimeError(f"换取 token 失败（{grant_type}）HTTP {status}：{text[:300]}")
    print(f"[3] oauth/token（{grant_type}）→ HTTP {status}，account_id={token_json.get('account_id')}")
    return token_json


def load_authorization_candidates():
    """返回候选凭据（按优先顺序）：授权码（一次性）→ exchange_code → 已保存 refresh_token。"""
    candidates = []
    if AUTH_FILE.exists():
        try:
            payload = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
            auth = payload.get("auth") or {}
            if auth.get("authorizationCode"):
                candidates.append(("authorization_code", "code", auth["authorizationCode"]))
            if auth.get("exchangeCode"):
                candidates.append(("exchange_code", "exchange_code", auth["exchangeCode"]))
        except Exception:
            pass
    if CRED_FILE.exists():
        try:
            stored = json.loads(CRED_FILE.read_text(encoding="utf-8"))
            if stored.get("refresh_token"):
                candidates.append(("refresh_token", "refresh_token", stored["refresh_token"]))
        except Exception:
            pass
    return candidates


def fetch_library(access_token):
    records = []
    cursor = ""
    while True:
        url = LIBRARY_URL + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        status, body, text = request_json(url, headers={"Authorization": "bearer " + access_token})
        if status != 200 or not isinstance(body, dict):
            print(f"[4] library-service 失败 HTTP {status}：{text[:200]}")
            break
        records.extend(body.get("records") or [])
        next_cursor = (body.get("responseMetadata") or {}).get("nextCursor") or ""
        if not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor

    # 按 namespace 批量取目录信息（标题 / 分类）
    by_namespace = {}
    for record in records:
        by_namespace.setdefault(record.get("namespace") or "", []).append(record)

    catalog = {}
    total_namespaces = len(by_namespace)
    done = 0
    for namespace, ns_records in by_namespace.items():
        done += 1
        ids = [record.get("catalogItemId") for record in ns_records if record.get("catalogItemId")]
        for offset in range(0, len(ids), 30):
            chunk = ids[offset:offset + 30]
            query = "&".join(f"id={urllib.parse.quote(identifier)}" for identifier in chunk)
            url = CATALOG_ITEM_URL.format(namespace=namespace, ids=query)
            try:
                status, body, text = request_json(url, headers={"Authorization": "bearer " + access_token})
            except Exception as exc:
                print(f"  [目录查询失败 {done}/{total_namespaces}] ns={namespace[:8]}… {str(exc)[:80]}", flush=True)
                continue
            if status == 200 and isinstance(body, dict):
                catalog.update(body)
            else:
                print(f"  [目录查询异常 {done}/{total_namespaces}] HTTP {status}", flush=True)
        print(f"  目录进度 {done}/{total_namespaces}", end="\r", flush=True)
    print(" " * 40, end="\r")

    def pick_cover(item):
        images = item.get("keyImages") or []
        priorities = ["DieselGameBox", "OfferImageWide", "DieselStoreFrontWide", "Thumbnail", "Featured"]
        for image_type in priorities:
            for image in images:
                if image.get("type") == image_type and image.get("url"):
                    return image["url"]
        for image in images:
            width = image.get("width") or 0
            height = image.get("height") or 0
            if image.get("url") and width >= height and width >= 400:
                return image["url"]
        return ""

    games = []
    for record in records:
        catalog_item = catalog.get(record.get("catalogItemId")) or {}
        categories = [item.get("path") for item in (catalog_item.get("categories") or [])]
        if "games" not in categories or "applications" not in categories:
            continue
        if catalog_item.get("mainGameItem"):
            continue  # DLC 不单列
        games.append({
            "appName": record.get("appName"),
            "title": catalog_item.get("title") or record.get("sandboxName") or record.get("appName"),
            "catalogItemId": record.get("catalogItemId"),
            "acquisitionDate": record.get("acquisitionDate"),
            "namespace": record.get("namespace"),
            "cover": pick_cover(catalog_item),
        })
    return games


def fetch_playtime(access_token, account_id):
    status, body, text = request_json(
        GRAPHQL_URL,
        method="POST",
        headers={"Authorization": "bearer " + access_token},
        json_body={"query": PLAYTIME_QUERY, "variables": {"accountId": account_id}},
    )
    if status != 200 or not isinstance(body, dict):
        print(f"[6] playtime GraphQL 失败 HTTP {status}：{text[:200]}")
        return {}
    total = ((body.get("data") or {}).get("PlaytimeTracking") or {}).get("total") or []
    result = {}
    for item in total:
        artifact_id = item.get("artifactId")
        if artifact_id and "totalTime" in item:
            result[artifact_id] = int(item["totalTime"] // 60)
    return result


def fetch_achievements(access_token, account_id, games):
    """Epic 成就：store.epicgames.com/graphql 的 PlayerAchievement / Achievement 服务。"""
    headers = {"Authorization": "bearer " + access_token}
    url = "https://store.epicgames.com/graphql"
    query_all = """
    query PlayerGameAchievementProgress($epicAccountId: String!) {
      PlayerAchievement {
        playerAchievementGameRecords(epicAccountId: $epicAccountId, includeAchievements: false) {
          records {
            sandboxId
            totalUnlocked
            achievementSets { achievementSetId isBase totalUnlocked totalXP }
          }
        }
      }
    }
    """
    status, body, text = request_json(
        url, method="POST", headers=headers,
        json_body={"query": query_all, "variables": {"epicAccountId": account_id}},
    )
    if status != 200 or not isinstance(body, dict):
        print(f"[7] 成就记录接口失败 HTTP {status}：{text[:200]}")
        return []

    data = ((body.get("data") or {}).get("PlayerAchievement") or {}).get("playerAchievementGameRecords") or {}
    records = data.get("records") or []
    title_by_namespace = {game.get("namespace"): game.get("title") for game in games}

    query_defs = """
    query Achievement($sandboxId: String!, $locale: String!) {
      Achievement {
        productAchievementsRecordBySandbox(sandboxId: $sandboxId, locale: $locale) {
          totalAchievements
          achievements { achievement { name hidden unlockedDisplayName unlockedDescription } }
        }
      }
    }
    """
    results = []
    for record in records:
        sandbox_id = record.get("sandboxId")
        title = title_by_namespace.get(sandbox_id) or sandbox_id
        total = None
        name_map = {}
        status2, body2, _ = request_json(
            url, method="POST", headers=headers,
            json_body={"query": query_defs, "variables": {"sandboxId": sandbox_id, "locale": "zh-CN"}},
        )
        if status2 == 200 and isinstance(body2, dict):
            node = ((body2.get("data") or {}).get("Achievement") or {}).get("productAchievementsRecordBySandbox") or {}
            total = node.get("totalAchievements")
            for item in node.get("achievements") or []:
                ach = item.get("achievement") or {}
                name_map[ach.get("name")] = ach.get("unlockedDisplayName") or ach.get("name")
        results.append({
            "sandboxId": sandbox_id,
            "title": title,
            "unlocked": record.get("totalUnlocked"),
            "total": total,
            "nameMap": name_map,
        })
    return results


def fetch_unlocked_achievement_details(access_token, account_id, sandbox_id, name_map, limit=5):
    headers = {"Authorization": "bearer " + access_token}
    url = "https://store.epicgames.com/graphql"
    query = """
    query PlayerAchievement($epicAccountId: String!, $sandboxId: String!) {
      PlayerAchievement {
        playerAchievementGameRecordsBySandbox(epicAccountId: $epicAccountId, sandboxId: $sandboxId) {
          records {
            playerAchievements {
              playerAchievement { achievementName unlocked unlockDate progress }
            }
          }
        }
      }
    }
    """
    status, body, _ = request_json(
        url, method="POST", headers=headers,
        json_body={"query": query, "variables": {"epicAccountId": account_id, "sandboxId": sandbox_id}},
    )
    if status != 200 or not isinstance(body, dict):
        return []
    records = (((body.get("data") or {}).get("PlayerAchievement") or {}).get("playerAchievementGameRecordsBySandbox") or {}).get("records") or []
    unlocked = []
    for record in records:
        for item in record.get("playerAchievements") or []:
            pa = item.get("playerAchievement") or {}
            if pa.get("unlocked"):
                unlocked.append({
                    "name": name_map.get(pa.get("achievementName")) or pa.get("achievementName"),
                    "unlockDate": pa.get("unlockDate"),
                })
    unlocked.sort(key=lambda x: x.get("unlockDate") or "")
    return unlocked[:limit]


def main():
    candidates = load_authorization_candidates()
    if not candidates:
        print("未找到 Epic 授权码或已保存凭据。")
        print("请先运行：.\\node_modules\\.bin\\electron.cmd scripts/epic-galaxy-probe/electron-capture")
        return

    print("-" * 60)
    tokens = None
    for grant_type, field, value in candidates:
        print(f"尝试 {grant_type} 换 token（{field} 长度 {len(str(value))}）")
        try:
            tokens = oauth_token(grant_type, field, value)
            break
        except Exception as exc:
            print("  -> 失败：", str(exc)[:160])
    if tokens is None:
        print("所有凭据均无法换取 token，请重新运行 Electron 登录 Epic")
        return

    access_token = tokens["access_token"]
    refresh_token = tokens.get("refresh_token", "")
    account_id = tokens["account_id"]

    CRED_FILE.parent.mkdir(parents=True, exist_ok=True)
    CRED_FILE.write_text(
        json.dumps({"refresh_token": refresh_token, "account_id": account_id}, ensure_ascii=False),
        encoding="utf-8",
    )

    status, account_json, text = request_json(
        f"{ACCOUNT_URL}?accountId={account_id}",
        headers={"Authorization": "bearer " + access_token},
    )
    display_name = ""
    if isinstance(account_json, list) and account_json:
        display_name = account_json[0].get("displayName", "")
    print(f"账号：{display_name or '(未知)'}（{account_id}）")
    print("-" * 60)

    games = fetch_library(access_token)
    print(f"[4/5] 游戏库：{len(games)} 个")
    for game in games[:10]:
        print(f"    {game['title']}  |  {game['appName']}  |  入库：{(game['acquisitionDate'] or '')[:10]}")

    playtime = fetch_playtime(access_token, account_id)
    print(f"[6] 游玩时长记录：{len(playtime)} 条（按 appName 匹配库记录）")
    sorted_games = sorted(games, key=lambda g: playtime.get(g["appName"], 0), reverse=True)
    for game in sorted_games[:10]:
        minutes = playtime.get(game["appName"], 0)
        print(f"    {game['title']}  {round(minutes / 60, 1)} 小时  入库：{(game['acquisitionDate'] or '')[:10]}")

    matched = sum(1 for game in games if playtime.get(game["appName"], 0) > 0)
    print(f"库内游戏有游玩时长的：{matched} 个")

    achievements = fetch_achievements(access_token, account_id, games)
    print(f"[7] 有 Epic 成就记录的游戏：{len(achievements)} 个")
    for item in sorted(achievements, key=lambda x: (x["unlocked"] or 0), reverse=True):
        print(f"    {item['title']}  {item['unlocked']}/{item['total']}")
    if achievements:
        top = sorted(achievements, key=lambda x: (x["unlocked"] or 0), reverse=True)[0]
        details = fetch_unlocked_achievement_details(access_token, account_id, top["sandboxId"], top["nameMap"])
        if details:
            print(f"    {top['title']} 已解锁示例：")
            for detail in details:
                print(f"      - {detail['name']}（{detail['unlockDate']}）")

    print("-" * 60)
    print("说明：refresh_token 已存到", CRED_FILE)


if __name__ == "__main__":
    main()
