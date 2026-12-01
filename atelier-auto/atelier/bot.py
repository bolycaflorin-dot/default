"""Botul de Telegram: primește poze, PDF-uri și mesaje și le trimite asistentului."""

from __future__ import annotations

import logging
import shutil
import uuid
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import anthropic
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .ai import AnalizaPoza, Assistant
from .config import Config
from .db import Database, vehicle_card
from .tools import ChatState, ToolBox
from .util import format_plate, is_valid_vin, looks_like_plate, normalize_vin, split_message

log = logging.getLogger(__name__)

HELP = """\
🔧 Asistentul atelierului

📷 Poză cu talonul → salvez mașina în baza de date
🔢 Scrie numărul (ex. BH12ABC) → fișa și istoricul mașinii
🛢 „ulei”, „antigel”, „date tehnice” → pentru mașina curentă
⚠️ Coduri de eroare (ex. P0401) sau poză cu ecranul testerului → ce înseamnă și ce verifici
📄 Raportul PDF din Launch (Share → Telegram) → îl citesc și salvez codurile
🔩 „îmi trebuie plăcuțe și discuri față” → lista de piese cu link de căutare
📝 Orice notiță („am schimbat ambreiajul, 187000 km”) → o pun în fișă

Comenzi:
/piese – piesele de comandat
/curent – mașina curentă
/nou – golesc conversația (începi cu altă mașină)
/backup – fac backup acum
/id – ID-ul tău de Telegram"""


def _api_reason(e: Exception) -> str:
    """Motivul scurt al unei erori API (ex. credit insuficient), fără detalii tehnice."""
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        msg = (body.get("error") or {}).get("message")
        if msg:
            return str(msg)[:300]
    return (getattr(e, "message", None) or type(e).__name__)[:300]


class AtelierBot:
    def __init__(self, config: Config):
        self.config = config
        self.db = Database(config.db_path)
        self.toolbox = ToolBox(self.db, config.bardi_search_url)
        self.assistant = Assistant(anthropic.AsyncAnthropic(), config.model, self.toolbox)
        self.states: dict[int, ChatState] = {}
        config.photos_dir.mkdir(parents=True, exist_ok=True)

    # --------------------------------------------------------------- utilitare
    def state(self, chat_id: int) -> ChatState:
        return self.states.setdefault(chat_id, ChatState())

    def allowed(self, update: Update) -> bool:
        user = update.effective_user
        return bool(user and user.id in self.config.allowed_user_ids)

    def _save_photo(self, data: bytes, ext: str = "jpg") -> Path:
        folder = self.config.photos_dir / datetime.now().strftime("%Y-%m")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}.{ext}"
        path.write_bytes(data)
        return path

    async def _reply(self, update: Update, text: str, markup=None) -> None:
        chunks = split_message(text)
        for i, chunk in enumerate(chunks):
            await update.effective_message.reply_text(
                chunk, reply_markup=markup if i == len(chunks) - 1 else None,
                disable_web_page_preview=True,
            )

    def _action_buttons(self, state: ChatState) -> InlineKeyboardMarkup | None:
        rows = []
        seen = set()
        for kind, ref in state.ui_actions:
            if (kind, ref) in seen:
                continue
            seen.add((kind, ref))
            if kind == "confirm_tehnic":
                rows.append([InlineKeyboardButton("✅ Confirm datele tehnice",
                                                  callback_data=f"td_ok:{ref}")])
        state.ui_actions.clear()
        return InlineKeyboardMarkup(rows) if rows else None

    async def _ask_assistant(self, update: Update, context: ContextTypes.DEFAULT_TYPE,
                             text: str, **attachments) -> None:
        chat_id = update.effective_chat.id
        state = self.state(chat_id)
        await context.bot.send_chat_action(chat_id, ChatAction.TYPING)
        try:
            answer = await self.assistant.run_turn(state, text, **attachments)
        except anthropic.RateLimitError:
            answer = "⏳ Prea multe cereri deodată. Mai încearcă peste un minut."
        except anthropic.AuthenticationError:
            answer = "⚠️ Cheia API Claude nu e validă. Verifică ANTHROPIC_API_KEY în .env."
        except anthropic.APIStatusError as e:
            log.exception("Eroare API")
            answer = (f"⚠️ Eroare la serviciul AI ({e.status_code}): {_api_reason(e)}\n"
                      "Dacă e vorba de credit, verifică soldul în consola Claude (Billing).")
        except anthropic.APIConnectionError:
            answer = "📡 Nu am internet sau serviciul AI nu răspunde. Mai încearcă puțin mai târziu."
        await self._reply(update, answer, self._action_buttons(state))

    # ----------------------------------------------------------------- comenzi
    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self.allowed(update):
            await update.effective_message.reply_text(
                "⛔ Acces neautorizat.\n"
                f"ID-ul tău de Telegram este: {update.effective_user.id}\n"
                "Adaugă-l în fișierul .env la ALLOWED_USER_IDS și repornește botul.")
            return
        await self._reply(update, HELP)

    async def cmd_id(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.effective_message.reply_text(f"ID-ul tău: {update.effective_user.id}")

    async def cmd_nou(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        self.states[update.effective_chat.id] = ChatState()
        await update.effective_message.reply_text("🆕 Am golit conversația. Ce mașină urmează?")

    async def cmd_curent(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        vid = self.state(update.effective_chat.id).vehicle_id
        v = self.db.get_vehicle(vid) if vid else None
        await self._reply(update, vehicle_card(v) if v else
                          "Nicio mașină selectată. Trimite poza talonului sau numărul.")

    async def cmd_piese(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        rows = self.db.pending_parts()
        if not rows:
            await update.effective_message.reply_text("✅ Nu ai piese de comandat.")
            return
        lines = ["🔩 Piese de comandat:"]
        current = None
        for r in rows:
            car = f"{r['marca'] or ''} {r['model'] or ''} {format_plate(r['nr_inmatriculare'])}"
            if car != current:
                lines.append(f"\n🚗 {car.strip()}")
                current = car
            lines.append(f"• {r['denumire']}" + (f" – {r['detalii']}" if r["detalii"] else ""))
        lines.append("\nScrie-mi „am comandat piesele la …” ca să le marchez.")
        await self._reply(update, "\n".join(lines))

    async def cmd_backup(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        try:
            path = self.run_backup()
            await update.effective_message.reply_text(f"💾 Backup făcut: {path}")
        except Exception as e:  # noqa: BLE001 - raportăm orice problemă omului
            log.exception("Backup eșuat")
            await update.effective_message.reply_text(f"⚠️ Backup eșuat: {e}")

    # ----------------------------------------------------------------- mesaje
    async def on_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        text = (update.effective_message.text or "").strip()
        state = self.state(update.effective_chat.id)

        # Număr de înmatriculare sau VIN simplu: răspuns instant, fără AI.
        if looks_like_plate(text) or is_valid_vin(text):
            found = self.db.find_vehicles(text)
            exact = [v for v in found if v["nr_inmatriculare"] == normalize_vin(text)
                     or v["vin"] == normalize_vin(text)]
            if exact:
                v = exact[0]
                state.vehicle_id = v["id"]
                hist = self.db.history(v["id"], limit=5)
                lines = [vehicle_card(v)]
                if hist["notite"]:
                    lines.append("\n📝 Ultimele lucrări:")
                    lines += [f"• {n['data'][:10]}: {n['text']}" for n in hist["notite"]]
                if hist["coduri_eroare"]:
                    lines.append("\n⚠️ Coduri:")
                    lines += [f"• {c['data'][:10]} {c['cod']}"
                              + (f" → {c['rezolvare']}" if c["rezolvare"] else "")
                              for c in hist["coduri_eroare"]]
                lines.append("\n✅ E mașina curentă. Ce îi facem?")
                await self._reply(update, "\n".join(lines))
                return
            if looks_like_plate(text):
                await self._reply(update, f"Nu am {format_plate(text)} în baza de date. "
                                          "Trimite-mi o poză cu talonul și o adaug.")
                return

        await self._ask_assistant(update, context, text)

    async def on_photo(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        msg = update.effective_message
        tg_file = await (msg.photo[-1] if msg.photo else msg.document).get_file()
        data = bytes(await tg_file.download_as_bytearray())
        media_type = (msg.document.mime_type if msg.document else None) or "image/jpeg"
        if len(data) > 5 * 1024 * 1024 or media_type not in (
                "image/jpeg", "image/png", "image/webp", "image/gif"):
            await msg.reply_text("Imaginea e prea mare sau într-un format necunoscut. "
                                 "Trimite-o ca poză obișnuită (nu ca fișier).")
            return
        caption = msg.caption or ""
        await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)

        try:
            analysis = await self.assistant.analyze_photo(data, media_type, caption)
        except anthropic.APIError as e:
            log.exception("Analiza pozei a eșuat")
            await msg.reply_text(f"⚠️ Nu am putut citi poza: {_api_reason(e)}")
            return

        if analysis and analysis.tip == "talon" and analysis.talon:
            path = self._save_photo(data, "png" if media_type == "image/png" else "jpg")
            context.chat_data["talon"] = {"date": analysis.talon.model_dump(), "poza": str(path)}
            await self._reply(update, self._talon_summary(analysis), InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ Salvează", callback_data="talon_ok"),
                InlineKeyboardButton("❌ Anulează", callback_data="talon_no"),
            ]]))
            return

        if analysis and analysis.tip == "coduri_eroare" and analysis.coduri:
            codes = ", ".join(f"{c.cod} ({c.descriere})" if c.descriere else c.cod
                              for c in analysis.coduri)
            text = f"Coduri citite din poza testerului: {codes}. {caption}".strip()
            await self._ask_assistant(update, context, text)
            return

        # Altă poză: o dăm asistentului așa cum e.
        await self._ask_assistant(update, context, caption or "Ce vezi în poza asta?",
                                  image=data, image_type=media_type)

    async def on_pdf(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        msg = update.effective_message
        if msg.document.file_size and msg.document.file_size > 20 * 1024 * 1024:
            await msg.reply_text("Fișierul e prea mare (max. 20 MB).")
            return
        data = bytes(await (await msg.document.get_file()).download_as_bytearray())
        text = msg.caption or ("Ăsta e un raport de diagnoză. Extrage codurile de eroare, "
                               "interpretează-le pentru mașina asta și salvează-le.")
        await self._ask_assistant(update, context, text, pdf=data)

    async def on_voice(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.effective_message.reply_text(
            "🎤 Mesajele vocale nu le pot asculta încă. Apasă microfonul de pe TASTATURĂ "
            "(dictare) și îți transformă vorbele în text. Pe acela îl înțeleg.")

    # ----------------------------------------------------------------- butoane
    async def on_button(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        if not self.allowed(update):
            return
        state = self.state(update.effective_chat.id)
        data = query.data or ""

        if data == "talon_no":
            context.chat_data.pop("talon", None)
            await query.edit_message_reply_markup(None)
            await query.message.reply_text("❌ Anulat. Poți trimite altă poză.")

        elif data == "talon_ok":
            pending = context.chat_data.pop("talon", None)
            await query.edit_message_reply_markup(None)
            if not pending:
                await query.message.reply_text("Nu mai am datele talonului. Trimite poza din nou.")
                return
            t = pending["date"]
            record = {k: t.get(k) for k in (
                "nr_inmatriculare", "vin", "marca", "model", "tip_varianta", "an_fabricatie",
                "data_prima_inmatriculare", "cilindree_cm3", "putere_kw", "combustibil",
                "proprietar")}
            record["poza_talon"] = pending["poza"]
            vid, existed = self.db.upsert_vehicle(record)
            v = self.db.get_vehicle(vid)
            if t.get("cod_motor_probabil") and not v.get("cod_motor_confirmat"):
                self.db.update_vehicle(vid, cod_motor=t["cod_motor_probabil"].upper(),
                                       cod_motor_confirmat=0)
                v = self.db.get_vehicle(vid)
            state.vehicle_id = vid
            head = "🔁 Mașină existentă, am actualizat datele." if existed else "✅ Mașină nouă salvată."
            text = f"{head}\n\n{vehicle_card(v)}"
            markup = None
            if v.get("cod_motor") and not v.get("cod_motor_confirmat"):
                text += (f"\n\nMotorul e probabil {v['cod_motor']}. E corect? "
                         "Dacă nu, scrie-mi „motor XXX”.")
                markup = InlineKeyboardMarkup([[InlineKeyboardButton(
                    f"✅ Da, e {v['cod_motor']}", callback_data=f"motor_ok:{vid}")]])
            else:
                text += "\n\nCâți km are și ce problemă are?"
            await self._reply(update, text, markup)

        elif data.startswith("motor_ok:"):
            vid = int(data.split(":", 1)[1])
            self.db.update_vehicle(vid, cod_motor_confirmat=1)
            await query.edit_message_reply_markup(None)
            await query.message.reply_text("✅ Motor confirmat. Câți km are și ce problemă are?")

        elif data.startswith("td_ok:"):
            row = self.db.verify_tech_data(int(data.split(":", 1)[1]))
            await query.edit_message_reply_markup(None)
            if row:
                await query.message.reply_text(
                    f"✅ Date tehnice confirmate pentru {row['descriere']}. "
                    "Data viitoare le dau direct din baza atelierului.")

    @staticmethod
    def _talon_summary(a: AnalizaPoza) -> str:
        t = a.talon
        rows = [
            ("Nr.", format_plate(t.nr_inmatriculare) if t.nr_inmatriculare else None),
            ("Marca", t.marca), ("Model", t.model), ("Tip", t.tip_varianta),
            ("An", t.an_fabricatie), ("Prima înmatr.", t.data_prima_inmatriculare),
            ("VIN", t.vin), ("Cilindree", f"{t.cilindree_cm3} cm³" if t.cilindree_cm3 else None),
            ("Putere", f"{t.putere_kw} kW" if t.putere_kw else None),
            ("Combustibil", t.combustibil), ("Proprietar", t.proprietar),
            ("Motor (probabil)", t.cod_motor_probabil),
        ]
        lines = ["📄 Am citit talonul:"]
        lines += [f"{k}: {v}" for k, v in rows if v]
        if t.vin and not is_valid_vin(t.vin):
            lines.append("⚠️ VIN-ul nu pare complet (trebuie 17 caractere). Verifică-l.")
        missing = [k for k, v in rows[:8] if not v and k not in ("Tip", "An", "Prima înmatr.")]
        if missing:
            lines.append(f"⚠️ Nu am putut citi: {', '.join(missing)}")
        lines.append("\nSalvez?")
        return "\n".join(lines)

    # ------------------------------------------------------------------ backup
    def run_backup(self) -> Path:
        if not self.config.backup_dir:
            raise RuntimeError("BACKUP_DIR nu e setat în .env")
        dest_dir = self.config.backup_dir
        stamp = datetime.now().strftime("%Y-%m-%d")
        db_copy = self.db.backup_to(dest_dir / "baza" / f"atelier-{stamp}.db")
        # Păstrăm ultimele 30 de copii ale bazei.
        copies = sorted((dest_dir / "baza").glob("atelier-*.db"))
        for old in copies[:-30]:
            old.unlink(missing_ok=True)
        shutil.copytree(self.config.photos_dir, dest_dir / "poze", dirs_exist_ok=True)
        return db_copy

    async def job_backup(self, context: ContextTypes.DEFAULT_TYPE):
        try:
            path = self.run_backup()
            log.info("Backup zilnic: %s", path)
        except Exception:  # noqa: BLE001
            log.exception("Backup zilnic eșuat")
            for uid in self.config.allowed_user_ids:
                try:
                    await context.bot.send_message(uid, "⚠️ Backup-ul de azi a eșuat. "
                                                        "E conectat discul de backup?")
                except Exception:  # noqa: BLE001
                    pass

    # -------------------------------------------------------------- pornire
    def build_application(self) -> Application:
        app = Application.builder().token(self.config.telegram_token).build()

        guard = filters.User(user_id=list(self.config.allowed_user_ids)) \
            if self.config.allowed_user_ids else filters.User(user_id=[])

        app.add_handler(CommandHandler(["start", "ajutor", "help"], self.cmd_start))
        app.add_handler(CommandHandler("id", self.cmd_id))
        app.add_handler(CommandHandler("nou", self.cmd_nou, filters=guard))
        app.add_handler(CommandHandler("curent", self.cmd_curent, filters=guard))
        app.add_handler(CommandHandler("piese", self.cmd_piese, filters=guard))
        app.add_handler(CommandHandler("backup", self.cmd_backup, filters=guard))
        app.add_handler(MessageHandler(guard & (filters.PHOTO | filters.Document.IMAGE),
                                       self.on_photo))
        app.add_handler(MessageHandler(guard & filters.Document.PDF, self.on_pdf))
        app.add_handler(MessageHandler(guard & (filters.VOICE | filters.AUDIO), self.on_voice))
        app.add_handler(MessageHandler(guard & filters.TEXT & ~filters.COMMAND, self.on_text))
        app.add_handler(CallbackQueryHandler(self.on_button))
        # Oricine altcineva primește doar mesajul cu ID-ul (prin /start).
        app.add_handler(MessageHandler(~guard, self.cmd_start))

        if self.config.backup_dir and app.job_queue:
            app.job_queue.run_daily(self.job_backup, time(hour=self.config.backup_hour, tzinfo=ZoneInfo("Europe/Bucharest")))
        return app
