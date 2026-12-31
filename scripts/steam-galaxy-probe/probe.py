"""脱离 GOG Galaxy 直接驱动 galaxy-integration-steam 的最小验证脚本。

用法：
  <venv>/python scripts/steam-galaxy-probe/probe.py
      只验证能否启动，并打印返回的登录 NextStep（不输入账号密码）
  <venv>/python scripts/steam-galaxy-probe/probe.py --username <Steam 账号>
      交互式登录（密码 + Steam Guard），登录后拉取游戏库 / 时长 / 成就

注意：第三方集成仓库未声明 LICENSE，本脚本仅用于本地可行性实验，暂不并入产品代码。
"""

import argparse
import asyncio
import getpass
import json
import logging
import ssl
import sys
import urllib.parse
from contextlib import suppress
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "extenal" / "galaxy-integration-steam" / "src"
sys.path.insert(0, str(SRC))

import certifi  # noqa: E402
from galaxy.api.types import Authentication, NextStep  # noqa: E402

from backend_steam_network import SteamNetworkBackend  # noqa: E402
from http_client import HttpClient  # noqa: E402
from persistent_cache_state import PersistentCacheState  # noqa: E402
from steam_network.steam_http_client import SteamHttpClient  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("probe")


def patch_cm_selection() -> None:
    """本机网络可能屏蔽部分 CM 节点；预检可达节点并去重，避免逐个 5 秒超时。"""
    original_get_servers = SteamHttpClient.get_servers

    async def check(server: str) -> bool:
        host, _, port = server.rpartition(":")
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(host, int(port)), timeout=2)
            writer.close()
            with suppress(BaseException):
                await writer.wait_closed()
            return True
        except Exception:
            return False

    async def get_servers(self, cell_id):
        servers = await original_get_servers(self, cell_id)
        unique = list(dict.fromkeys(servers))
        flags = await asyncio.gather(*(check(server) for server in unique))
        reachable = [server for server, ok in zip(unique, flags) if ok]
        logger.info(
            "CM 预检：去重后 %d 个节点，可达 %d 个，过滤 %d 个",
            len(unique), len(reachable), len(unique) - len(reachable),
        )
        return reachable or unique

    SteamHttpClient.get_servers = get_servers


def describe_next_step(step: NextStep) -> dict:
    params = getattr(step, "auth_params", {}) or {}
    start_uri = params.get("start_uri", "") or ""
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(start_uri).query)
    return {
        "next_step": getattr(step, "next_step", None),
        "view": (query.get("view") or [""])[0],
        "errored": (query.get("errored") or [""])[0] == "true",
        "expired": (query.get("expired") or [""])[0] == "true",
        "fallback_view": (query.get("fallbackMethod") or [""])[0],
        "fallback_msg": (query.get("fallbackMsg") or query.get("view-msg") or [""])[0],
        "end_uri_regex": params.get("end_uri_regex", ""),
        "start_uri": start_uri,
    }


def build_end_uri(view: str, **params) -> str:
    endpoint = {
        "steamguard": "two_factor_mail_finished",
        "steamauthenticator": "two_factor_mobile_finished",
        "steamauthenticator_confirm": "two_factor_confirm_finished",
        "": "login_finished",
    }.get(view)
    if endpoint is None:
        raise RuntimeError(f"未知登录视图：{view}")
    if not params:
        return endpoint
    return endpoint + "?" + urllib.parse.urlencode(params)


async def run(args) -> None:
    patch_cm_selection()
    ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ssl_context.load_verify_locations(certifi.where())

    http_client = HttpClient()
    persistent_state = PersistentCacheState()
    persistent_cache: dict = {}
    stored_credentials: dict = {}
    added_games: list = []

    def store_credentials(creds):
        stored_credentials.clear()
        stored_credentials.update(creds or {})
        logger.info("store_credentials 被调用（加密字段数：%d）", len(creds or {}))

    def add_game(game):
        added_games.append(game)

    def update_user_presence(user_id, presence):
        pass

    backend = SteamNetworkBackend(
        http_client,
        ssl_context,
        persistent_state,
        persistent_cache,
        update_user_presence,
        store_credentials,
        add_game,
    )

    stop_ticker = asyncio.Event()

    async def ticker():
        while not stop_ticker.is_set():
            try:
                backend.tick()
            except Exception:
                logger.exception("backend.tick 异常")
            await asyncio.sleep(1)

    ticker_task = asyncio.create_task(ticker())
    try:
        print("=== 正在启动 SteamNetworkBackend.authenticate(None) ===")
        result = await backend.authenticate(None)
        print("\n=== 登录第一步（NextStep）===")
        print(json.dumps(describe_next_step(result), ensure_ascii=False, indent=2))

        if not args.username:
            print("\n未传 --username：以上说明已成功脱离 GOG 返回登录页。")
            print("后台正在连接 Steam CM，等待 10 秒确认网络/协议层：")
            await asyncio.sleep(10)
            print("等待结束。")
            return

        password = getpass.getpass("Steam 密码: ")
        end_uri = build_end_uri("", username=args.username, password=password)
        result = await backend.pass_login_credentials(result, {"end_uri": end_uri}, {})

        while isinstance(result, NextStep):
            info = describe_next_step(result)
            print("\n=== 需要进一步验证 ===")
            print(json.dumps(info, ensure_ascii=False, indent=2))
            view = info["view"]
            if view == "steamauthenticator_confirm":
                input("请在手机 Steam 令牌里确认登录，完成后按回车继续...")
                end_uri = build_end_uri(view)
            elif view in ("steamguard", "steamauthenticator"):
                code = input("Steam Guard 验证码: ").strip()
                end_uri = build_end_uri(view, code=code)
            else:
                print("未识别的视图，停止：", info)
                return
            result = await backend.pass_login_credentials(result, {"end_uri": end_uri}, {})

        if not isinstance(result, Authentication):
            print("登录结果非预期：", type(result).__name__, result)
            return

        print("\n=== 登录成功 ===")
        print(json.dumps({"user_id": result.user_id, "user_name": result.user_name}, ensure_ascii=False))
        print("store_credentials 字段:", list(stored_credentials.keys()))

        print("\n=== 拉取游戏库（最多等待 90 秒）===")
        games = await backend.get_owned_games()
        print(f"库数量：{len(games)}")
        for game in games[:10]:
            print(f"  {game.game_id}  {game.game_title}")
        if not games:
            return

        print("\n=== 拉取游玩时长 ===")
        await backend.prepare_game_times_context([g.game_id for g in games])
        for game in games[:5]:
            game_time = await backend.get_game_time(game.game_id, {})
            print(f"  {game.game_title}: {game_time.time_played} 分钟, 最后游玩: {game_time.last_played_time}")

        first = games[0]
        print(f"\n=== 拉取成就：{first.game_title}（{first.game_id}）===")
        await backend.prepare_achievements_context([first.game_id])
        achievements = await backend.get_unlocked_achievements(first.game_id, None)
        print(f"已解锁成就数：{len(achievements)}")
        for ach in achievements[:10]:
            print("  ", ach)
    finally:
        stop_ticker.set()
        ticker_task.cancel()
        with suppress(BaseException):
            await ticker_task
        with suppress(BaseException):
            await backend.shutdown()
        with suppress(BaseException):
            await http_client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="脱离 GOG Galaxy 验证 Steam 集成")
    parser.add_argument("--username", help="Steam 账号（不传则只验证到登录页）")
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
