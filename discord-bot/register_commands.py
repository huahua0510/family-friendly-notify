"""
註冊 Discord 斜線指令 /附近（只要跑一次；之後改指令內容再跑一次即可）

用法：
    pip install requests
    # Windows PowerShell:  $env:DISCORD_APPLICATION_ID="..."; $env:DISCORD_BOT_TOKEN="..."
    # Mac / Linux:         export DISCORD_APPLICATION_ID=... DISCORD_BOT_TOKEN=...
    python register_commands.py
"""
import os
import sys
import requests

APP_ID = os.environ.get("DISCORD_APPLICATION_ID", "").strip()
BOT_TOKEN = os.environ.get("DISCORD_BOT_TOKEN", "").strip()

if not APP_ID or not BOT_TOKEN:
    sys.exit("請先設定 DISCORD_APPLICATION_ID 和 DISCORD_BOT_TOKEN 環境變數")

commands = [
    {
        "name": "附近",
        "type": 1,
        "description": "用手機定位掃描附近全家的友善食光商品",
        "options": [
            {
                "name": "品項",
                "description": "想找的商品，多個用逗號隔開（例如：飯糰,檸檬塔），不填就全部",
                "type": 3,  # 文字
                "required": False,
            },
            {
                "name": "範圍",
                "description": "幾公里內（0.1～1，預設 1）",
                "type": 10,  # 數字
                "required": False,
                "min_value": 0.1,
                "max_value": 1,
            },
        ],
    }
]

res = requests.put(
    f"https://discord.com/api/v10/applications/{APP_ID}/commands",
    headers={"Authorization": f"Bot {BOT_TOKEN}"},
    json=commands,
    timeout=20,
)
print(res.status_code, res.text[:500])
if res.ok:
    print("✅ 指令註冊完成！Discord 有時要等幾分鐘才會出現，或重開 Discord。")
else:
    sys.exit("❌ 註冊失敗，請檢查 Application ID 和 Bot Token")
