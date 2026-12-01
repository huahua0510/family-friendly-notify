import os
import json
from playwright.sync_api import sync_playwright

TARGET_AREAS = [
    ("臺北市", "大安區"),
]

def fetch_area_data(page, city, district):
    captured = []

    def handle_response(response):
        if response.request.resource_type in ["fetch", "xhr"]:
            try:
                data = json.loads(response.text())
                captured.append({"url": response.url, "data": data})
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

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        page = browser.new_page()
        raw = fetch_area_data(page, "臺北市", "大安區")
        print(f"🔍 共攔截到 {len(raw)} 筆資料")
        for i, item in enumerate(raw):
            print(f"\n--- 第 {i+1} 筆 ---")
            print("URL:", item["url"])
            print("內容預覽:", str(item["data"])[:600])
        browser.close()

if __name__ == "__main__":
    main()
