"""为原型页抓取 Steam / Epic 游戏封面到本地 assets/covers/（限速 + 重试 + 幂等）。

用法：
  python scripts/game-hub-ui/fetch_covers.py

策略：
- Steam：官方静态 CDN 多域名回退（cloudflare → akamai → fastly → capsule），每次请求间隔 0.25~0.5s
- Epic：用已保存 refresh_token 换 access_token → library-service + catalog bulk 解析 keyImages →
        优先 DieselGameBox(1920x1080) 等横图；写回 .local/epic-library-cache.json 供复用
- 已存在的封面跳过（幂等）；失败仅记录不影响其它
- 产出：assets/covers/steam/{appid}.jpg、assets/covers/epic/{catalogItemId}.jpg、assets/covers.js 清单
"""

import json
import random
import re
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import quote

BASE = Path(__file__).resolve().parent
ASSETS = BASE / "assets" / "covers"
STEAM_DIR = ASSETS / "steam"
EPIC_DIR = ASSETS / "epic"
PROBE_DIR = BASE.parent / "epic-galaxy-probe"
if str(PROBE_DIR) not in sys.path:
    sys.path.insert(0, str(PROBE_DIR))

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

STEAM_IDS = [
    105600, 1281930, 1475810, 1468810, 1973530, 1815570, 617290, 1329410, 304930, 644560,
    3112010, 2543510, 410110, 3867950, 435790, 835950, 282070, 1448030,
    1942280, 250900, 322330, 646570, 108600, 2868840, 994280, 1169040, 367520, 512900, 259680, 814380,
]

STEAM_URL_TEMPLATES = [
    "https://cdn.cloudflare.steamstatic.com/steam/apps/{id}/header.jpg",
    "https://cdn.akamai.steamstatic.com/steam/apps/{id}/header.jpg",
    "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{id}/header.jpg",
    "https://cdn.cloudflare.steamstatic.com/steam/apps/{id}/capsule_616x353.jpg",
]

EPIC_TITLES = [
    "Astral Ascent", "Backpack Hero", "Bloons TD 6", "Astrea Six Sided Oracles", "Loop Hero",
    "Snakebird Complete", "Sifu", "Tetris Effect: Connected", "Turmoil", "Neon Abyss",
    "Vampire Survivors", "Fall Guys", "Lost Castle", "Orcs Must Die! 3",
    "Ogu and the Secret Forest", "Flotsam", "TerraTech", "Godfall", "Shenmue 3", "Prison Architect",
]


def download(url, target: Path, referer=None):
    headers = {"User-Agent": UA, "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"}
    if referer:
        headers["Referer"] = referer
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=25) as response:
        data = response.read()
        content_type = response.headers.get("Content-Type", "")
    if len(data) < 1500:
        raise ValueError(f"too small: {len(data)} bytes")
    is_image = (
        data[:3] == b"\xff\xd8\xff"
        or data[:8] == b"\x89PNG\r\n\x1a\n"
        or data[:4] == b"RIFF"
        or "image" in content_type
    )
    if not is_image:
        raise ValueError(f"not an image: {content_type[:40]}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return len(data)


def steam_appdetails_cover(appid):
    """兜底：用商店 appdetails 取当前 header_image（新游戏路径带资源 hash）。"""
    url = f"https://store.steampowered.com/api/appdetails?appids={appid}&l=schinese"
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.loads(response.read().decode("utf-8", errors="replace"))
            entry = data.get(str(appid)) or {}
            info = entry.get("data") or {}
            if entry.get("success") and info.get("header_image"):
                return info["header_image"]
            return ""
        except Exception:
            time.sleep(1.2 + random.random())
    return ""


def fetch_steam():
    STEAM_DIR.mkdir(parents=True, exist_ok=True)
    steam_map = {}
    ok = skip = fail = 0
    print(f"[Steam] 目标 {len(STEAM_IDS)} 个封面")
    for appid in STEAM_IDS:
        target = STEAM_DIR / f"{appid}.jpg"
        rel = f"assets/covers/steam/{appid}.jpg"
        if target.exists() and target.stat().st_size > 1500:
            steam_map[str(appid)] = rel
            skip += 1
            continue
        got = False
        for template in STEAM_URL_TEMPLATES:
            if got:
                break
            url = template.format(id=appid)
            for attempt in range(2):
                try:
                    size = download(url, target, referer="https://store.steampowered.com/")
                    steam_map[str(appid)] = rel
                    ok += 1
                    got = True
                    print(f"  OK {appid} <- {url.split('/')[2]} ({size} B)")
                    break
                except Exception:
                    time.sleep(0.7 + random.random() * 0.6)
            time.sleep(0.2 + random.random() * 0.2)
        if not got:
            detail_url = steam_appdetails_cover(appid)
            if detail_url:
                try:
                    size = download(detail_url, target, referer="https://store.steampowered.com/")
                    steam_map[str(appid)] = rel
                    ok += 1
                    got = True
                    print(f"  OK {appid} <- appdetails header_image ({size} B)")
                except Exception:
                    pass
        if not got:
            fail += 1
            print(f"  FAIL {appid}")
        time.sleep(0.25 + random.random() * 0.25)
    print(f"[Steam] 完成：成功 {ok}，跳过 {skip}，失败 {fail}")
    return steam_map


def norm_title(text):
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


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


def fetch_epic():
    from concurrent.futures import ThreadPoolExecutor
    import epic_probe as ep

    stored = json.loads(ep.CRED_FILE.read_text(encoding="utf-8"))
    tokens = ep.oauth_token("refresh_token", "refresh_token", stored["refresh_token"])
    access = tokens["access_token"]
    headers = {"Authorization": "bearer " + access}

    # 1) 拉库记录（分页，快）
    records = []
    cursor = ""
    while True:
        url = ep.LIBRARY_URL + (f"&cursor={cursor}" if cursor else "")
        status, body, _ = ep.request_json(url, headers=headers)
        if status != 200 or not isinstance(body, dict):
            break
        records.extend(body.get("records") or [])
        next_cursor = (body.get("responseMetadata") or {}).get("nextCursor") or ""
        if not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor
    print(f"[Epic] 库记录 {len(records)} 条，并发解析 catalog 标题/封面 ...")

    by_ns = {}
    for record in records:
        by_ns.setdefault(record.get("namespace") or "", []).append(record)

    def query_namespace(item):
        namespace, ns_records = item
        ids = [r.get("catalogItemId") for r in ns_records if r.get("catalogItemId")]
        result = {}
        for offset in range(0, len(ids), 30):
            chunk = ids[offset:offset + 30]
            query = "&".join(f"id={quote(identifier)}" for identifier in chunk)
            url = ep.CATALOG_ITEM_URL.format(namespace=namespace, ids=query)
            try:
                status, body, _ = ep.request_json(url, headers=headers, timeout=10, attempts=2)
            except Exception:
                continue
            if status == 200 and isinstance(body, dict):
                for cid, catalog_item in body.items():
                    result[cid] = {
                        "title": catalog_item.get("title") or "",
                        "cover": pick_cover(catalog_item),
                    }
        return result

    catalog = {}
    with ThreadPoolExecutor(max_workers=10) as pool:
        for partial in pool.map(query_namespace, list(by_ns.items())):
            catalog.update(partial)
    print(f"[Epic] catalog 解析完成：{len(catalog)} 个条目")

    by_norm = {}
    for record in records:
        cid = record.get("catalogItemId")
        item = catalog.get(cid) or {}
        title = item.get("title") or record.get("sandboxName") or ""
        by_norm.setdefault(norm_title(title), {"record": record, "item": item, "title": title})

    EPIC_DIR.mkdir(parents=True, exist_ok=True)
    epic_map = {}
    ok = skip = fail = 0
    for title in EPIC_TITLES:
        key = norm_title(title)
        hit = by_norm.get(key)
        if not hit:
            hit = next(
                (item for name, item in by_norm.items() if key and (key in name or name in key) and len(name) > 4),
                None,
            )
        if not hit or not hit["item"].get("cover"):
            fail += 1
            print(f"  MISS {title}")
            continue
        catalog_id = hit["record"].get("catalogItemId") or key
        target = EPIC_DIR / f"{catalog_id}.jpg"
        rel = f"assets/covers/epic/{catalog_id}.jpg"
        if target.exists() and target.stat().st_size > 1500:
            epic_map[title] = rel
            skip += 1
            continue
        got = False
        for attempt in range(3):
            try:
                size = download(hit["item"]["cover"], target, referer="https://store.epicgames.com/")
                epic_map[title] = rel
                ok += 1
                got = True
                print(f"  OK {title} ({size} B)")
                break
            except Exception:
                time.sleep(0.9 + random.random() * 0.8)
        if not got:
            fail += 1
            print(f"  FAIL {title}")
        time.sleep(0.15 + random.random() * 0.2)
    print(f"[Epic] 完成：成功 {ok}，跳过 {skip}，失败 {fail}")
    return epic_map


def main():
    steam_map = fetch_steam()
    epic_map = fetch_epic()
    manifest = {"steam": steam_map, "epic": epic_map}
    ASSETS.mkdir(parents=True, exist_ok=True)
    (ASSETS / "covers.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (ASSETS / "covers.js").write_text(
        "window.__COVERS__ = " + json.dumps(manifest, ensure_ascii=False) + ";\n", encoding="utf-8"
    )
    print(f"[完成] Steam {len(steam_map)} 张，Epic {len(epic_map)} 张；清单已写 assets/covers.js")


if __name__ == "__main__":
    main()
