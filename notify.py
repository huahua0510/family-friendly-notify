import os
import json
import time
import pandas as pd
import requests
from playwright.sync_api import sync_playwright

# ==========================================
# 👇 初始預設清單（若尚未手動查詢過時使用）
# ==========================================
DEFAULT_AREAS = [
    ("臺北市", "大安區"),
]

DEFAULT_ITEMS = [
    "檸檬塔",
    "鮪魚飯糰",
]

CONFIG_FILE = "config.json"
DISCORD_WEBHOOK = os.environ.get("DISCORD_WEBHOOK", "")


def load_saved_config():
    """讀取上次手動查詢時自動記住的清單"""
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            areas = [tuple(a) for a in data.get("areas", DEFAULT_AREAS)]
            items = data.get("items", DEFAULT_ITEMS)
            return areas, items
        except Exception as e:
            print(f"⚠️ 讀取記憶檔失敗，改用預設清單：{e}")
    return DEFAULT_AREAS, DEFAULT_ITEMS


def save_config(areas, items):
    """將本次手動輸入的條件存成記憶檔，供下次自動通知使用"""
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(
                {"areas": [list(a) for a in areas], "items": items},
                f,
                ensure_ascii=False,
                indent=2,
            )
        print("💾 已自動將本次手動條件更新為未來的自動通知清單！")
    except Exception as e:
        print(f"⚠️ 儲存記憶檔失敗：{e}")


def get_search_config():
    """手動查詢時自動更新記憶檔；自動排程時直接讀取最新記憶檔"""
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")

    if event_name == "workflow_dispatch":
        in_city = os.environ.get("INPUT_CITY", "").strip()
        in_district = os.environ.get("INPUT_DISTRICT", "").strip()
        in_items = os.environ.get("INPUT_ITEMS", "").strip()

        if in_city and in_district:
            districts = [d.strip() for d in in_district.replace("，", ",").split(",") if d.strip()]
            areas = [(in_city, d) for d in districts]
        else:
            areas = DEFAULT_AREAS

        items = [i.strip() for i in in_items.replace("，", ",").split(",") if i.strip()]

        # 立刻記住本次條件（即使當下沒貨也會記起來，明天自動通知就會用這組）
        save_config(areas, items)
        return areas, items

    # 自動排程（cron-job.org）觸發時，讀取最新一次手動查詢的記憶檔
    return load_saved_config()


def fetch_area_data(page, city, district):
    city = city.replace("台", "臺").strip()
    district = district.strip()
    captured = []

    def handle_response(response):
        if "MapProductInfo" in response.url:
            try:
                data = json.loads(response.text())
                captured.append(data)
            except Exception:
                pass

    page.on("response", handle_response)
    print(f"⏳ 正在查詢：{city} {district} ...")
    page.goto("https://familymap.pages.dev/friendly/a", wait_until="networkidle")
    page.get_by_text(city, exact=True).click()
    page.wait_for_timeout(1500)
    page.get_by_text(district, exact=True).click()
    page.wait_for_timeout(3500)
    page.remove_listener("response", handle_response)

    return captured


def extract_single_items(captured_jsons, city, district):
    rows = []
    for payload in captured_jsons:
        stores = payload.get("data", []) if isinstance(payload, dict) else payload
        if not isinstance(stores, list):
            continue

        for store in stores:
            if not isinstance(store, dict):
                continue
            store_name = store.get("name") or store.get("storeName") or store.get("StoreName")
            address = store.get("address") or store.get("Address") or "無地址資訊"
            if not store_name:
                continue

            for info in (store.get("info") or []):
                for sub in (info.get("categories") or []):
                    for prod in (sub.get("products") or []):
                        name = prod.get("name") or prod.get("productName")
                        qty = prod.get("qty") or prod.get("quantity") or 0
                        if name and int(qty) > 0:
                            rows.append({
                                "區域": f"{city}{district}",
                                "門市名稱": store_name,
                                "單品名稱": name,
                                "剩餘數量": int(qty),
                                "地址": address,
                            })
                for prod in (info.get("products") or []):
                    name = prod.get("name") or prod.get("productName")
                    qty = prod.get("qty") or prod.get("quantity") or 0
                    if name and int(qty) > 0:
                        rows.append({
                            "區域": f"{city}{district}",
                            "門市名稱": store_name,
                            "單品名稱": name,
                            "剩餘數量": int(qty),
                            "地址": address,
                        })
    return rows


def main():
    target_areas, favorite_items = get_search_config()
    print(f"🎯 本次查詢區域：{target_areas}")
    print(f"🔍 本次查詢品項：{favorite_items if favorite_items else '全部單品'}")

    all_rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        page = browser.new_page()
        for city, district in target_areas:
            try:
                raw = fetch_area_data(page, city, district)
                all_rows.extend(extract_single_items(raw, city, district))
            except Exception as e:
                print(f"⚠️ 查詢 {city}{district} 失敗：{e}")
        browser.close()

    if not all_rows:
        print("目前沒有即期單品資料（可能為非友善食光時段），結束執行。")
        return

    df = pd.DataFrame(all_rows).drop_duplicates()

    if favorite_items:
        pattern = "|".join(favorite_items)
        matched = df[df["單品名稱"].str.contains(pattern, case=False, na=False)].copy()
    else:
        matched = df.copy()

    if matched.empty:
        print("😢 本次檢查沒有發現符合條件的商品。")
        return

    # 先依「單品名稱」分組，同品項內再依「剩餘數量」由多到少排序
    matched = matched.sort_values(by=["單品名稱", "剩餘數量"], ascending=[True, False])

    # 自動分段，避免超過 Discord 單則訊息 2000 字上限
    messages = []
    current_msg = "🔔 **友善食光單品通知！**\n"

    for item_name, group in matched.groupby("單品名稱", sort=True):
        header = f"\n🔹 **{item_name}**\n"
        if len(current_msg) + len(header) > 1900:
            messages.append(current_msg)
            current_msg = header.lstrip("\n")
        else:
            current_msg += header

        for _, row in group.iterrows():
            line = f"- 【{row['門市名稱']}】剩餘 **{row['剩餘數量']}** 個（{row['地址']}）\n"
            if len(current_msg) + len(line) > 1900:
                messages.append(current_msg)
                current_msg = f"🔹 **{item_name}（續）**\n" + line
            else:
                current_msg += line

    if current_msg.strip():
        messages.append(current_msg)

    for idx, chunk in enumerate(messages, 1):
        print(f"--- 第 {idx}/{len(messages)} 則訊息 ---")
        print(chunk)

    if DISCORD_WEBHOOK:
        for idx, chunk in enumerate(messages, 1):
            res = requests.post(DISCORD_WEBHOOK, json={"content": chunk})
            print(f"📣 Discord 通知發送狀態（第 {idx}/{len(messages)} 則）：{res.status_code}")
            if idx < len(messages):
                time.sleep(0.8)
    else:
        print("⚠️ 未設定 DISCORD_WEBHOOK 環境變數，僅印出結果。")


if __name__ == "__main__":
    main()
