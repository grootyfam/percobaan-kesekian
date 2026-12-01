"""
Bot Pencatatan Keuangan via Telegram
Siap deploy ke Railway / Render + dukungan database cloud (Supabase/Neon)

Environment Variables:
  BOT_TOKEN          → Token dari @BotFather (wajib)
  DATABASE_URL       → Postgres connection string (opsional, kalau kosong pakai SQLite)
  WEBHOOK_URL        → Hanya untuk Render (opsional)
  PORT               → Otomatis diisi hosting
"""

import os
import re
import csv
import io
import sqlite3
from datetime import datetime
from contextlib import contextmanager

from dotenv import load_dotenv
from telegram import Update, InputFile
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
)

load_dotenv()

# ====================== KONFIGURASI ======================
TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TOKEN") or "MASUKKAN_TOKEN_BOT_ANDA"
WEBHOOK_URL = os.getenv("WEBHOOK_URL")
PORT = int(os.getenv("PORT", 8080))
DATABASE_URL = os.getenv("DATABASE_URL")  # postgres://... dari Supabase / Neon / Railway

# Kata kunci kategori
KATEGORI = {
    "Makanan": ["makan", "makanan", "nasi", "ayam", "bakso", "mie", "kopi", "teh", "minum", "warung", "resto", "cafe", "snack", "sarapan", "gorengan", "sate", "pizza"],
    "Transportasi": ["bensin", "bbm", "grab", "gojek", "ojek", "taxi", "parkir", "tol", "bus", "kereta", "transport", "angkutan"],
    "Belanja": ["belanja", "indomaret", "alfamart", "supermarket", "tokopedia", "shopee", "baju", "celana", "sepatu", "mall"],
    "Tagihan": ["listrik", "air", "internet", "pulsa", "token", "pln", "pdam", "wifi", "tagihan", "bpjs", "cicilan"],
    "Hiburan": ["nonton", "bioskop", "game", "netflix", "spotify", "hiburan", "konser", "liburan"],
    "Kesehatan": ["obat", "dokter", "rumah sakit", "apotek", "vitamin", "klinik"],
    "Gaji": ["gaji", "salary", "upah", "honor"],
    "Pendapatan Lain": ["transfer masuk", "bonus", "hadiah", "refund", "cashback", "dividen"],
    "Lainnya": []
}

KATA_PEMASUKAN = ["gaji", "salary", "upah", "honor", "bonus", "hadiah", "refund", "cashback", "transfer masuk", "terima", "dividen"]

# ====================== DATABASE LAYER ======================
USE_POSTGRES = bool(DATABASE_URL)

def get_connection():
    if USE_POSTGRES:
        import psycopg2
        from urllib.parse import urlparse
        # Support both postgres:// and postgresql://
        url = DATABASE_URL.replace("postgres://", "postgresql://", 1)
        return psycopg2.connect(url)
    else:
        return sqlite3.connect("keuangan_telegram.db")

@contextmanager
def db():
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def init_db():
    with db() as conn:
        c = conn.cursor()
        if USE_POSTGRES:
            c.execute("""
                CREATE TABLE IF NOT EXISTS transaksi (
                    id SERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    tipe TEXT NOT NULL,
                    kategori TEXT NOT NULL,
                    jumlah BIGINT NOT NULL,
                    deskripsi TEXT,
                    tanggal TEXT NOT NULL
                )
            """)
        else:
            c.execute("""
                CREATE TABLE IF NOT EXISTS transaksi (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    tipe TEXT NOT NULL,
                    kategori TEXT NOT NULL,
                    jumlah INTEGER NOT NULL,
                    deskripsi TEXT,
                    tanggal TEXT NOT NULL
                )
            """)
        print(f"✅ Database siap ({'PostgreSQL' if USE_POSTGRES else 'SQLite'})")

def simpan_transaksi(user_id: int, tipe: str, kategori: str, jumlah: int, deskripsi: str):
    with db() as conn:
        c = conn.cursor()
        c.execute(
            "INSERT INTO transaksi (user_id, tipe, kategori, jumlah, deskripsi, tanggal) VALUES (%s, %s, %s, %s, %s, %s)"
            if USE_POSTGRES else
            "INSERT INTO transaksi (user_id, tipe, kategori, jumlah, deskripsi, tanggal) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, tipe, kategori, jumlah, deskripsi, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        )

def get_saldo(user_id: int) -> int:
    with db() as conn:
        c = conn.cursor()
        c.execute(
            "SELECT tipe, jumlah FROM transaksi WHERE user_id = %s" if USE_POSTGRES else
            "SELECT tipe, jumlah FROM transaksi WHERE user_id = ?",
            (user_id,)
        )
        rows = c.fetchall()
    saldo = 0
    for tipe, jumlah in rows:
        saldo += jumlah if tipe == "pemasukan" else -jumlah
    return saldo

def get_ringkasan(user_id: int):
    with db() as conn:
        c = conn.cursor()
        c.execute(
            """SELECT kategori, tipe, SUM(jumlah) as total
               FROM transaksi WHERE user_id = %s
               GROUP BY kategori, tipe ORDER BY total DESC"""
            if USE_POSTGRES else
            """SELECT kategori, tipe, SUM(jumlah) as total
               FROM transaksi WHERE user_id = ?
               GROUP BY kategori, tipe ORDER BY total DESC""",
            (user_id,)
        )
        return c.fetchall()

def get_riwayat(user_id: int, limit: int = 10):
    with db() as conn:
        c = conn.cursor()
        c.execute(
            """SELECT tipe, kategori, jumlah, deskripsi, tanggal
               FROM transaksi WHERE user_id = %s
               ORDER BY id DESC LIMIT %s"""
            if USE_POSTGRES else
            """SELECT tipe, kategori, jumlah, deskripsi, tanggal
               FROM transaksi WHERE user_id = ?
               ORDER BY id DESC LIMIT ?""",
            (user_id, limit)
        )
        return c.fetchall()

def get_all_transaksi(user_id: int):
    with db() as conn:
        c = conn.cursor()
        c.execute(
            """SELECT tanggal, deskripsi, tipe, kategori, jumlah
               FROM transaksi WHERE user_id = %s ORDER BY id DESC"""
            if USE_POSTGRES else
            """SELECT tanggal, deskripsi, tipe, kategori, jumlah
               FROM transaksi WHERE user_id = ? ORDER BY id DESC""",
            (user_id,)
        )
        return c.fetchall()

def hapus_terakhir(user_id: int) -> bool:
    with db() as conn:
        c = conn.cursor()
        if USE_POSTGRES:
            c.execute("SELECT id FROM transaksi WHERE user_id = %s ORDER BY id DESC LIMIT 1", (user_id,))
            row = c.fetchone()
            if row:
                c.execute("DELETE FROM transaksi WHERE id = %s", (row[0],))
                return True
        else:
            c.execute("SELECT id FROM transaksi WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,))
            row = c.fetchone()
            if row:
                c.execute("DELETE FROM transaksi WHERE id = ?", (row[0],))
                return True
    return False

# ====================== PARSER ======================
def parse_pesan(teks: str):
    teks = teks.lower().strip()

    match = re.search(r"(\d+[.,]?\d*)\s*(rb|ribu|k|jt|juta)?", teks)
    if not match:
        return None

    raw = match.group(1).replace(",", ".")
    satuan = match.group(2)

    try:
        if "." in raw and len(raw.split(".")[-1]) <= 2:
            jumlah = float(raw)
        else:
            jumlah = float(raw.replace(".", ""))
    except ValueError:
        return None

    if satuan in ("rb", "ribu", "k"):
        jumlah *= 1000
    elif satuan in ("jt", "juta"):
        jumlah *= 1_000_000

    jumlah = int(round(jumlah))

    deskripsi = re.sub(r"\d+[.,]?\d*\s*(rb|ribu|k|jt|juta)?", "", teks).strip()
    if not deskripsi:
        deskripsi = "Tanpa deskripsi"
    deskripsi = deskripsi[0].upper() + deskripsi[1:] if deskripsi else deskripsi

    tipe = "pengeluaran"
    for kata in KATA_PEMASUKAN:
        if kata in teks:
            tipe = "pemasukan"
            break

    kategori = "Lainnya"
    for kat, keywords in KATEGORI.items():
        for kw in keywords:
            if kw in teks:
                kategori = kat
                break
        if kategori != "Lainnya":
            break

    return {
        "tipe": tipe,
        "kategori": kategori,
        "jumlah": jumlah,
        "deskripsi": deskripsi
    }

# ====================== HANDLERS ======================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "Halo! 👋 Saya bot pencatat keuangan.\n\n"
        "*Cara mencatat:*\n"
        "• `makan 45000`\n"
        "• `gaji 8.5jt`\n"
        "• `bensin 75rb`\n"
        "• `belanja indomaret 125000`\n\n"
        "*Perintah:*\n"
        "/saldo — lihat saldo\n"
        "/ringkasan — ringkasan kategori\n"
        "/riwayat — 10 transaksi terakhir\n"
        "/insight — analisis AI sederhana\n"
        "/export — unduh data CSV\n"
        "/hapus — hapus transaksi terakhir\n"
        "/bantuan — bantuan lengkap"
    )
    await update.message.reply_text(text, parse_mode="Markdown")

async def bantuan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await start(update, context)

async def saldo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    s = get_saldo(user_id)
    emoji = "✅" if s >= 0 else "⚠️"
    await update.message.reply_text(
        f"{emoji} *Saldo saat ini:* Rp {s:,}".replace(",", "."),
        parse_mode="Markdown"
    )

async def ringkasan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    data = get_ringkasan(user_id)

    if not data:
        await update.message.reply_text("Belum ada transaksi.")
        return

    teks = "📊 *Ringkasan Kategori:*\n\n"
    for kategori, tipe, total in data:
        tanda = "+" if tipe == "pemasukan" else "-"
        teks += f"• {kategori} ({tipe}): {tanda}Rp {total:,}\n".replace(",", ".")
    await update.message.reply_text(teks, parse_mode="Markdown")

async def riwayat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    data = get_riwayat(user_id)

    if not data:
        await update.message.reply_text("Belum ada transaksi.")
        return

    teks = "📝 *10 Transaksi Terakhir:*\n\n"
    for tipe, kategori, jumlah, deskripsi, tanggal in data:
        tanda = "+" if tipe == "pemasukan" else "-"
        teks += f"{tanda}Rp {jumlah:,} | {kategori}\n_{deskripsi}_ • {tanggal}\n\n".replace(",", ".")
    await update.message.reply_text(teks, parse_mode="Markdown")

async def insight(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    data = get_ringkasan(user_id)
    saldo = get_saldo(user_id)

    if not data:
        await update.message.reply_text("Belum ada data untuk dianalisis.")
        return

    pengeluaran = {}
    total_pengeluaran = 0
    total_pemasukan = 0

    for kategori, tipe, total in data:
        if tipe == "pengeluaran":
            pengeluaran[kategori] = total
            total_pengeluaran += total
        else:
            total_pemasukan += total

    teks = "🤖 *AI Insight*\n\n"

    if saldo < 0:
        teks += f"⚠️ Pengeluaran melebihi pemasukan sebesar *Rp {abs(saldo):,}*.\n\n".replace(",", ".")
    else:
        teks += f"✅ Saldo positif *Rp {saldo:,}*. Pertahankan!\n\n".replace(",", ".")

    if pengeluaran:
        top = max(pengeluaran.items(), key=lambda x: x[1])
        persentase = round((top[1] / total_pengeluaran) * 100) if total_pengeluaran else 0
        teks += f"📊 Pengeluaran terbesar: *{top[0]}* ({persentase}%)\n"

        if top[0] == "Makanan" and persentase > 40:
            teks += "💡 Saran: Coba masak di rumah lebih sering.\n"
        elif top[0] == "Transportasi" and persentase > 30:
            teks += "💡 Saran: Pertimbangkan transportasi umum atau carpool.\n"
        elif top[0] == "Hiburan" and persentase > 25:
            teks += "💡 Saran: Tetapkan budget hiburan bulanan.\n"

    teks += f"\n📌 Total pemasukan: Rp {total_pemasukan:,}\n".replace(",", ".")
    teks += f"📌 Total pengeluaran: Rp {total_pengeluaran:,}".replace(",", ".")

    await update.message.reply_text(teks, parse_mode="Markdown")

async def export_csv(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    rows = get_all_transaksi(user_id)

    if not rows:
        await update.message.reply_text("Belum ada data untuk diekspor.")
        return

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Tanggal", "Deskripsi", "Tipe", "Kategori", "Jumlah"])
    for row in rows:
        writer.writerow(row)

    output.seek(0)
    await update.message.reply_document(
        document=InputFile(io.BytesIO(output.getvalue().encode()), filename="keuangan.csv"),
        caption="📁 Data transaksi kamu"
    )

async def hapus(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if hapus_terakhir(user_id):
        await update.message.reply_text("✅ Transaksi terakhir berhasil dihapus.")
    else:
        await update.message.reply_text("Tidak ada transaksi yang bisa dihapus.")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    teks = update.message.text

    hasil = parse_pesan(teks)
    if not hasil:
        await update.message.reply_text(
            "Format tidak dikenali.\n\n"
            "Contoh yang benar:\n"
            "`makan 45000`\n"
            "`gaji 8.5jt`\n"
            "`bensin 75rb`\n"
            "`belanja indomaret 125000`",
            parse_mode="Markdown"
        )
        return

    simpan_transaksi(
        user_id=user_id,
        tipe=hasil["tipe"],
        kategori=hasil["kategori"],
        jumlah=hasil["jumlah"],
        deskripsi=hasil["deskripsi"]
    )

    tanda = "+" if hasil["tipe"] == "pemasukan" else "-"
    await update.message.reply_text(
        f"✅ *Tercatat!*\n\n"
        f"Tipe      : {hasil['tipe'].capitalize()}\n"
        f"Kategori  : {hasil['kategori']}\n"
        f"Jumlah    : {tanda}Rp {hasil['jumlah']:,}\n"
        f"Deskripsi : {hasil['deskripsi']}".replace(",", "."),
        parse_mode="Markdown"
    )

# ====================== MAIN ======================
def main():
    if not TOKEN or TOKEN.startswith("MASUKKAN"):
        print("❌ Error: BOT_TOKEN belum di-set!")
        return

    init_db()
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("bantuan", bantuan))
    app.add_handler(CommandHandler("saldo", saldo))
    app.add_handler(CommandHandler("ringkasan", ringkasan))
    app.add_handler(CommandHandler("riwayat", riwayat))
    app.add_handler(CommandHandler("insight", insight))
    app.add_handler(CommandHandler("export", export_csv))
    app.add_handler(CommandHandler("hapus", hapus))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    if WEBHOOK_URL:
        print(f"🚀 Mode WEBHOOK → {WEBHOOK_URL}")
        app.run_webhook(
            listen="0.0.0.0",
            port=PORT,
            url_path=TOKEN,
            webhook_url=f"{WEBHOOK_URL}/{TOKEN}"
        )
    else:
        print("🤖 Mode POLLING (cocok untuk Railway / lokal)")
        app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
