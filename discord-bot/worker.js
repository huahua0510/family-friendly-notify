// 全家友善食光 Discord bot（Cloudflare Workers）
//
// 流程：
//   1. 在 Discord 打 /附近（可加「品項」「範圍」）
//   2. bot 回一個只有你看得到的「📍 掃描附近」按鈕
//   3. 手機點按鈕 → 開 /scan 網頁 → 允許定位 → 網頁直接查全家 API
//   4. 網頁把結果送回 /report → bot 把結果貼到頻道
//
// 需要的環境變數（wrangler secret / dashboard 設定）：
//   DISCORD_PUBLIC_KEY      Discord 應用程式的 Public Key
//   DISCORD_APPLICATION_ID  Discord 應用程式的 Application ID

const FAMILY_API = "https://stamp.family.com.tw/api/maps/MapProductInfo";
const PROJECT_CODE = "202106302";
const DISCORD_API = "https://discord.com/api/v10";
const MAX_RADIUS_KM = 1;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    try {
      if (request.method === "POST" && url.pathname === "/interactions") {
        return await handleInteraction(request, env, url);
      }
      if (request.method === "GET" && url.pathname === "/scan") {
        return new Response(scanPage(), {
          headers: { "Content-Type": "text/html; charset=utf-8" },
        });
      }
      if (request.method === "POST" && url.pathname === "/report") {
        return await handleReport(request, env);
      }
      if (url.pathname === "/") {
        return new Response("友善食光 bot 運作中 ✅");
      }
      return new Response("Not found", { status: 404 });
    } catch (err) {
      console.error(err);
      return new Response("Server error", { status: 500 });
    }
  },
};

// ------------------------------------------
// Discord 互動（斜線指令）
// ------------------------------------------
async function handleInteraction(request, env, url) {
  const signature = request.headers.get("X-Signature-Ed25519");
  const timestamp = request.headers.get("X-Signature-Timestamp");
  const body = await request.text();

  const valid = await verifyDiscordRequest(body, signature, timestamp, env.DISCORD_PUBLIC_KEY);
  if (!valid) return new Response("Bad request signature", { status: 401 });

  const interaction = JSON.parse(body);

  // Discord 設定 Endpoint 時會先送 PING 測試
  if (interaction.type === 1) return json({ type: 1 });

  // 斜線指令
  if (interaction.type === 2 && interaction.data?.name === "附近") {
    const opts = Object.fromEntries((interaction.data.options || []).map((o) => [o.name, o.value]));
    const items = (opts["品項"] || "").toString().trim();
    let radius = Number(opts["範圍"]) || MAX_RADIUS_KM;
    radius = Math.min(Math.max(radius, 0.1), MAX_RADIUS_KM);

    const scanUrl = new URL("/scan", url.origin);
    scanUrl.searchParams.set("t", interaction.token);
    if (items) scanUrl.searchParams.set("items", items);
    scanUrl.searchParams.set("r", String(radius));

    return json({
      type: 4,
      data: {
        flags: 64, // 只有下指令的人看得到
        content:
          `點下面的按鈕，允許定位後就會開始掃描 ${radius} 公里內的門市` +
          (items ? `（品項：${items}）` : "（全部品項）") +
          "。\n按鈕 15 分鐘內有效。",
        components: [
          {
            type: 1,
            components: [{ type: 2, style: 5, label: "📍 掃描附近", url: scanUrl.toString() }],
          },
        ],
      },
    });
  }

  return json({ type: 4, data: { flags: 64, content: "看不懂這個指令 🤔" } });
}

async function verifyDiscordRequest(body, signature, timestamp, publicKey) {
  if (!signature || !timestamp || !publicKey) return false;
  try {
    const key = await crypto.subtle.importKey(
      "raw",
      hexToBytes(publicKey),
      { name: "Ed25519" },
      false,
      ["verify"]
    );
    return await crypto.subtle.verify(
      "Ed25519",
      key,
      hexToBytes(signature),
      new TextEncoder().encode(timestamp + body)
    );
  } catch (err) {
    console.error("verify failed", err);
    return false;
  }
}

// ------------------------------------------
// 網頁送回結果 → 貼到 Discord
// ------------------------------------------
async function handleReport(request, env) {
  const data = await request.json();
  const token = String(data.t || "");
  if (!/^[A-Za-z0-9._-]{20,}$/.test(token)) return json({ ok: false, error: "bad token" }, 400);

  const messages = buildMessages(data);
  for (const content of messages) {
    const res = await fetch(`${DISCORD_API}/webhooks/${env.DISCORD_APPLICATION_ID}/${token}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content, allowed_mentions: { parse: [] } }),
    });
    if (!res.ok) {
      const text = await res.text();
      console.error("discord error", res.status, text);
      const expired = res.status === 401 || res.status === 404;
      return json(
        { ok: false, error: expired ? "按鈕已過期，請重新打 /附近" : `Discord 回傳 ${res.status}` },
        502
      );
    }
  }
  return json({ ok: true, count: messages.length });
}

// 把結果整理成 Discord 訊息（每則不超過 2000 字）
function buildMessages(data) {
  const rows = Array.isArray(data.rows) ? data.rows.slice(0, 300) : [];
  const items = clean(data.items, 100);
  const radius = Number(data.radius) || MAX_RADIUS_KM;
  const title =
    `🔔 **附近友善食光**（${radius} 公里內` + (items ? `｜${items}` : "｜全部品項") + "）\n";

  if (rows.length === 0) {
    return [title + "😢 附近目前沒有符合的商品。"];
  }

  // 依品項分組，同品項內依距離由近到遠
  const groups = new Map();
  for (const r of rows) {
    const name = clean(r.item, 60);
    if (!name) continue;
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(r);
  }
  const names = [...groups.keys()].sort((a, b) => a.localeCompare(b, "zh-Hant"));

  const messages = [];
  let current = title;
  const push = (text, contHeader) => {
    if (current.length + text.length > 1900) {
      messages.push(current);
      current = contHeader + text;
    } else {
      current += text;
    }
  };

  for (const name of names) {
    const list = groups.get(name).sort((a, b) => Number(a.dist) - Number(b.dist));
    push(`\n🔹 **${name}**\n`, "");
    for (const r of list) {
      const qty = Math.max(0, Math.floor(Number(r.qty) || 0));
      const dist = Number(r.dist);
      const line =
        `- 【${clean(r.store, 40)}】剩 **${qty}** 個` +
        `（📍${Number.isFinite(dist) ? dist.toFixed(2) : "?"} km｜${clean(r.address, 80)}）\n`;
      push(line, `🔹 **${name}（續）**\n`);
    }
  }
  if (current.trim()) messages.push(current);
  const truncated = messages.length > 5 || (Array.isArray(data.rows) && data.rows.length > 300);
  const out = messages.slice(0, 5);
  if (truncated) {
    out[out.length - 1] += "\n…結果太多，只顯示前面一部分。完整清單在剛剛的網頁上，或用 `/附近 品項:飯糰` 縮小範圍。";
  }
  return out;
}

// 去掉 Discord 格式符號與 @提及，避免被拿來亂貼
function clean(value, max) {
  return String(value ?? "")
    .replace(/[@*_`~|>\\]/g, "")
    .replace(/[\r\n]+/g, " ")
    .slice(0, max)
    .trim();
}

function hexToBytes(hex) {
  const bytes = new Uint8Array(hex.length / 2);
  for (let i = 0; i < bytes.length; i++) bytes[i] = parseInt(hex.substr(i * 2, 2), 16);
  return bytes;
}

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8" },
  });
}

// ------------------------------------------
// 手機定位網頁
// ------------------------------------------
function scanPage() {
  return `<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>掃描附近友善食光</title>
<style>
  body { font-family: -apple-system, "Noto Sans TC", sans-serif; margin: 0; padding: 20px; background: #f6f7f5; color: #222; }
  h1 { font-size: 20px; margin: 0 0 12px; }
  #status { padding: 14px; border-radius: 10px; background: #fff; box-shadow: 0 1px 3px rgba(0,0,0,.08); line-height: 1.6; }
  button { margin-top: 12px; width: 100%; padding: 14px; font-size: 17px; border: 0; border-radius: 10px; background: #00a73c; color: #fff; }
  .item { margin-top: 16px; font-weight: 700; }
  .row { background: #fff; padding: 10px 12px; border-radius: 8px; margin-top: 6px; font-size: 14px; }
  .row small { color: #666; }
</style>
</head>
<body>
<h1>📍 掃描附近友善食光</h1>
<div id="status">準備定位中…</div>
<button id="retry" hidden>重新定位</button>
<div id="list"></div>
<script>
const params = new URLSearchParams(location.search);
const token = params.get("t") || "";
const itemsText = params.get("items") || "";
const radius = Math.min(Math.max(Number(params.get("r")) || 1, 0.1), 1);
const wanted = itemsText.split(/[,，、\\s]+/).map(s => s.trim()).filter(Boolean);
const statusEl = document.getElementById("status");
const listEl = document.getElementById("list");
const retryBtn = document.getElementById("retry");

function setStatus(html) { statusEl.innerHTML = html; }
function esc(s) { return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])); }
function distKm(a, b, c, d) {
  const R = 6371, t = x => x * Math.PI / 180;
  const h = Math.sin(t(c - a) / 2) ** 2 + Math.cos(t(a)) * Math.cos(t(c)) * Math.sin(t(d - b) / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

async function scan(lat, lng) {
  setStatus("🔎 正在查詢附近門市…");
  const res = await fetch(${JSON.stringify(FAMILY_API)}, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ OldPKeys: [], PostInfo: "", Latitude: lat, Longitude: lng, ProjectCode: ${JSON.stringify(PROJECT_CODE)} }),
  });
  const data = await res.json();
  const rows = [];
  for (const s of (data.data || [])) {
    const d = distKm(lat, lng, s.latitude, s.longitude);
    if (d > radius) continue;
    for (const g of (s.info || [])) {
      for (const c of (g.categories || [])) {
        for (const p of (c.products || [])) {
          const name = p.name || p.productName;
          if (!name || !(p.qty > 0)) continue;
          if (wanted.length && !wanted.some(w => name.toLowerCase().includes(w.toLowerCase()))) continue;
          rows.push({ item: name, qty: p.qty, store: s.name, address: s.address, dist: Math.round(d * 100) / 100 });
        }
      }
    }
  }
  return rows;
}

function render(rows) {
  if (!rows.length) { listEl.innerHTML = ""; return; }
  const groups = {};
  rows.forEach(r => (groups[r.item] = groups[r.item] || []).push(r));
  listEl.innerHTML = Object.keys(groups).sort().map(name =>
    '<div class="item">🔹 ' + esc(name) + '</div>' +
    groups[name].sort((a, b) => a.dist - b.dist).map(r =>
      '<div class="row">【' + esc(r.store) + '】剩 <b>' + r.qty + '</b> 個<br><small>📍' + r.dist.toFixed(2) + ' km｜' + esc(r.address) + '</small></div>'
    ).join("")
  ).join("");
}

async function report(rows) {
  if (!token) { setStatus("找到 " + rows.length + " 筆（沒有 Discord 連結，只顯示在這裡）"); return; }
  setStatus("📨 正在傳到 Discord…");
  const res = await fetch("/report", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ t: token, rows, items: itemsText, radius }),
  });
  const out = await res.json().catch(() => ({}));
  if (out.ok) setStatus("✅ 找到 " + rows.length + " 筆，已經貼到 Discord，可以關掉這個頁面了。");
  else setStatus("⚠️ 結果在下面，但傳到 Discord 失敗：" + esc(out.error || res.status));
}

function start() {
  retryBtn.hidden = true;
  if (!navigator.geolocation) { setStatus("這個瀏覽器不支援定位 😢"); return; }
  setStatus("📍 請允許取得位置…");
  navigator.geolocation.getCurrentPosition(async pos => {
    try {
      const rows = await scan(pos.coords.latitude, pos.coords.longitude);
      render(rows);
      await report(rows);
    } catch (e) {
      setStatus("⚠️ 查詢失敗：" + esc(e.message));
      retryBtn.hidden = false;
    }
  }, err => {
    setStatus("⚠️ 拿不到位置（" + esc(err.message) + "）。<br>請到瀏覽器設定允許這個網站使用位置，再按重新定位。");
    retryBtn.hidden = false;
  }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
}
retryBtn.onclick = start;
start();
</script>
</body>
</html>`;
}

// 給本機測試用
export { buildMessages, verifyDiscordRequest, scanPage };
