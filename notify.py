import os
import json
import pandas as pd
import requests
from playwright.sync_api import sync_playwright

# ==========================================
# 👇 在這裡自訂你想監控的區域與最愛單品
# ==========================================
TARGET_AREAS = [
    ("臺北市", "大安區"),
    ("臺北市", "中正區"),
]

FAVORITE_ITEMS = [
    "二配鮪魚飯糰",
    "烤鮭魚飯糰",
]

DISCORD_WEBHOOK = os.environ.get("DISCORD_WEBHOOK", "")


def fetch_area_data(page, city, district):
    city = city.replace("台", "臺").strip()
    district = district.strip()
    captured = []

    def handle_response(response):
        if response.request.resource_type in ["fetch", "xhr"]:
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
                # 三層結構：大類 -> 子類 -> 單品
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
                # 兩層結構：大類 -> 單品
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
    all_rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        page = browser.new_page()
        for city, district in TARGET_AREAS:
            try:
                raw = fetch_area_data(page, city, district)
                print(f"🔍 {city}{district} 攔截到 {len(raw)} 筆資料")
                if raw:
                    print("📄 資料預覽：", str(raw[0])[:600])
                all_rows.extend(extract_single_items(raw, city, district))
            except Exception as e:
                print(f"⚠️ 查詢 {city}{district} 失敗：{e}")
        browser.close()

    if not all_rows:
        print("目前沒有抓到任何單品資料，結束執行。")
        return

    df = pd.DataFrame(all_rows).drop_duplicates()

    # 篩選出符合「最愛單品清單」的商品（若清單留空則全部通知）
    if FAVORITE_ITEMS:
        pattern = "|".join(FAVORITE_ITEMS)
        matched = df[df["單品名稱"].str.contains(pattern, case=False, na=False)].copy()
    else:
        matched = df.copy()

    if matched.empty:
        print("😢 本次檢查沒有發現最愛清單中的商品。")
        return

    matched = matched.sort_values(by="剩餘數量", ascending=False)
    msg = "🍱 **友善食光最愛單品上架通知！**\n"
    for _, row in matched.head(15).iterrows():
        msg += f"- 【{row['門市名稱']}】{row['單品名稱']}：剩餘 **{row['剩餘數量']}** 個（{row['地址']}）\n"

    print(msg)

    if DISCORD_WEBHOOK:
        res = requests.post(DISCORD_WEBHOOK, json={"content": msg})
        print(f"📣 Discord 通知發送狀態：{res.status_code}")
    else:
        print("⚠️ 未設定 DISCORD_WEBHOOK 環境變數，僅印出結果。")


if __name__ == "__main__":
    main()
