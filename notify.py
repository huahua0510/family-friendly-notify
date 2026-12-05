import os
import re
import json
import math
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

# 📍 定位查附近：全家 API 每次最多回傳約 1 公里內的門市
API_URL = "https://stamp.family.com.tw/api/maps/MapProductInfo"
API_ORIGIN_PAGE = "https://stamp.family.com.tw/api/maps/MapClassificationInfo?ProjectCode=202106302"
PROJECT_CODE = "202106302"
DEFAULT_RADIUS_KM = 1.0


def load_saved_config():
    """讀取上次手動查詢時自動記住的清單（區域、定位點、品項）"""
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            areas = [tuple(a) for a in data.get("areas", DEFAULT_AREAS)]
            items = data.get("items", DEFAULT_ITEMS)
            locations = data.get("locations", [])
            return areas, items, locations
        except Exception as e:
            print(f"⚠️ 讀取記憶檔失敗，改用預設清單：{e}")
    return DEFAULT_AREAS, DEFAULT_ITEMS, []


def save_config(areas, items, locations=None):
    """將本次手動輸入的條件存成記憶檔，供下次自動通知使用"""
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "areas": [list(a) for a in areas],
                    "items": items,
                    "locations": locations or [],
                },
                f,
                ensure_ascii=False,
                indent=2,
            )
        print("💾 已自動將本次手動條件更新為未來的自動通知清單！")
    except Exception as e:
        print(f"⚠️ 儲存記憶檔失敗：{e}")


# ------------------------------------------
# 📍 定位相關：把座標或 Google 地圖連結轉成經緯度
# ------------------------------------------
_COORD_PATTERNS = [
    r"!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)",           # Google 地圖地點標記
    r"@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)",               # .../@25.01,121.53,17z
    r"[?&](?:q|query|ll|center|destination)=(-?\d+(?:\.\d+)?)(?:,|%2C)\s*(-?\d+(?:\.\d+)?)",
    r"^\s*(-?\d+(?:\.\d+)?)\s*[,，\s]\s*(-?\d+(?:\.\d+)?)\s*$",  # 直接輸入 25.0173,121.5397
]


def _find_coords(text):
    for pat in _COORD_PATTERNS:
        m = re.search(pat, text)
        if m:
            lat, lng = float(m.group(1)), float(m.group(2))
            # 台灣附近：緯度約 21~27、經度約 118~123；若顛倒輸入就自動對調
            if 100 < lat < 130 and 15 < lng < 30:
                lat, lng = lng, lat
            if -90 <= lat <= 90 and -180 <= lng <= 180:
                return lat, lng
    return None


def parse_location(text):
    """支援：『25.0173,121.5397』、Google 地圖網址、maps.app.goo.gl 短網址"""
    text = text.strip()
    coords = _find_coords(text)
    if coords:
        return coords
    if text.startswith("http"):
        try:
            res = requests.get(text, allow_redirects=True, timeout=15,
                               headers={"User-Agent": "Mozilla/5.0"})
            coords = _find_coords(res.url) or _find_coords(res.text[:200000])
            if coords:
                return coords
        except Exception as e:
            print(f"⚠️ 無法展開地圖連結：{e}")
    return None


def parse_location_input(raw, radius_km):
    """
    定位欄位可以放一個或多個地點，用分號隔開；可在前面加名稱，例如：
      學校=25.0173,121.5397; 家=https://maps.app.goo.gl/xxxx
    """
    locations = []
    for part in re.split(r"[;；\n]", raw):
        part = part.strip()
        if not part:
            continue
        name = ""
        if "=" in part and not part.lower().startswith("http"):
            name, part = [s.strip() for s in part.split("=", 1)]
        coords = parse_location(part)
        if not coords:
            print(f"⚠️ 看不懂這個定位，略過：{part}")
            continue
        lat, lng = coords
        locations.append({
            "name": name or f"{lat:.4f},{lng:.4f}",
            "lat": round(lat, 6),
            "lng": round(lng, 6),
            "radius_km": radius_km,
        })
    return locations


def haversine_km(lat1, lng1, lat2, lng2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def get_search_config():
    """手動查詢時自動更新記憶檔；自動排程時直接讀取最新記憶檔"""
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")

    if event_name == "workflow_dispatch":
        in_city = os.environ.get("INPUT_CITY", "").strip()
        in_district = os.environ.get("INPUT_DISTRICT", "").strip()
        in_items = os.environ.get("INPUT_ITEMS", "").strip()
        in_location = os.environ.get("INPUT_LOCATION", "").strip()
        in_radius = os.environ.get("INPUT_RADIUS_KM", "").strip()

        items = [i.strip() for i in in_items.replace("，", ",").split(",") if i.strip()]

        # 📍 有填定位 → 改用「附近門市」模式（縣市、行政區欄位這次不使用）
        if in_location:
            try:
                radius_km = float(in_radius) if in_radius else DEFAULT_RADIUS_KM
            except ValueError:
                radius_km = DEFAULT_RADIUS_KM
            locations = parse_location_input(in_location, radius_km)
            if locations:
                save_config([], items, locations)
                return [], items, locations
            print("⚠️ 定位都無法解析，改用縣市／行政區查詢。")

        if in_city and in_district:
            districts = [d.strip() for d in in_district.replace("，", ",").split(",") if d.strip()]
            areas = [(in_city, d) for d in districts]
        else:
            areas = DEFAULT_AREAS

        # 立刻記住本次條件（即使當下沒貨也會記起來，明天自動通知就會用這組）
        save_config(areas, items, [])
        return areas, items, []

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


def fetch_nearby_data(page, loc):
    """📍 用經緯度直接查全家 API，回傳半徑內有庫存的門市資料"""
    lat, lng = float(loc["lat"]), float(loc["lng"])
    radius = float(loc.get("radius_km") or DEFAULT_RADIUS_KM)
    print(f"⏳ 正在查詢附近門市：{loc.get('name')}（{lat},{lng}，半徑 {radius} 公里）...")

    payload = {
        "OldPKeys": [],
        "PostInfo": "",
        "Latitude": lat,
        "Longitude": lng,
        "ProjectCode": PROJECT_CODE,
    }
    # 先開同網域頁面，再從瀏覽器內呼叫 API（跟真人瀏覽器一樣，避免被擋）
    if not page.url.startswith("https://stamp.family.com.tw"):
        page.goto(API_ORIGIN_PAGE, wait_until="domcontentloaded")
    data = page.evaluate(
        """async ([url, body]) => {
            const r = await fetch(url, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(body),
            });
            return await r.json();
        }""",
        [API_URL, payload],
    )

    stores = data.get("data", []) if isinstance(data, dict) else []
    nearby = []
    for s in stores:
        try:
            d = haversine_km(lat, lng, float(s["latitude"]), float(s["longitude"]))
        except Exception:
            continue
        if d <= radius:
            s["_distance_km"] = round(d, 2)
            nearby.append(s)
    print(f"   找到 {len(nearby)} 間門市")
    return nearby


def extract_nearby_items(stores, loc):
    """把附近門市資料轉成表格列，並加上距離"""
    label = f"📍{loc.get('name')}"
    dist_by_store = {s.get("name"): s.get("_distance_km") for s in stores}
    rows = extract_single_items([{"data": stores}], label, "")
    for row in rows:
        row["距離"] = dist_by_store.get(row["門市名稱"])
    return rows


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
    target_areas, favorite_items, target_locations = get_search_config()
    print(f"🎯 本次查詢區域：{target_areas}")
    if target_locations:
        print(f"📍 本次查詢定位：{[l.get('name') for l in target_locations]}")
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
        for loc in target_locations:
            try:
                stores = fetch_nearby_data(page, loc)
                all_rows.extend(extract_nearby_items(stores, loc))
            except Exception as e:
                print(f"⚠️ 查詢附近 {loc.get('name')} 失敗：{e}")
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
            dist = row.get("距離")
            dist_text = f"📍{dist} km｜" if dist is not None and not pd.isna(dist) else ""
            line = f"- 【{row['門市名稱']}】剩餘 **{row['剩餘數量']}** 個（{dist_text}{row['地址']}）\n"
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
