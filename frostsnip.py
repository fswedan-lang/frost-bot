import hashlib
import json
import os
import time
from typing import Any, Dict, Optional

from flask import Flask, jsonify, request
import requests

app = Flask(__name__)

# ---------------- Configuration ----------------
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "PUT_BOT_TOKEN_HERE")
PRIVATE_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "PUT_CHAT_ID_HERE")
PUBLIC_CHANNEL_ID = os.getenv("TELEGRAM_PUBLIC_CHANNEL_ID", "")  # اختياري للقناة العامة
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")  # اختياري للتحقق من الهيدر

SEND_GRADE_B_TO_PUBLIC = False
DEDUP_TTL_SEC = 180
MAX_ACTIVE_TRADES = 50

_seen_alerts: Dict[str, float] = {}
_active_trades: Dict[str, Dict[str, Any]] = {}


def _trade_key(data: Dict[str, Any]) -> str:
    return f"{data.get('symbol', '')}:{data.get('tf', '')}:{data.get('side', '')}"


def is_duplicate(payload: Dict[str, Any]) -> bool:
    now = time.time()
    expired = [k for k, ts in _seen_alerts.items() if now - ts > DEDUP_TTL_SEC]
    for k in expired:
        del _seen_alerts[k]

    key_obj = {
        "type": payload.get("type"),
        "symbol": payload.get("symbol"),
        "tf": payload.get("tf"),
        "event": payload.get("event"),
        "side": payload.get("side"),
        "grade": payload.get("grade"),
        "entry": payload.get("entry"),
        "sl": payload.get("sl"),
        "tp": payload.get("tp"),
    }
    digest = hashlib.sha256(json.dumps(key_obj, sort_keys=True).encode("utf-8")).hexdigest()
    if digest in _seen_alerts:
        return True
    _seen_alerts[digest] = now
    return False


def send_telegram(chat_id: str, text: str) -> None:
    if not chat_id or BOT_TOKEN == "PUT_BOT_TOKEN_HERE":
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    resp = requests.post(
        url,
        json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=10,
    )
    resp.raise_for_status()


def _event_ar(event: str) -> str:
    mapping = {
        "SWEEP_BUY": "سحب سيولة شرائية",
        "SWEEP_SELL": "سحب سيولة بيعية",
        "BOS_BUY": "كسر هيكل صاعد (BOS)",
        "BOS_SELL": "كسر هيكل هابط (BOS)",
        "IMP_BUY": "زخم شرائي قوي",
        "IMP_SELL": "زخم بيعي قوي",
    }
    return mapping.get(event, event or "-")


def format_signal_msg(data: Dict[str, Any], public_mode: bool = False) -> str:
    symbol = data.get("symbol", "XAUUSD")
    tf = data.get("tf", "")
    side = str(data.get("side", "")).upper()
    grade = str(data.get("grade", "-")).upper()
    score = data.get("score", "-")
    event = _event_ar(str(data.get("event", "")))
    mtf = data.get("mtf", "")
    entry = data.get("entry")
    sl = data.get("sl")
    tp = data.get("tp")

    side_ar = "شراء BUY" if side == "BUY" else "بيع SELL"
    tf_label = f"{tf}m" if str(tf).isdigit() else str(tf)

    header = f"<b>Frost PRO | {side_ar} (Grade {grade})</b>"
    meta = f"الرمز: <code>{symbol}</code> ({tf_label}) | {event}"
    if not public_mode:
        meta += f"\nالتقييم: <b>{score}%</b> | <code>{mtf}</code>"

    return (
        f"{header}\n"
        f"{meta}\n"
        f"ENTRY: <code>{entry}</code>\n"
        f"SL: <code>{sl}</code>\n"
        f"TP: <code>{tp}</code>"
    )


def format_exit_msg(data: Dict[str, Any], prev_trade: Optional[Dict[str, Any]]) -> str:
    symbol = data.get("symbol", "XAUUSD")
    tf = data.get("tf", "")
    side = str(data.get("side", "")).upper()
    event = str(data.get("event", "")).upper()
    entry = data.get("entry")
    sl = data.get("sl")
    tp = data.get("tp")

    status_map = {
        "TP_HIT": "تم تحقيق الهدف (TP)",
        "SL_HIT": "تم ضرب الوقف (SL)",
        "EXPIRED": "انتهت صلاحية الخطة",
    }
    status_ar = status_map.get(event, event)
    grade_txt = f" | Grade {prev_trade.get('grade')}" if prev_trade and prev_trade.get("grade") else ""
    tf_label = f"{tf}m" if str(tf).isdigit() else str(tf)

    return (
        f"<b>Frost PRO | إغلاق صفقة{grade_txt}</b>\n"
        f"الرمز: <code>{symbol}</code> ({tf_label}) | {side}\n"
        f"الحالة: <b>{status_ar}</b>\n"
        f"ENTRY: <code>{entry}</code> | SL: <code>{sl}</code> | TP: <code>{tp}</code>"
    )


def _trim_trades() -> None:
    while len(_active_trades) > MAX_ACTIVE_TRADES:
        oldest_key = next(iter(_active_trades))
        del _active_trades[oldest_key]


@app.post("/webhook")
def webhook():
    if WEBHOOK_SECRET:
        provided = request.headers.get("X-Webhook-Secret", "")
        if provided != WEBHOOK_SECRET:
            return jsonify({"ok": False, "error": "unauthorized"}), 401

    raw = request.get_data(as_text=True)
    try:
        data = json.loads(raw)
    except Exception:
        return jsonify({"ok": False, "error": "invalid_json"}), 400

    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "payload_must_be_object"}), 400

    msg_type = str(data.get("type", "")).upper()
    if msg_type not in ("SIGNAL", "EXIT"):
        return jsonify({"ok": False, "error": "unsupported_type"}), 400

    if is_duplicate(data):
        return jsonify({"ok": True, "deduped": True}), 200

    key = _trade_key(data)

    try:
        if msg_type == "SIGNAL":
            _active_trades[key] = {
                "grade": str(data.get("grade", "")).upper(),
                "score": data.get("score"),
                "entry": data.get("entry"),
                "sl": data.get("sl"),
                "tp": data.get("tp"),
                "ts": time.time(),
            }
            _trim_trades()

            send_telegram(PRIVATE_CHAT_ID, format_signal_msg(data, public_mode=False))

            grade = str(data.get("grade", "")).upper()
            if PUBLIC_CHANNEL_ID and (grade == "A" or (SEND_GRADE_B_TO_PUBLIC and grade == "B")):
                send_telegram(PUBLIC_CHANNEL_ID, format_signal_msg(data, public_mode=True))

        else:  # EXIT
            prev = _active_trades.pop(key, None)
            msg = format_exit_msg(data, prev)
            send_telegram(PRIVATE_CHAT_ID, msg)
            if PUBLIC_CHANNEL_ID and prev and prev.get("grade") == "A":
                send_telegram(PUBLIC_CHANNEL_ID, msg)

    except requests.RequestException as exc:
        return jsonify({"ok": False, "error": f"telegram_error: {exc}"}), 502

    return jsonify({"ok": True, "type": msg_type}), 200


@app.get("/health")
def health():
    return jsonify({"ok": True, "active_trades": len(_active_trades)}), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
