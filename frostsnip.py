import asyncio
import os
import threading
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ADMIN_CHAT_ID = int(os.environ.get("ADMIN_CHAT_ID", "6397207185"))
CHANNEL_ID = int(os.environ.get("CHANNEL_ID", "-1004339321608"))

app = Flask(__name__)

@app.route("/")
def health():
    return "Frost PRO bot is running", 200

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
        card = (
            "Frost PRO | XAUUSD\n"
            "النوع: شراء / بيع (موافقة يدوية)\n"
            "\u200eTP: 1 | SL: 1"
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
