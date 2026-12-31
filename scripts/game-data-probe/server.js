// 最小可验证的游戏数据探查服务（零依赖，仅用 Node 内置模块）
// 启动：node scripts/game-data-probe/server.js
// 打开：http://127.0.0.1:8787
//
// 作用：验证「凭据 → 取数 → 归一化」链路是否跑得通：
//   - Steam Web API：账号信息 / 游戏库 / 游玩时长 / 成就
//   - Steam appdetails：价格 / 发售日 / 封面 / 简介（免 Key）
//   - IGDB v4：评分 / 发售日 / 封面 / 简介（Twitch client_credentials）

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.PORT) || 8787;

const STEAM_API = 'https://api.steampowered.com';
const STEAM_STORE = 'https://store.steampowered.com';
const TWITCH_TOKEN = 'https://id.twitch.tv/oauth2/token';
const IGDB_GAMES = 'https://api.igdb.com/v4/games';
const IGDB_COVER = 'https://images.igdb.com/igdb/image/upload/t_cover_big';

function sendJson(res, status, payload) {
  const body = JSON.stringify(payload, null, 2);
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(body);
}

async function fetchJson(url, options = {}, timeoutMs = 20000) {
  const response = await fetch(url, {
    ...options,
    signal: AbortSignal.timeout(timeoutMs)
  });
  const text = await response.text();
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw new Error(`非 JSON 响应（HTTP ${response.status}）：${text.slice(0, 200)}`);
  }
  if (!response.ok) {
    throw new Error(`请求失败 HTTP ${response.status}：${JSON.stringify(data).slice(0, 300)}`);
  }
  return data;
}

function requireParams(query, names) {
  const values = {};
  for (const name of names) {
    const value = query.get(name);
    if (!value) {
      throw new Error(`缺少参数：${name}`);
    }
    values[name] = value;
  }
  return values;
}

// ---------- Steam Web API ----------

async function steamSummary(query) {
  const { key, steamid } = requireParams(query, ['key', 'steamid']);
  const url = `${STEAM_API}/ISteamUser/GetPlayerSummaries/v2/?key=${encodeURIComponent(key)}&steamids=${encodeURIComponent(steamid)}`;
  const data = await fetchJson(url);
  const player = data?.response?.players?.[0];
  if (!player) {
    throw new Error('未找到该 SteamID 对应的账号');
  }
  return {
    ok: true,
    player: {
      steamid: player.steamid,
      personaname: player.personaname,
      profileurl: player.profileurl,
      avatarfull: player.avatarfull,
      communityvisibilitystate: player.communityvisibilitystate
    }
  };
}

async function steamResolveVanity(query) {
  const { key, vanity } = requireParams(query, ['key', 'vanity']);
  const url = `${STEAM_API}/ISteamUser/ResolveVanityURL/v1/?key=${encodeURIComponent(key)}&vanityurl=${encodeURIComponent(vanity)}`;
  const data = await fetchJson(url);
  if (data?.response?.success !== 1) {
    throw new Error(`解析自定义网址失败：${data?.response?.message || '未知原因'}`);
  }
  return { ok: true, steamid: data.response.steamid };
}

async function steamLibrary(query) {
  const { key, steamid } = requireParams(query, ['key', 'steamid']);
  const url = `${STEAM_API}/IPlayerService/GetOwnedGames/v1/?key=${encodeURIComponent(key)}&steamid=${encodeURIComponent(steamid)}&include_appinfo=1&include_played_free_games=1&format=json`;
  const data = await fetchJson(url);
  const response = data?.response || {};
  const games = Array.isArray(response.games) ? response.games : [];
  if (games.length === 0) {
    return {
      ok: true,
      gameCount: 0,
      games: [],
      hint: '接口返回空：请确认「个人资料 → 隐私设置 → 游戏详情」为公开，且 Key 属于可访问该资料的账号'
    };
  }
  const normalized = games
    .map((game) => ({
      appid: game.appid,
      name: game.name,
      playtimeMinutes: game.playtime_forever || 0,
      playtimeHours: Number(((game.playtime_forever || 0) / 60).toFixed(1)),
      iconUrl: game.img_icon_url ? `https://media.steampowered.com/steamcommunity/public/images/apps/${game.appid}/${game.img_icon_url}.jpg` : '',
      hasAchievements: Boolean(game.has_community_visible_stats)
    }))
    .sort((a, b) => b.playtimeMinutes - a.playtimeMinutes);
  return {
    ok: true,
    gameCount: response.game_count || normalized.length,
    totalPlaytimeHours: Number((normalized.reduce((sum, game) => sum + game.playtimeMinutes, 0) / 60).toFixed(1)),
    games: normalized
  };
}

async function steamAchievements(query) {
  const { key, steamid, appid } = requireParams(query, ['key', 'steamid', 'appid']);
  const encodedKey = encodeURIComponent(key);
  const encodedSteamId = encodeURIComponent(steamid);
  const encodedAppId = encodeURIComponent(appid);

  const playerUrl = `${STEAM_API}/ISteamUserStats/GetPlayerAchievements/v1/?key=${encodedKey}&steamid=${encodedSteamId}&appid=${encodedAppId}&l=schinese`;
  const schemaUrl = `${STEAM_API}/ISteamUserStats/GetSchemaForGame/v2/?key=${encodedKey}&appid=${encodedAppId}&l=schinese`;
  const globalUrl = `${STEAM_API}/ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2/?gameid=${encodedAppId}`;

  const [playerData, schemaData, globalData] = await Promise.all([
    fetchJson(playerUrl),
    fetchJson(schemaUrl),
    fetchJson(globalUrl).catch(() => null)
  ]);

  const playerStats = playerData?.playerstats || {};
  if (playerStats.error) {
    throw new Error(`玩家成就接口返回错误：${playerStats.error}`);
  }
  if (!Array.isArray(playerStats.achievements)) {
    return { ok: true, appid, totalCount: 0, earnedCount: 0, achievements: [], hint: '该游戏可能没有成就，或成就数据不可见' };
  }

  const schemaList = schemaData?.game?.availableGameStats?.achievements || [];
  const schemaMap = new Map(schemaList.map((item) => [item.name, item]));
  const globalMap = new Map(
    (globalData?.achievementpercentages?.achievements || []).map((item) => [item.name, item.percent])
  );

  const achievements = playerStats.achievements.map((item) => {
    const schema = schemaMap.get(item.apiname) || {};
    return {
      apiname: item.apiname,
      name: schema.displayName || item.apiname,
      description: schema.description || '',
      hidden: Boolean(schema.hidden),
      icon: schema.icon || '',
      achievement: Boolean(item.achieved),
      unlocktime: item.unlocktime ? item.unlocktime * 1000 : null,
      rarityPercent: typeof globalMap.get(item.apiname) === 'number' ? Number(globalMap.get(item.apiname).toFixed(1)) : null
    };
  });

  return {
    ok: true,
    appid: Number(appid),
    gameName: playerStats.gameName || schemaData?.game?.gameName || '',
    totalCount: achievements.length,
    earnedCount: achievements.filter((item) => item.achievement).length,
    achievements
  };
}

// ---------- Steam 商店元数据（免 Key） ----------

async function steamAppDetails(query) {
  const { appid } = requireParams(query, ['appid']);
  const url = `${STEAM_STORE}/api/appdetails?appids=${encodeURIComponent(appid)}&l=schinese&cc=cn`;
  const data = await fetchJson(url);
  const entry = data?.[appid];
  if (!entry || !entry.success || !entry.data) {
    throw new Error('appdetails 无数据（appid 不存在或被地区限制）');
  }
  const d = entry.data;
  const price = d.price_overview
    ? {
        currency: d.price_overview.currency,
        initial: d.price_overview.initial / 100,
        final: d.price_overview.final / 100,
        discountPercent: d.price_overview.discount_percent,
        formatted: d.price_overview.final_formatted
      }
    : d.is_free
      ? { free: true }
      : null;
  return {
    ok: true,
    appid: Number(appid),
    metadata: {
      name: d.name,
      isFree: Boolean(d.is_free),
      price,
      releaseDate: d.release_date?.date || '',
      coverUrl: d.header_image || '',
      summary: d.short_description || '',
      developers: d.developers || [],
      genres: (d.genres || []).map((item) => item.description)
    }
  };
}

// ---------- IGDB（评分 / 发售日 / 封面 / 简介） ----------

async function igdbSearch(body) {
  const { clientId, clientSecret, query } = body || {};
  if (!clientId || !clientSecret || !query) {
    throw new Error('缺少参数：clientId / clientSecret / query');
  }

  const tokenUrl = `${TWITCH_TOKEN}?client_id=${encodeURIComponent(clientId)}&client_secret=${encodeURIComponent(clientSecret)}&grant_type=client_credentials`;
  const tokenData = await fetchJson(tokenUrl, { method: 'POST' });
  if (!tokenData.access_token) {
    throw new Error(`获取 Twitch token 失败：${JSON.stringify(tokenData).slice(0, 200)}`);
  }

  const safeQuery = String(query).replace(/"/g, '').slice(0, 100);
  const apicalypse = `search "${safeQuery}"; fields name, rating, aggregated_rating, total_rating, first_release_date, cover.image_id, summary; limit 5;`;
  const games = await fetchJson(IGDB_GAMES, {
    method: 'POST',
    headers: {
      'Client-ID': clientId,
      Authorization: `Bearer ${tokenData.access_token}`,
      'Content-Type': 'text/plain'
    },
    body: apicalypse
  });

  const normalized = (Array.isArray(games) ? games : []).map((game) => ({
    id: game.id,
    name: game.name,
    rating: typeof game.rating === 'number' ? Number(game.rating.toFixed(1)) : null,
    aggregatedRating: typeof game.aggregated_rating === 'number' ? Number(game.aggregated_rating.toFixed(1)) : null,
    totalRating: typeof game.total_rating === 'number' ? Number(game.total_rating.toFixed(1)) : null,
    releaseDate: game.first_release_date ? new Date(game.first_release_date * 1000).toISOString().slice(0, 10) : '',
    coverUrl: game.cover?.image_id ? `${IGDB_COVER}/${game.cover.image_id}.jpg` : '',
    summary: game.summary || ''
  }));

  return { ok: true, count: normalized.length, games: normalized };
}

// ---------- HTTP 服务 ----------

function readBody(req) {
  return new Promise((resolve, reject) => {
    let raw = '';
    req.on('data', (chunk) => {
      raw += chunk;
      if (raw.length > 1e6) {
        reject(new Error('请求体过大'));
      }
    });
    req.on('end', () => {
      if (!raw) {
        resolve({});
        return;
      }
      try {
        resolve(JSON.parse(raw));
      } catch {
        reject(new Error('请求体不是合法 JSON'));
      }
    });
    req.on('error', reject);
  });
}

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, `http://127.0.0.1:${PORT}`);
    const { pathname, searchParams: query } = url;

    if (req.method === 'GET' && (pathname === '/' || pathname === '/index.html')) {
      const html = fs.readFileSync(path.join(__dirname, 'public', 'index.html'));
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end(html);
      return;
    }

    if (req.method === 'GET' && pathname === '/api/health') {
      sendJson(res, 200, { ok: true, time: new Date().toISOString() });
      return;
    }

    if (req.method === 'GET' && pathname === '/api/steam/summary') {
      sendJson(res, 200, await steamSummary(query));
      return;
    }
    if (req.method === 'GET' && pathname === '/api/steam/resolve') {
      sendJson(res, 200, await steamResolveVanity(query));
      return;
    }
    if (req.method === 'GET' && pathname === '/api/steam/library') {
      sendJson(res, 200, await steamLibrary(query));
      return;
    }
    if (req.method === 'GET' && pathname === '/api/steam/achievements') {
      sendJson(res, 200, await steamAchievements(query));
      return;
    }
    if (req.method === 'GET' && pathname === '/api/steam/appdetails') {
      sendJson(res, 200, await steamAppDetails(query));
      return;
    }
    if (req.method === 'POST' && pathname === '/api/igdb/search') {
      sendJson(res, 200, await igdbSearch(await readBody(req)));
      return;
    }

    sendJson(res, 404, { ok: false, error: `未知路径：${pathname}` });
  } catch (error) {
    sendJson(res, 500, { ok: false, error: error?.message || String(error) });
  }
});

server.listen(PORT, '127.0.0.1', () => {
  console.log(`[game-data-probe] 已启动：http://127.0.0.1:${PORT}`);
});
