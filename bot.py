import os
import sqlite3
import logging
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, MessageHandler, CommandHandler, filters, ContextTypes, CallbackQueryHandler
import anthropic
 
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
 
BOT_TOKEN = os.environ.get("BOT_TOKEN")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
DB_PATH = "messages.db"
 
# ── Base de datos ──────────────────────────────────────────────
 
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT,
            first_name TEXT,
            chat_id INTEGER NOT NULL,
            text TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()
 
def save_message(user_id, username, first_name, chat_id, text):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "INSERT INTO messages (user_id, username, first_name, chat_id, text) VALUES (?, ?, ?, ?, ?)",
        (user_id, username or "", first_name or "Anónimo", chat_id, text or "")
    )
    conn.commit()
    conn.close()
 
def get_top(chat_id, since: datetime, limit=10):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        SELECT first_name, username, COUNT(*) as total
        FROM messages
        WHERE chat_id = ? AND timestamp >= ?
        GROUP BY user_id
        ORDER BY total DESC
        LIMIT ?
    """, (chat_id, since.strftime("%Y-%m-%d %H:%M:%S"), limit))
    rows = c.fetchall()
    conn.close()
    return rows
 
def get_total(chat_id, since: datetime):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        SELECT COUNT(*) FROM messages
        WHERE chat_id = ? AND timestamp >= ?
    """, (chat_id, since.strftime("%Y-%m-%d %H:%M:%S")))
    total = c.fetchone()[0]
    conn.close()
    return total
 
def get_messages_text(chat_id, since: datetime):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        SELECT first_name, text, timestamp
        FROM messages
        WHERE chat_id = ? AND timestamp >= ? AND text != ''
        ORDER BY timestamp ASC
    """, (chat_id, since.strftime("%Y-%m-%d %H:%M:%S")))
    rows = c.fetchall()
    conn.close()
    return rows
 
def escape(text):
    """Escapa caracteres especiales para Markdown de Telegram"""
    chars = ['_', '*', '[', ']', '(', ')', '~', '`', '>', '#', '+', '-', '=', '|', '{', '}', '.', '!']
    for c in chars:
        text = text.replace(c, f'\\{c}')
    return text
 
# ── Handlers ───────────────────────────────────────────────────
 
async def track_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.from_user:
        return
    user = msg.from_user
    save_message(
        user_id=user.id,
        username=user.username,
        first_name=user.first_name,
        chat_id=msg.chat_id,
        text=msg.text or ""
    )
 
def build_ranking(title, rows, total):
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"📊 {title}\n"]
    for i, (first_name, username, count) in enumerate(rows):
        medal = medals[i] if i < 3 else f"{i+1}."
        name = f"@{username}" if username else first_name
        lines.append(f"{medal} {name} • {count}")
    lines.append(f"\n✉️ Mensajes totales: {total}")
    return "\n".join(lines)
 
async def top_hoy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    since = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    rows = get_top(update.effective_chat.id, since)
    total = get_total(update.effective_chat.id, since)
    if not rows:
        await update.message.reply_text("Aún no hay mensajes registrados hoy.")
        return
    text = build_ranking("Clasificación de hoy", rows, total)
    await update.message.reply_text(text)
 
async def top_semana(update: Update, context: ContextTypes.DEFAULT_TYPE):
    since = datetime.utcnow() - timedelta(days=7)
    rows = get_top(update.effective_chat.id, since)
    total = get_total(update.effective_chat.id, since)
    if not rows:
        await update.message.reply_text("Aún no hay mensajes registrados esta semana.")
        return
    text = build_ranking("Clasificación semanal", rows, total)
    await update.message.reply_text(text)
 
async def top_general(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [
            InlineKeyboardButton("📅 Hoy", callback_data="top_hoy"),
            InlineKeyboardButton("📆 Semana", callback_data="top_semana"),
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text("¿Qué ranking quieres ver?", reply_markup=reply_markup)
 
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
 
    if query.data == "top_hoy":
        since = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        title = "Clasificación de hoy"
    else:
        since = datetime.utcnow() - timedelta(days=7)
        title = "Clasificación semanal"
 
    rows = get_top(chat_id, since)
    total = get_total(chat_id, since)
 
    if not rows:
        await query.edit_message_text("Aún no hay mensajes en este período.")
        return
 
    text = build_ranking(title, rows, total)
    await query.edit_message_text(text)
 
async def resumen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("⏳ Generando resumen del día, un momento...")
 
    since = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    rows = get_messages_text(update.effective_chat.id, since)
 
    if not rows:
        await update.message.reply_text("No hay mensajes suficientes hoy para generar un resumen.")
        return
 
    transcript = "\n".join([f"{name}: {text}" for name, text, ts in rows])
 
    if len(transcript) > 8000:
        transcript = transcript[-8000:]
 
    try:
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        message = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=1024,
            messages=[
                {
                    "role": "user",
                    "content": f"""Eres el asistente de la comunidad EvoxVerse.
Analiza los siguientes mensajes del grupo de hoy y genera un resumen conciso en español con:
- Los temas principales que se discutieron
- Puntos importantes o anuncios
- Preguntas frecuentes que surgieron
 
Sé breve, claro y útil. Máximo 300 palabras.
 
Mensajes del día:
{transcript}"""
                }
            ]
        )
        resumen_text = f"📋 Resumen del día\n\n{message.content[0].text}"
        await update.message.reply_text(resumen_text)
 
    except Exception as e:
        logger.error(f"Error generando resumen: {e}")
        await update.message.reply_text("❌ Hubo un error generando el resumen. Intenta de nuevo.")
 
# ── Main ───────────────────────────────────────────────────────
 
def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()
 
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, track_message))
    app.add_handler(CommandHandler("top", top_general))
    app.add_handler(CommandHandler("tophoy", top_hoy))
    app.add_handler(CommandHandler("topsemana", top_semana))
    app.add_handler(CommandHandler("resumen", resumen))
    app.add_handler(CallbackQueryHandler(button_handler))
 
    logger.info("Bot iniciado...")
    app.run_polling()
 
if __name__ == "__main__":
    main()
