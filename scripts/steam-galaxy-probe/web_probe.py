"""网页方式驱动 galaxy-integration-steam：登录 + 拉取库/时长/成就。

启动（使用专用 venv）：
  C:\\Users\\EDY\\galaxy-steam-probe-venv\\Scripts\\python.exe scripts/steam-galaxy-probe/web_probe.py
然后打开 http://127.0.0.1:8788

说明：
- 仅本地实验，单会话；密码只在本次请求内使用，不写入日志、不落盘
- 第三方集成仓库无 LICENSE，本脚本不并入产品代码
"""

import asyncio
import json
import logging
import ssl
import sys
from contextlib import suppress
from pathlib import Path

import aiohttp
import certifi
from aiohttp import web

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

# probe.py 已在模块加载时把 Galaxy 集成源码加入 sys.path
from probe import build_end_uri, describe_next_step, patch_cm_selection  # noqa: E402

from galaxy.api.types import Authentication, NextStep  # noqa: E402

from backend_steam_network import SteamNetworkBackend  # noqa: E402
from http_client import HttpClient  # noqa: E402
from persistent_cache_state import PersistentCacheState  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("web_probe")

WEB_DIR = SCRIPT_DIR / "web"
CRED_FILE = SCRIPT_DIR / ".local" / "steam-credentials.json"
APPNAME_FILE = SCRIPT_DIR / ".local" / "steam-appnames.json"
PORT = 8788


async def resolve_app_names(app_ids):
    """用 Steam 商店 appdetails（免 Key，filters=basic）补全 AppID → 名称，带本地缓存。"""
    cache = {}
    try:
        if APPNAME_FILE.exists():
            loaded = json.loads(APPNAME_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cache = loaded
    except Exception:
        logger.warning("读取 AppID 名称缓存失败", exc_info=True)

    missing = [str(app_id) for app_id in app_ids if str(app_id) not in cache]
    if missing:
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for app_id in missing:
                url = (
                    "https://store.steampowered.com/api/appdetails"
                    f"?appids={app_id}&filters=basic&l=schinese"
                )
                try:
                    async with session.get(url) as response:
                        data = await response.json(content_type=None)
                    entry = data.get(app_id) if isinstance(data, dict) else None
                    if entry and entry.get("success") and entry.get("data"):
                        cache[app_id] = entry["data"].get("name") or app_id
                    else:
                        cache[app_id] = app_id
                except Exception:
                    logger.warning("解析 AppID %s 名称失败", app_id)
                    continue
                await asyncio.sleep(0.15)
        try:
            APPNAME_FILE.parent.mkdir(parents=True, exist_ok=True)
            APPNAME_FILE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        except Exception:
            logger.warning("写入 AppID 名称缓存失败", exc_info=True)

    return cache


class ProbeSession:
    """单会话状态：一个本地用户的一次登录与取数"""

    def __init__(self):
        self.backend = None
        self.http_client = None
        self.next_step = None
        self.user = None
        self.status = "idle"  # idle / login / code / confirm / authenticated
        self.view = ""
        self.errored = False
        self.fallback_view = ""
        self.fallback_msg = ""
        self.games = []
        self.lock = asyncio.Lock()
        self._stop = asyncio.Event()
        self._ticker = None
        self._auto_login_task = None

    async def start(self):
        patch_cm_selection()
        ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ssl_context.load_verify_locations(certifi.where())
        self.http_client = HttpClient()
        self.backend = SteamNetworkBackend(
            self.http_client,
            ssl_context,
            PersistentCacheState(),
            {},
            lambda user_id, presence: None,
            self._store_credentials,
            lambda game: None,
        )
        self._ticker = asyncio.create_task(self._tick())
        stored = self._load_credentials()
        if stored:
            logger.info("检测到已保存凭据，后台尝试用 refresh_token 自动登录")
            self.status = "connecting"
            self._auto_login_task = asyncio.create_task(self._auto_login(stored))
            return self.snapshot()
        result = await self.backend.authenticate(None)
        return self._apply(result)

    async def _auto_login(self, stored):
        try:
            result = await self.backend.authenticate(stored)
            self._apply(result)
            logger.info("自动登录成功：%s", self.user)
        except Exception:
            logger.warning("自动登录失败（可能 CM 连接不稳定），回退手动登录", exc_info=True)
            try:
                result = await self.backend.authenticate(None)
                self._apply(result)
            except Exception:
                logger.exception("回退手动登录也失败")
                self.status = "login"

    async def _tick(self):
        while not self._stop.is_set():
            try:
                self.backend.tick()
            except Exception:
                logger.exception("backend.tick 异常")
            await asyncio.sleep(1)

    @staticmethod
    def _load_credentials():
        try:
            if CRED_FILE.exists():
                data = json.loads(CRED_FILE.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data:
                    return data
        except Exception:
            logger.warning("读取已保存凭据失败，改用重新登录", exc_info=True)
        return None

    def _store_credentials(self, creds):
        logger.info("store_credentials 被调用，字段：%s", list((creds or {}).keys()))
        if not creds:
            return
        try:
            CRED_FILE.parent.mkdir(parents=True, exist_ok=True)
            CRED_FILE.write_text(json.dumps(creds, ensure_ascii=False), encoding="utf-8")
        except Exception:
            logger.warning("写入已保存凭据失败", exc_info=True)

    def _apply(self, result):
        if isinstance(result, Authentication):
            self.next_step = None
            self.user = {"user_id": result.user_id, "user_name": result.user_name}
            self.status = "authenticated"
            self.view = ""
            self.errored = False
            return {"ok": True, "status": self.status, "user": self.user}

        if isinstance(result, NextStep):
            info = describe_next_step(result)
            self.next_step = result
            self.view = info["view"] or "login"
            self.errored = bool(info.get("errored"))
            self.fallback_view = info.get("fallback_view") or ""
            self.fallback_msg = info.get("fallback_msg") or ""
            if self.view == "login":
                self.status = "login"
            elif self.view == "steamauthenticator_confirm":
                self.status = "confirm"
            else:
                self.status = "code"
            return {
                "ok": True,
                "status": self.status,
                "view": self.view,
                "errored": self.errored,
                "fallbackView": self.fallback_view,
                "fallbackMsg": self.fallback_msg,
            }

        raise RuntimeError(f"未知登录结果：{type(result).__name__}")

    async def submit_login(self, username: str, password: str):
        async with self.lock:
            if self.user:
                return {"ok": True, "status": "authenticated", "user": self.user}
            end_uri = build_end_uri("", username=username, password=password)
            result = await self.backend.pass_login_credentials(self.next_step, {"end_uri": end_uri}, {})
            return self._apply(result)

    async def submit_step(self, code: str = "", view: str = ""):
        async with self.lock:
            if not self.next_step:
                raise RuntimeError("当前没有进行中的登录步骤")
            target_view = view or self.view
            if target_view == "steamauthenticator_confirm":
                end_uri = build_end_uri(target_view)
            else:
                if not code:
                    raise RuntimeError("请填写 Steam Guard 验证码")
                end_uri = build_end_uri(target_view, code=code)
            result = await self.backend.pass_login_credentials(self.next_step, {"end_uri": end_uri}, {})
            return self._apply(result)

    def snapshot(self):
        return {
            "ok": True,
            "status": self.status,
            "view": self.view,
            "errored": self.errored,
            "fallbackView": self.fallback_view,
            "fallbackMsg": self.fallback_msg,
            "user": self.user,
            "gameCount": len(self.games),
        }

    async def load_library(self):
        async with self.lock:
            if not self.user:
                raise RuntimeError("尚未登录")
            games = await self.backend.get_owned_games()
            self.games = [{"gameId": g.game_id, "title": g.game_title} for g in games]
            return {"ok": True, "count": len(self.games), "games": self.games}

    async def load_times(self):
        async with self.lock:
            if not self.user:
                raise RuntimeError("尚未登录")
            owned_ids = [game["gameId"] for game in self.games]
            await self.backend.prepare_game_times_context(owned_ids)
            # Steam 的 ClientGetLastPlayedTimes 会返回所有玩过的 app（含不在库内的：家庭共享/免费周末/退款等）
            times = {}
            for game_id, info in self.backend._times_cache:
                times[str(game_id)] = {
                    "minutes": info.get("time_played"),
                    "lastPlayed": info.get("last_played"),
                }
            owned_set = set(owned_ids)
            unowned = [
                {"gameId": game_id, **data}
                for game_id, data in times.items()
                if game_id not in owned_set
            ]
            if unowned:
                name_cache = await resolve_app_names([item["gameId"] for item in unowned])
                for item in unowned:
                    item["name"] = name_cache.get(item["gameId"], "")
            return {"ok": True, "count": len(times), "times": times, "unowned": unowned}

    async def load_achievements(self, game_id: str):
        async with self.lock:
            await self.backend.prepare_achievements_context([game_id])
            achievements = await self.backend.get_unlocked_achievements(game_id, None)
            return {
                "ok": True,
                "gameId": game_id,
                "count": len(achievements),
                "achievements": [
                    {"name": item.achievement_name, "unlockTime": item.unlock_time}
                    for item in achievements
                ],
            }

    async def close(self):
        self._stop.set()
        if self._ticker:
            self._ticker.cancel()
            with suppress(BaseException):
                await self._ticker
        if self.backend:
            with suppress(BaseException):
                await self.backend.shutdown()
        if self.http_client:
            with suppress(BaseException):
                await self.http_client.close()


async def read_json(request: web.Request) -> dict:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_session(request: web.Request) -> ProbeSession:
    return request.app["session"]


async def handle_index(request: web.Request):
    return web.FileResponse(WEB_DIR / "index.html")


async def handle_status(request: web.Request):
    return web.json_response(get_session(request).snapshot())


async def handle_login(request: web.Request):
    body = await read_json(request)
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    if not username or not password:
        return web.json_response({"ok": False, "error": "请填写账号和密码"}, status=400)
    try:
        return web.json_response(await get_session(request).submit_login(username, password))
    except Exception as exc:
        logger.exception("登录失败")
        return web.json_response({"ok": False, "error": str(exc)}, status=500)


async def handle_step(request: web.Request):
    body = await read_json(request)
    code = str(body.get("code") or "").strip()
    view = str(body.get("view") or "").strip()
    try:
        return web.json_response(await get_session(request).submit_step(code, view))
    except Exception as exc:
        logger.exception("提交验证步骤失败")
        return web.json_response({"ok": False, "error": str(exc)}, status=500)


async def handle_library(request: web.Request):
    try:
        return web.json_response(await get_session(request).load_library())
    except Exception as exc:
        logger.exception("拉取游戏库失败")
        return web.json_response({"ok": False, "error": str(exc)}, status=500)


async def handle_times(request: web.Request):
    try:
        return web.json_response(await get_session(request).load_times())
    except Exception as exc:
        logger.exception("拉取时长失败")
        return web.json_response({"ok": False, "error": str(exc)}, status=500)


async def handle_achievements(request: web.Request):
    body = await read_json(request)
    game_id = str(body.get("gameId") or "").strip()
    if not game_id:
        return web.json_response({"ok": False, "error": "缺少 gameId"}, status=400)
    try:
        return web.json_response(await get_session(request).load_achievements(game_id))
    except Exception as exc:
        logger.exception("拉取成就失败")
        return web.json_response({"ok": False, "error": str(exc)}, status=500)


async def on_startup(app: web.Application):
    app["session"] = ProbeSession()
    await app["session"].start()


async def on_cleanup(app: web.Application):
    await app["session"].close()


def create_app() -> web.Application:
    app = web.Application()
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    app.router.add_get("/", handle_index)
    app.router.add_get("/api/status", handle_status)
    app.router.add_post("/api/login", handle_login)
    app.router.add_post("/api/step", handle_step)
    app.router.add_post("/api/library", handle_library)
    app.router.add_post("/api/times", handle_times)
    app.router.add_post("/api/achievements", handle_achievements)
    return app


if __name__ == "__main__":
    logger.info("启动网页探查：http://127.0.0.1:%d", PORT)
    web.run_app(create_app(), host="127.0.0.1", port=PORT)
