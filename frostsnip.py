import asyncio
import os
import threading
import requests
from flask import Flask, request, jsonify
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ADMIN_CHAT_ID = int(os.environ.get("ADMIN_CHAT_ID", "6397207185"))
CHANNEL_ID = int(os.environ.get("CHANNEL_ID", "-1004339321608"))
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

app = Flask(__name__)

def build_signal_card(symbol: str, side: str, entry: str, tp: str, sl: str, tf: str = "") -> str:
    header = f"Frost PRO | {symbol}" + (f" ({tf})" if tf else "")
    return (
        f"{header}\n"
        f"النوع: {side}\n"
        f"الدخول: {entry}\n"
        f"\u200eTP: {tp} | SL: {sl}"
    )

def send_telegram_approval(text: str) -> None:
    if not BOT_TOKEN:
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": ADMIN_CHAT_ID,
        "text": text,
        "reply_markup": {
            "inline_keyboard": [
                [
                    {"text": "اعتماد ونشر", "callback_data": "approve_signal"},
                    {"text": "رفض", "callback_data": "reject_signal"},
                ]
            ]
        },
    }
    requests.post(url, json=payload, timeout=10)

@app.route("/")
def health():
    return "Frost PRO bot is running", 200

@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json(silent=True) or {}

    if WEBHOOK_SECRET and data.get("secret") != WEBHOOK_SECRET:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    symbol = str(data.get("symbol", "XAUUSD")).strip()
    side = str(data.get("side", "شراء / بيع")).strip()
    entry = str(data.get("entry", "السوق")).strip()
    tp = str(data.get("tp", "1")).strip()
    sl = str(data.get("sl", "1")).strip()
    tf = str(data.get("tf", "")).strip()

    card = build_signal_card(symbol=symbol, side=side, entry=entry, tp=tp, sl=sl, tf=tf)
    send_telegram_approval(card)
    return jsonify({"ok": True}), 200

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_CHAT_ID:
        return
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("إرسال إشارة XAUUSD تجريبية", callback_data="send_test"),
        ]
    ])
    await update.message.reply_text("Frost PRO جاهز للموافقة اليدوية.", reply_markup=keyboard)

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.from_user.id != ADMIN_CHAT_ID:
        return

    if query.data == "send_test":
        card = build_signal_card(
            symbol="XAUUSD",
            side="شراء / بيع (موافقة يدوية)",
            entry="تجريبي",
            tp="1",
            sl="1",
        )
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("اعتماد ونشر", callback_data="approve_signal"),
                InlineKeyboardButton("رفض", callback_data="reject_signal"),
            ]
        ])
        await query.message.reply_text(card, reply_markup=keyboard)

    elif query.data == "approve_signal":
        await context.bot.send_message(chat_id=CHANNEL_ID, text=query.message.text)
        await query.edit_message_text(f"تم النشر على القناة:\n\n{query.message.text}")

    elif query.data == "reject_signal":
        await query.edit_message_text("تم رفض الإشارة.")

def main():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    port = int(os.environ.get("PORT", "10000"))
    threading.Thread(
        target=lambda: app.run(host="0.0.0.0", port=port, use_reloader=False),
        daemon=True,
    ).start()

    tg_app = Application.builder().token(BOT_TOKEN).build()
    tg_app.add_handler(CommandHandler("start", start))
    tg_app.add_handler(CallbackQueryHandler(button_handler))

    tg_app.run_polling(drop_pending_updates=True, close_loop=False)

if __name__ == "__main__":
    main()
