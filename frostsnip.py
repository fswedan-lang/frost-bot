import os
import json
import hashlib
import logging
import requests
from flask import Flask, request, jsonify

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("frostsnip")

app = Flask(__name__)

BOT_TOKEN = (
    os.environ.get("TELEGRAM_BOT_TOKEN")
    or os.environ.get("BOT_TOKEN")
    or ""
)
ADMIN_CHAT_ID = (
    os.environ.get("ADMIN_CHAT_ID")
    or os.environ.get("CHAT_ID")
    or ""
)
PUBLIC_CHANNEL = (
    os.environ.get("PUBLIC_CHANNEL_ID")
    or os.environ.get("CHANNEL_ID")
    or ""
)
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}" if BOT_TOKEN else ""
STATE_FILE = os.environ.get("TRADES_STATE_FILE", "active_trades.json")


def load_trades() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception as e:
            logger.warning(f"Failed to load state: {e}")
            return {}
    return {}


def save_trades(trades: dict):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(trades, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.warning(f"Failed to save state: {e}")


ACTIVE_TRADES = load_trades()


def tg_post(method: str, payload: dict):
    if not TELEGRAM_API:
        logger.error("Missing BOT_TOKEN / TELEGRAM_BOT_TOKEN in environment")
        return {"ok": False, "error": "missing_bot_token"}
    try:
        resp = requests.post(f"{TELEGRAM_API}/{method}", json=payload, timeout=15)
        return resp.json()
    except Exception as e:
        logger.error(f"Telegram API error ({method}): {e}")
        return {"ok": False, "error": str(e)}


def make_trade_id(data: dict) -> str:
    base = f"{data.get('symbol','XAUUSD')}|{data.get('tf','1')}|{data.get('side','BUY')}|{data.get('entry',0)}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:12]


@app.get("/")
def health():
    return jsonify({
        "status": "ok",
        "service": "frostsnip",
        "bot_token_configured": bool(BOT_TOKEN),
        "admin_chat_configured": bool(ADMIN_CHAT_ID),
        "channel_configured": bool(PUBLIC_CHANNEL),
        "active_trades": len(ACTIVE_TRADES),
    })


@app.post("/webhook")
def webhook():
    if WEBHOOK_SECRET:
        token = request.headers.get("X-Webhook-Secret") or request.args.get("secret", "")
        if token != WEBHOOK_SECRET:
            return jsonify({"ok": False, "error": "unauthorized"}), 401

    raw = request.get_json(silent=True)
    if not raw:
        text = request.data.decode("utf-8", errors="ignore").strip()
        try:
            raw = json.loads(text)
        except Exception:
            return jsonify({"ok": False, "error": "invalid_payload"}), 400

    event = str(raw.get("event", "RADAR")).upper()
    trade_id = str(raw.get("trade_id") or make_trade_id(raw))[:16]

    # أحداث تتبع دورة حياة الصفقة: BE / TP / SL / CLOSE
    if event in ("BE", "TP", "SL", "CLOSE"):
        trade = ACTIVE_TRADES.get(trade_id)
        if not trade:
            return jsonify({"ok": False, "error": "trade_not_found", "trade_id": trade_id}), 404

        if event == "BE":
            trade["status"] = "BREAKEVEN"
            save_trades(ACTIVE_TRADES)
            msg = (
                f"🛡️ تأمين الصفقة على نقطة الدخول (BE)\n"
                f"• الزوج: {trade['symbol']} ({trade['tf']})\n"
                f"• الاتجاه: {trade['side']}\n"
                f"• الدخول: {trade['entry']}"
            )
            if PUBLIC_CHANNEL:
                tg_post("sendMessage", {"chat_id": PUBLIC_CHANNEL, "text": msg})
        elif event in ("TP", "SL", "CLOSE"):
            icon = "✅ ضرب الهدف (TP)" if event == "TP" else "❌ ضرب الوقف (SL)"
            msg = (
                f"{icon}\n"
                f"• الزوج: {trade['symbol']} ({trade['tf']})\n"
                f"• الاتجاه: {trade['side']}\n"
                f"• الدخول: {trade['entry']} | TP: {trade['tp']} | SL: {trade['sl']}"
            )
            if PUBLIC_CHANNEL:
                tg_post("sendMessage", {"chat_id": PUBLIC_CHANNEL, "text": msg})
            ACTIVE_TRADES.pop(trade_id, None)
            save_trades(ACTIVE_TRADES)

        return jsonify({"ok": True, "event": event, "trade_id": trade_id})

    # إشارة جديدة: إرسال للمراجعة اليدوية مع أزرار اعتماد ورفض
    ACTIVE_TRADES[trade_id] = {
        "symbol": raw.get("symbol", "XAUUSD"),
        "tf": str(raw.get("tf", "1")),
        "side": str(raw.get("side", "BUY")).upper(),
        "entry": raw.get("entry"),
        "sl": raw.get("sl"),
        "tp": raw.get("tp"),
        "rr": raw.get("rr", 2.0),
        "event": event,
        "status": "PENDING",
    }
    save_trades(ACTIVE_TRADES)

    admin_text = (
        f"⚡ إشارة Frost PRO بانتظار الاعتماد\n"
        f"• المعرف: {trade_id}\n"
        f"• النوع: {event} | الاتجاه: {raw.get('side')}\n"
        f"• الزوج/الفريم: {raw.get('symbol')} ({raw.get('tf')})\n"
        f"• Entry: {raw.get('entry')} | SL: {raw.get('sl')} | TP: {raw.get('tp')} (RR 1:{raw.get('rr')})\n"
        f"• الاتجاه/MTF: ST={raw.get('st')} | {raw.get('mtf')} | MS={raw.get('ms_bias')}\n"
        f"• FVG/سحب: {raw.get('fvg')} | {raw.get('sweeps')} | {raw.get('macro')}"
    )

    keyboard = {
        "inline_keyboard": [[
            {"text": "اعتماد ونشر", "callback_data": f"approve:{trade_id}"},
            {"text": "رفض", "callback_data": f"reject:{trade_id}"},
        ]]
    }

    if ADMIN_CHAT_ID:
        tg_post("sendMessage", {
            "chat_id": ADMIN_CHAT_ID,
            "text": admin_text,
            "reply_markup": keyboard,
        })
    return jsonify({"ok": True, "queued": trade_id})


@app.post("/telegram")
def telegram_updates():
    upd = request.get_json(silent=True) or {}
    cq = upd.get("callback_query")
    if not cq:
        return jsonify({"ok": True})

    cq_id = cq["id"]
    data = cq.get("data", "")
    msg = cq.get("message", {})
    chat_id = msg.get("chat", {}).get("id")
    message_id = msg.get("message_id")

    if data.startswith("approve:"):
        trade_id = data.split(":", 1)[1]
        trade = ACTIVE_TRADES.get(trade_id)
        if not trade:
            tg_post("answerCallbackQuery", {"callback_query_id": cq_id, "text": "الصفقة غير موجودة أو أُغلقت"})
            return jsonify({"ok": True})

        trade["status"] = "ACTIVE"
        save_trades(ACTIVE_TRADES)
        pub_text = (
            f"📌 صفقة {trade['symbol']} ({trade['tf']}) — {trade['side']}\n"
            f"• الدخول: {trade['entry']}\n"
            f"• وقف الخسارة (SL): {trade['sl']}\n"
            f"• الهدف (TP): {trade['tp']} (RR 1:{trade['rr']})\n"
            f"• إدارة المخاطر: تعزيز تدريجي بحذر ونقل الوقف للتعادل عند التقدم."
        )
        if PUBLIC_CHANNEL:
            tg_post("sendMessage", {"chat_id": PUBLIC_CHANNEL, "text": pub_text})
        tg_post("editMessageText", {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": msg.get("text", "") + "\n\n✅ تم الاعتماد والنشر.",
        })
        tg_post("answerCallbackQuery", {"callback_query_id": cq_id, "text": "تم النشر"})

    elif data.startswith("reject:"):
        trade_id = data.split(":", 1)[1]
        ACTIVE_TRADES.pop(trade_id, None)
        save_trades(ACTIVE_TRADES)
        tg_post("editMessageText", {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": msg.get("text", "") + "\n\n⛔ تم الرفض.",
        })
        tg_post("answerCallbackQuery", {"callback_query_id": cq_id, "text": "تم الرفض"})

    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
