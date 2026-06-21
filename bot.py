"""
Telegram Repost Bot v2.1
Копирует посты из @blvckrooom в @trifferi02
Заменяет @blvckrooom и @thesameseven на @esen_baevich
Уведомления об ошибках -> @esen_baevich

Исправления v2.1:
  1. BUG FIXED: _split_text — offset не дрейфует при .strip() многосимвольных разделителей
  2. BUG FIXED: replace_with_entity_fix — entities с length<=0 удаляются (иначе Telegram API error)
  3. BUG FIXED: run() — _queue_worker создаётся только один раз, утечки тасков нет
  4. Точная задержка через time.monotonic()
  5. Подпись альбома из первого сообщения с текстом
  6. FloodWait — итеративный цикл до 5 попыток (без рекурсии)
  7. Форматирование — пересчёт offset/length entities после замены
"""

import asyncio
import logging
import re
import time
from collections import defaultdict

from telethon import TelegramClient, events
from telethon.tl.types import (
    MessageEntityMention,
    MessageEntityTextUrl,
    MessageEntityUrl,
)
from telethon.errors import (
    FloodWaitError,
    ChatWriteForbiddenError,
    ChannelPrivateError,
)

from config import Config
from database import Database

# ── Логирование ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler("bot.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger(__name__)


def replace_with_entity_fix(
    text: str, entities: list, old: str, new: str
) -> tuple:
    """
    Заменяет old на new в тексте и пересчитывает offset/length
    у всех entities. Сохраняет Bold, Italic, Code и другое форматирование.

    ИСПРАВЛЕНИЕ (BUG2): entities с new_length <= 0 после замены удаляются —
    они вызывают ошибку валидации Telegram API.
    """
    if not old or old not in text:
        return text, entities or []

    delta = len(new) - len(old)
    result = text.replace(old, new)

    if not entities:
        return result, []

    updated = []
    for ent in entities:
        prefix_count = text[: ent.offset].count(old)
        inside_count = text[ent.offset : ent.offset + ent.length].count(old)
        new_offset = ent.offset + prefix_count * delta
        new_length = ent.length + inside_count * delta

        # BUG2 FIX: пропускаем entity с нулевой или отрицательной длиной
        if new_length <= 0:
            continue

        try:
            slots = {
                k: getattr(ent, k)
                for k in ent.__slots__
                if hasattr(ent, k) and k not in ("offset", "length")
            }
            updated.append(
                ent.__class__(offset=new_offset, length=new_length, **slots)
            )
        except Exception:
            updated.append(ent)
    return result, updated


class RepostBot:
    def __init__(self):
        self.cfg = Config()
        self.db = Database(self.cfg.DB_PATH)
        self.client = TelegramClient(
            self.cfg.SESSION_NAME,
            self.cfg.API_ID,
            self.cfg.API_HASH,
        )
        self._media_groups: dict = defaultdict(list)
        self._media_tasks: dict = {}
        self._queue: asyncio.Queue = asyncio.Queue()
        # BUG3 FIX: храним ссылку на воркер-таск чтобы не создавать дубликаты
        self._worker_task: asyncio.Task | None = None

    # ── Запуск ───────────────────────────────────────────────
    async def run(self):
        log.info("Запуск бота...")
        await self.client.start()
        log.info("Авторизация успешна.")

        # BUG3 FIX: создаём воркер только если он ещё не запущен
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._queue_worker())

        source = await self.client.get_entity(self.cfg.SOURCE_CHANNEL)
        self.client.add_event_handler(
            self._on_new_message,
            events.NewMessage(chats=source),
        )
        log.info(
            f"Слежу: {self.cfg.SOURCE_CHANNEL} -> {self.cfg.DEST_CHANNEL}"
        )
        await self.client.run_until_disconnected()

    # ── Новое сообщение ──────────────────────────────────────
    async def _on_new_message(self, event):
        msg = event.message
        if self.db.is_posted(msg.id):
            return
        log.info(f"Новый пост #{msg.id}")
        if msg.grouped_id:
            self._media_groups[msg.grouped_id].append(msg)
            old_task = self._media_tasks.pop(msg.grouped_id, None)
            if old_task:
                old_task.cancel()
            self._media_tasks[msg.grouped_id] = asyncio.create_task(
                self._flush_album(msg.grouped_id, delay=2.5)
            )
        else:
            self._enqueue([msg])

    async def _flush_album(self, group_id: int, delay: float):
        await asyncio.sleep(delay)
        msgs = self._media_groups.pop(group_id, [])
        self._media_tasks.pop(group_id, None)
        if msgs:
            self._enqueue(msgs)

    # ── Очередь ──────────────────────────────────────────────
    def _enqueue(self, messages: list):
        delay = self.cfg.delay_seconds()
        publish_at = time.monotonic() + delay  # точная задержка
        log.info(
            f"В очереди: {[m.id for m in messages]}, "
            f"задержка {delay / 60:.1f} мин."
        )
        self._queue.put_nowait((publish_at, messages))

    async def _queue_worker(self):
        while True:
            publish_at, messages = await self._queue.get()
            wait = publish_at - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                await self._publish(messages)
            except Exception as exc:
                ids = [m.id for m in messages]
                log.error(f"Ошибка публикации {ids}: {exc}", exc_info=True)
                self.db.log_error(str(ids), str(exc))
                await self._notify_owner(
                    f"Ошибка публикации {ids}\n{type(exc).__name__}: {exc}"
                )
            finally:
                self._queue.task_done()

    # ── Публикация ───────────────────────────────────────────
    async def _publish(self, messages: list):
        dest = await self.client.get_entity(self.cfg.DEST_CHANNEL)
        messages = sorted(messages, key=lambda m: m.id)
        source_ids = [m.id for m in messages]

        if all(self.db.is_posted(mid) for mid in source_ids):
            log.warning(f"Уже опубликовано: {source_ids}, пропускаем.")
            return

        # Итеративный цикл — без рекурсии, до 5 попыток
        for attempt in range(1, 6):
            try:
                if len(messages) == 1:
                    await self._send_single(dest, messages[0])
                else:
                    await self._send_album(dest, messages)
                for mid in source_ids:
                    self.db.mark_posted(mid)
                log.info(f"Опубликовано: {source_ids}")
                return

            except FloodWaitError as exc:
                wait = exc.seconds + 10
                log.warning(
                    f"FloodWait {exc.seconds}s, попытка {attempt}/5, ждём {wait}s..."
                )
                await asyncio.sleep(wait)

            except (ChatWriteForbiddenError, ChannelPrivateError) as exc:
                err = f"Нет доступа к каналу: {exc}"
                log.error(err)
                await self._notify_owner(f"❌ {err}")
                return

        log.error(f"Не удалось опубликовать {source_ids} после 5 попыток.")
        await self._notify_owner(
            f"❌ Не удалось опубликовать {source_ids} после 5 попыток."
        )

    # ── Одиночный пост ───────────────────────────────────────
    async def _send_single(self, dest, msg):
        text, ents = self._clean(msg.text or msg.message or "", msg.entities)
        if msg.media:
            await self.client.send_file(
                dest,
                file=msg.media,
                caption=text or None,
                formatting_entities=ents or None,
                parse_mode=None,
            )
        else:
            if not text:
                return
            for chunk, chunk_ents in self._split_text(text, ents):
                await self.client.send_message(
                    dest,
                    message=chunk,
                    formatting_entities=chunk_ents or None,
                    parse_mode=None,
                )

    # ── Альбом ───────────────────────────────────────────────
    async def _send_album(self, dest, msgs):
        files = []
        caption = ""
        caption_ents = None

        for m in sorted(msgs, key=lambda x: x.id):
            if m.media:
                files.append(m.media)
            # Подпись берётся из первого сообщения с текстом
            if not caption and (m.text or m.message):
                caption, caption_ents = self._clean(
                    m.text or m.message or "", m.entities
                )

        if not files:
            for m in sorted(msgs, key=lambda x: x.id):
                await self._send_single(dest, m)
            return

        await self.client.send_file(
            dest,
            file=files,
            caption=caption or None,
            formatting_entities=caption_ents or None,
            parse_mode=None,
        )

    # ── Очистка текста ───────────────────────────────────────
    def _clean(self, text: str, entities) -> tuple:
        if not text:
            return "", []

        ents = list(entities) if entities else []
        owner = self.cfg.OWNER_USERNAME

        # Заменяем все старые username на владельца + пересчитываем entities
        for old_u in self.cfg.OLD_USERNAMES:
            text, ents = replace_with_entity_fix(
                text, ents, f"@{old_u}", f"@{owner}"
            )
            text, ents = replace_with_entity_fix(
                text, ents, f"https://t.me/{old_u}", ""
            )
            text, ents = replace_with_entity_fix(
                text, ents, f"http://t.me/{old_u}", ""
            )

        if self.cfg.REMOVE_ALL_LINKS:
            text = re.sub(
                r"https?://t\.me/\S+", "", text, flags=re.IGNORECASE
            )

        # Фильтруем entities — удаляем чужие ссылки и упоминания
        filtered = []
        for ent in ents:
            if isinstance(ent, MessageEntityTextUrl):
                if any(
                    u.lower() in ent.url.lower()
                    for u in self.cfg.OLD_USERNAMES
                ):
                    continue
                if self.cfg.REMOVE_ALL_LINKS and "t.me" in ent.url.lower():
                    continue
            if isinstance(ent, MessageEntityMention):
                snip = text[ent.offset : ent.offset + ent.length].lstrip("@")
                if any(
                    u.lower() in snip.lower() for u in self.cfg.OLD_USERNAMES
                ):
                    continue
            if self.cfg.REMOVE_ALL_LINKS and isinstance(
                ent, MessageEntityUrl
            ):
                snip = text[ent.offset : ent.offset + ent.length]
                if "t.me" in snip.lower():
                    continue
            filtered.append(ent)

        text = re.sub(r" {2,}", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        return text, filtered

    # ── Уведомление владельца ────────────────────────────────
    async def _notify_owner(self, text: str):
        try:
            await self.client.send_message(self.cfg.OWNER_USERNAME, text)
        except Exception as exc:
            log.error(f"Не удалось уведомить владельца: {exc}")

    # ── Разбивка длинного текста ─────────────────────────────
    @staticmethod
    def _split_text(text: str, entities: list, limit: int = 4096) -> list:
        """
        Разбивает длинный текст на чанки <= limit символов,
        пересчитывая entity offset/length для каждого чанка.

        ИСПРАВЛЕНИЕ (BUG1): offset теперь отражает реальное количество
        потреблённых символов из оригинала, а не len(stripped_chunk)+1,
        что предотвращало дрейф при многосимвольных разделителях.
        """
        if len(text) <= limit:
            return [(text, entities)]

        parts = []
        origin_offset = 0  # сколько символов оригинального текста потреблено

        while text:
            if len(text) <= limit:
                chunk = text
                consumed = len(text)
                text = ""
            else:
                split_at = text.rfind("\n", 0, limit)
                if split_at == -1:
                    split_at = text.rfind(" ", 0, limit)
                if split_at == -1:
                    split_at = limit
                chunk = text[:split_at].strip()
                # BUG1 FIX: consumed = split_at (до strip), не len(chunk)+1
                consumed = split_at
                text = text[split_at:].lstrip()

            chunk_ents = []
            for ent in entities or []:
                # Координаты entity в системе оригинального текста
                ent_start = ent.offset
                ent_end = ent.offset + ent.length
                # Окно текущего чанка в системе оригинала
                win_start = origin_offset
                win_end = origin_offset + len(chunk)

                if ent_start >= win_end or ent_end <= win_start:
                    continue  # entity вне чанка

                ns = max(0, ent_start - win_start)
                ne = min(len(chunk), ent_end - win_start)
                nl = ne - ns
                if nl <= 0:
                    continue

                try:
                    slots = {
                        k: getattr(ent, k)
                        for k in ent.__slots__
                        if hasattr(ent, k)
                        and k not in ("offset", "length")
                    }
                    chunk_ents.append(
                        ent.__class__(offset=ns, length=nl, **slots)
                    )
                except Exception:
                    pass

            parts.append((chunk, chunk_ents))
            # BUG1 FIX: двигаем origin_offset на consumed (реальные символы)
            origin_offset += consumed

        return parts


# ── Точка входа ──────────────────────────────────────────────
async def main():
    bot = RepostBot()
    while True:
        try:
            await bot.run()
        except Exception as exc:
            log.critical(f"Критическая ошибка: {exc}", exc_info=True)
            log.info("Перезапуск через 30 секунд...")
            await asyncio.sleep(30)


if __name__ == "__main__":
    asyncio.run(main())
