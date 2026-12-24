import os
import json
import logging
from flask import Flask, request, jsonify
import requests

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# الإعدادات الأساسية
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ADMIN_CHAT_ID = int(os.environ.get("ADMIN_CHAT_ID", "6397207185"))
CHANNEL_ID = os.environ.get("CHANNEL_ID", "-1004339321608")

TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"

# ذاكرة مؤقتة لحفظ الصفقات المنشورة عشان نرد عليها لما تضرب هدف أو ستوب
# الشكل: { "signal_id": { "text": "...", "channel_msg_id": 123 } }
PENDING_SIGNALS = {}
ACTIVE_TRADES = {}
LAST_CHANNEL_MSG_ID = None


def send_telegram(method, payload):
    url = f"{TELEGRAM_API}/{method}"
    try:
        r = requests.post(url, json=payload, timeout=15)
        return r.json()
    except Exception as e:
        logger.error(f"Telegram API error ({method}): {e}")
        return None


def format_signal_card(data):
    symbol = data.get("symbol", "XAUUSD")
    tf = data.get("tf", "1")
    raw_side = str(data.get("side", "")).upper().strip()

    if "BUY" in raw_side or "شراء" in raw_side or "LONG" in raw_side:
        side_text = "🟢 شراء (BUY)"
    elif "SELL" in raw_side or "بيع" in raw_side or "SHORT" in raw_side:
        side_text = "🔴 بيع (SELL)"
    else:
        side_text = f"⚪ {data.get('side', 'غير محدد')}"

    entry = data.get("entry", "السوق")
    tp = data.get("tp", "غير محدد")
    sl = data.get("sl", "غير محدد")

    text = (
        f"⚡ **Frost PRO | {symbol} ({tf}m)**\n"
        f"النوع: **{side_text}**\n"
        f"الدخول: `{entry}`\n"
        f"🎯 TP: `{tp}` | 🛑 SL: `{sl}`"
    )
    return text


@app.route("/", methods=["GET"])
def home():
    return "Frost PRO Bot is running!", 200


@app.route("/webhook", methods=["POST"])
def webhook():
    global LAST_CHANNEL_MSG_ID
    data = request.get_json(silent=True)
    if not data:
        return jsonify({"ok": False, "error": "Invalid JSON"}), 400

    logger.info(f"Received webhook: {data}")

    # 1) فحص إذا كان الويب هوك عبارة عن تحديث نتيجة صفقة (هدف أو ستوب)
    status = str(data.get("status", "")).upper().strip()
    if status in ["TP_HIT", "SL_HIT"]:
        symbol = data.get("symbol", "XAUUSD")
        price = data.get("price", data.get("entry", ""))
        result_text = (
            f"✅ **تم ضرب الهدف (TP HIT) | {symbol}**\nالسعر: `{price}`"
            if status == "TP_HIT"
            else f"❌ **تم ضرب وقف الخسارة (SL HIT) | {symbol}**\nالسعر: `{price}`"
        )
        payload = {
            "chat_id": CHANNEL_ID,
            "text": result_text,
            "parse_mode": "Markdown"
        }
        if LAST_CHANNEL_MSG_ID:
            payload["reply_to_message_id"] = LAST_CHANNEL_MSG_ID

        send_telegram("sendMessage", payload)
        # إشعار لك على الخاص أيضاً
        send_telegram("sendMessage", {
            "chat_id": ADMIN_CHAT_ID,
            "text": f"تحديث للقناة:\n{result_text}",
            "parse_mode": "Markdown"
        })
        return jsonify({"ok": True, "type": "status_update"}), 200

    # 2) إشارة صفقة جديدة
    card_text = format_signal_card(data)
    sig_id = str(len(PENDING_SIGNALS) + 1)
    PENDING_SIGNALS[sig_id] = card_text

    keyboard = {
        "inline_keyboard": [
            [
                {"text": "✅ اعتماد ونشر", "callback_data": f"approve:{sig_id}"},
                {"text": "❌ رفض", "callback_data": f"reject:{sig_id}"}
            ]
        ]
    }

    send_telegram("sendMessage", {
        "chat_id": ADMIN_CHAT_ID,
        "text": card_text,
        "parse_mode": "Markdown",
        "reply_markup": keyboard
    })
    return jsonify({"ok": True, "signal_id": sig_id}), 200


@app.route("/telegram", methods=["POST"])
def telegram_update():
    global LAST_CHANNEL_MSG_ID
    update = request.get_json(silent=True) or {}

    # التعامل مع الضغط على الأزرار (اعتماد ونشر / رفض / نتيجة الصفقة)
    if "callback_query" in update:
        cq = update["callback_query"]
        cq_id = cq["id"]
        data = cq.get("data", "")
        msg = cq.get("message", {})
        chat_id = msg.get("chat", {}).get("id")
        msg_id = msg.get("message_id")

        if data.startswith("approve:"):
            sig_id = data.split(":")[1]
            text = PENDING_SIGNALS.get(sig_id, msg.get("text", ""))
            res = send_telegram("sendMessage", {
                "chat_id": CHANNEL_ID,
                "text": text,
                "parse_mode": "Markdown"
            })
            if res and res.get("ok"):
                ch_msg_id = res["result"]["message_id"]
                LAST_CHANNEL_MSG_ID = ch_msg_id
                ACTIVE_TRADES[str(ch_msg_id)] = text

                # تحديث رسالة الأدمن مع أزرار سريعة لتحديث النتيجة يدوياً إذا حبيت
                result_kb = {
                    "inline_keyboard": [
                        [
                            {"text": "🎯 جابت هدف", "callback_data": f"res_tp:{ch_msg_id}"},
                            {"text": "🛑 ضربت ستوب", "callback_data": f"res_sl:{ch_msg_id}"}
                        ]
                    ]
                }
                send_telegram("editMessageText", {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": f"✅ **تم النشر على القناة:**\n\n{text}",
                    "parse_mode": "Markdown",
                    "reply_markup": result_kb
                })
            send_telegram("answerCallbackQuery", {"callback_query_id": cq_id, "text": "تم النشر!"})

        elif data.startswith("reject:"):
            send_telegram("editMessageText", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": "❌ **تم رفض الإشارة.**",
                "parse_mode": "Markdown"
            })
            send_telegram("answerCallbackQuery", {"callback_query_id": cq_id, "text": "تم الرفض"})

        elif data.startswith("res_tp:") or data.startswith("res_sl:"):
            ch_msg_id = int(data.split(":")[1])
            is_tp = data.startswith("res_tp:")
            reply_text = "✅ **تم ضرب الهدف (TP HIT) بنجاح!**" if is_tp else "❌ **تم ضرب وقف الخسارة (SL HIT).**"
            send_telegram("sendMessage", {
                "chat_id": CHANNEL_ID,
                "text": reply_text,
                "parse_mode": "Markdown",
                "reply_to_message_id": ch_msg_id
            })
            send_telegram("editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": msg_id,
                "reply_markup": {"inline_keyboard": []}
            })
            send_telegram("answerCallbackQuery", {"callback_query_id": cq_id, "text": "تم تحديث النتيجة في القناة"})

        return jsonify({"ok": True}), 200

    # أوامر أساسية مثل /start
    if "message" in update:
        msg = update["message"]
        chat_id = msg.get("chat", {}).get("id")
        text = msg.get("text", "")
        if text.startswith("/start"):
            send_telegram("sendMessage", {
                "chat_id": chat_id,
                "text": "أهلاً فراس! بوت **Frost PRO** جاهز لاستقبال إشارات XAUUSD (شراء/بيع + TP/SL + تحديث النتائج).",
                "parse_mode": "Markdown"
            })

    return jsonify({"ok": True}), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
