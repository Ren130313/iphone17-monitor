#!/usr/bin/env python3
"""
iPhone 17シリーズ ピックアップ在庫モニター
GitHub Actions で定期実行し、変動時のみDiscordに通知します。
前回の在庫状態は stock_state.json に保存して差分検出します。
"""

import json
import os
import urllib.request
import urllib.error
from datetime import datetime

# ===== 設定 =====
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")
TARGET_FAMILY = "iphone-17"
STATE_FILE = "stock_state.json"

# 絞り込み設定（空リストにすると全件対象）
TARGET_MODELS = []   # 例: ["iPhone 17 Pro", "iPhone 17"]
TARGET_STORES = []   # 例: ["渋谷", "新宿"]
TARGET_PARTS  = []   # 例: ["MQDY3J/A"]
# ================

PRODUCT_LOCATOR_URL = (
    f"https://www.apple.com/jp/shop/product-locator-meta?family={TARGET_FAMILY}"
)


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as res:
        return json.loads(res.read().decode())


def get_product_parts() -> dict:
    try:
        data = fetch_json(PRODUCT_LOCATOR_URL)
        parts = {}
        for product in data.get("body", {}).get("products", []):
            part = product.get("partNumber", "")
            name = (product.get("familyType", "") + " " + product.get("name", "")).strip()
            if part:
                parts[part] = name
        return parts
    except Exception as e:
        print(f"[警告] 商品一覧取得失敗: {e}")
        return {}


def get_stores() -> list:
    url = "https://www.apple.com/jp/shop/retail/stores/list"
    try:
        data = fetch_json(url)
        return [
            {"id": s.get("storeNumber", ""), "name": s.get("storeName", "")}
            for s in data.get("stores", [])
            if s.get("storeNumber")
        ]
    except Exception as e:
        print(f"[警告] 店舗リスト取得失敗: {e}")
        return [
            {"id": "R400", "name": "Apple 渋谷"},
            {"id": "R402", "name": "Apple 新宿"},
            {"id": "R403", "name": "Apple 銀座"},
            {"id": "R404", "name": "Apple 表参道"},
            {"id": "R432", "name": "Apple 丸の内"},
        ]


def check_availability(parts: list, store_id: str) -> dict:
    if not parts:
        return {}
    parts_query = "&".join(f"parts.{i}={p}" for i, p in enumerate(parts[:20]))
    url = (
        f"https://www.apple.com/jp/shop/fulfillment-messages"
        f"?pl=true&mts.0=compact&cppart=UNLOCKED/JP"
        f"&{parts_query}&store={store_id}"
    )
    try:
        data = fetch_json(url)
        result = {}
        for store in (
            data.get("body", {})
                .get("content", {})
                .get("pickupMessage", {})
                .get("stores", [])
        ):
            if store.get("storeNumber") == store_id:
                for part, info in store.get("partsAvailability", {}).items():
                    result[part] = info.get("pickupDisplay", "unavailable")
        return result
    except Exception as e:
        print(f"[エラー] 在庫チェック失敗 store={store_id}: {e}")
        return {}


def send_discord(message: str):
    if not DISCORD_WEBHOOK_URL:
        print("[Discord] DISCORD_WEBHOOK_URL が設定されていません")
        return
    payload = json.dumps({"content": message}).encode("utf-8")
    req = urllib.request.Request(
        DISCORD_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            print(f"[Discord] 送信完了 HTTP {res.status}")
    except urllib.error.HTTPError as e:
        print(f"[Discord] HTTPエラー: {e.code} {e.reason}")
    except Exception as e:
        print(f"[Discord] 送信エラー: {e}")


def format_status(status: str) -> str:
    return {"available": "✅ 在庫あり", "unavailable": "❌ 在庫なし"}.get(status, f"⬜ {status}")


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_state(state: dict):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def filter_parts(parts_map: dict) -> dict:
    if not TARGET_MODELS and not TARGET_PARTS:
        return parts_map
    filtered = {}
    for part, name in parts_map.items():
        if TARGET_PARTS and part not in TARGET_PARTS:
            continue
        if TARGET_MODELS and not any(m in name for m in TARGET_MODELS):
            continue
        filtered[part] = name
    return filtered


def filter_stores(stores: list) -> list:
    if not TARGET_STORES:
        return stores
    return [s for s in stores if any(t in s["name"] for t in TARGET_STORES)]


def main():
    now = datetime.now().strftime("%m/%d %H:%M")
    print(f"=== 在庫チェック開始 [{now}] ===")

    parts_map = filter_parts(get_product_parts())
    parts_list = list(parts_map.keys())
    print(f"監視モデル数: {len(parts_list)}")

    stores = filter_stores(get_stores())
    print(f"監視店舗数: {len(stores)}")

    previous = load_state()
    current_state = {}
    changes = []

    for store in stores:
        sid = store["id"]
        sname = store["name"]
        availability = check_availability(parts_list, sid)
        current_state[sid] = availability

        prev = previous.get(sid, {})
        for part, status in availability.items():
            old_status = prev.get(part)
            if old_status is not None and status != old_status:
                model_name = parts_map.get(part, part)
                changes.append(
                    f"{format_status(status)} **{model_name}**\n"
                    f"　店舗: {sname}　{format_status(old_status)} → {format_status(status)}"
                )

    save_state(current_state)

    if not previous:
        print("初回実行: 状態を保存しました（次回から差分通知します）")
        send_discord(
            f"🟢 **iPhone 17 在庫モニター 初回スキャン完了** [{now}]\n"
            f"次回チェックから変動を通知します。\n"
            f"監視モデル: {len(parts_list)} 件 ／ 監視店舗: {len(stores)} 店舗"
        )
    elif changes:
        print(f"変動検出: {len(changes)} 件")
        send_discord(
            f"📱 **iPhone 17 在庫変動！** [{now}]\n" + "\n".join(changes)
        )
    else:
        print("変動なし")


if __name__ == "__main__":
    main()
