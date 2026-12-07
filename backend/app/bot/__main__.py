import asyncio
import logging
import os
from pathlib import Path

from aiogram import Bot

from app.bot.handlers import create_dispatcher
from app.bot.settings import BotSettings
from app.config import Settings
from app.postgres import Database
from app.services.chat import ChatService
from app.services.file_import import FileImportService
from app.services.imports import ImportsService
from app.services.notes import NotesService
from app.services.search import SearchService


async def run(settings: BotSettings, application: Settings):
    ready = (
        Path(os.environ["NOTE_AGENT_BOT_READY_FILE"])
        if os.environ.get("NOTE_AGENT_BOT_READY_FILE")
        else None
    )
    if ready is not None:
        ready.unlink(missing_ok=True)
    bot = Bot(settings.token.get_secret_value())
    database = None
    try:
        database = Database(application.database_url)
        database.open()
        notes = NotesService(database, processing_enabled=application.processing_enabled)
        chat = ChatService.from_env(database, notes, SearchService(database))
        imports = ImportsService(FileImportService(database, application))
        dispatcher = create_dispatcher(notes, chat, imports)
        if ready is not None:
            await bot.get_me()
            if (await bot.get_webhook_info()).url:
                raise RuntimeError("Polling requires no active webhook")
            ready.touch()
        # Dispatcher shutdown flushes pending groups before the pool/session close.
        # Pending updates are kept; no webhook deletion/drop_pending_updates.
        await dispatcher.start_polling(
            bot, allowed_updates=["message"], handle_as_tasks=False, close_bot_session=False
        )
    finally:
        if ready is not None:
            ready.unlink(missing_ok=True)
        try:
            if database is not None:
                database.close()
        finally:
            await bot.session.close()


def main():
    # aiogram polling errors can include remote exception text. The local CLI only
    # emits a fixed error code, never traceback/URLs/token from transport failures.
    logging.getLogger("aiogram").setLevel(100)
    try:
        asyncio.run(run(BotSettings.from_env(), Settings.from_env()))
    except KeyboardInterrupt:
        pass
    except Exception:
        raise SystemExit(
            "telegram_bot_failed: проверьте настройки и доступность сервисов"
        ) from None


if __name__ == "__main__":
    main()
