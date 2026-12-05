# 友善食光 Discord bot：手機一鍵掃描附近

在 Discord 打 `/附近` → 點「📍 掃描附近」→ 允許定位 → 結果自動貼回頻道。

- 跑在 **Cloudflare Workers**：免費方案就夠用，不用自己架主機或讓電腦一直開著
- 原本 GitHub Actions + Webhook 的定時通知**完全不受影響**，兩個可以一起用
- bot 本體是 JavaScript（Workers 對 JS 支援最穩定），註冊指令的小腳本是 Python

## 一次性設定（約 15 分鐘）

### 1. 建立 Discord 應用程式
1. 到 https://discord.com/developers/applications → **New Application**，取個名字
2. **General Information** 頁面複製：
   - `APPLICATION ID`
   - `PUBLIC KEY`
3. 左邊 **Bot** → **Reset Token** → 複製 Bot Token（只會顯示一次，不要貼到 repo 裡）
4. 左邊 **Installation**（或 OAuth2）→ 勾 `applications.commands` 和 `bot` → 用產生的連結把 bot 邀進你們的伺服器

### 2. 部署到 Cloudflare Workers
1. 註冊 https://dash.cloudflare.com （免費）
2. 電腦裝好 Node.js 後，在 `discord-bot` 資料夾執行：
   ```bash
   npx wrangler login
   ```
3. 把 `wrangler.toml` 裡的 `DISCORD_APPLICATION_ID`、`DISCORD_PUBLIC_KEY` 換成步驟 1 複製的值
4. 部署：
   ```bash
   npx wrangler deploy
   ```
   完成後會得到一個網址，例如 `https://family-friendly-bot.你的帳號.workers.dev`
   打開它看到「友善食光 bot 運作中 ✅」就成功了

### 3. 把 Discord 接到 Worker
回到 Discord Developer Portal → **General Information** →
**Interactions Endpoint URL** 填：
```
https://family-friendly-bot.你的帳號.workers.dev/interactions
```
按 Save。Discord 會先測試一次，顯示儲存成功就代表驗證通過。

### 4. 註冊 `/附近` 指令
```bash
pip install requests
# Windows PowerShell
$env:DISCORD_APPLICATION_ID="你的 Application ID"; $env:DISCORD_BOT_TOKEN="你的 Bot Token"
# Mac
export DISCORD_APPLICATION_ID="你的 Application ID" DISCORD_BOT_TOKEN="你的 Bot Token"

python register_commands.py
```

## 使用
- `/附近`：掃描 1 公里內全部品項
- `/附近 品項:飯糰,檸檬塔`：只找這些
- `/附近 範圍:0.5`：只看 500 公尺內

按鈕 15 分鐘內有效（Discord 的限制），過期再打一次 `/附近` 就好。

## 常見問題
- **按了沒跳出定位詢問**：在 Discord 內建瀏覽器打不開定位的話，點右上角用 Safari／Chrome 開啟
- **一直被拒絕定位**：到手機設定 → Safari／Chrome → 位置，改成「詢問」或「允許」
- **範圍為什麼最多 1 公里**：全家的 API 一次只回傳約 1 公里內的門市
- **Interactions Endpoint URL 存不進去**：通常是 `wrangler.toml` 的 Public Key 貼錯，改完重新 `npx wrangler deploy`
