"""Pornire: python -m atelier"""

import logging
import sys
from logging.handlers import RotatingFileHandler

from telegram.error import InvalidToken

from .bot import AtelierBot
from .config import load_config


def main() -> None:
    config = load_config()
    config.data_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            RotatingFileHandler(config.data_dir / "atelier.log", maxBytes=2_000_000,
                                backupCount=3, encoding="utf-8"),
        ],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not config.allowed_user_ids:
        logging.warning("ALLOWED_USER_IDS e gol: botul răspunde doar cu ID-ul celui care scrie.")
    bot = AtelierBot(config)
    logging.info("Pornesc botul (model %s, date în %s)", config.model, config.data_dir)
    try:
        bot.build_application().run_polling(drop_pending_updates=False)
    except InvalidToken:
        logging.error(
            "Telegram a respins TELEGRAM_TOKEN din .env. Copiază tokenul COMPLET de la "
            "@BotFather: începe cu cifre, apoi două puncte (ex. 123456789:AAH...).")
        sys.exit(2)


if __name__ == "__main__":
    main()
