"""Setările aplicației, citite din fișierul .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_MODEL = "claude-opus-5-5"


@dataclass(frozen=True)
class Config:
    telegram_token: str
    allowed_user_ids: frozenset[int]
    model: str
    data_dir: Path
    backup_dir: Path | None
    backup_hour: int
    bardi_search_url: str  # ex: "https://site/cautare?q={q}"; gol = doar textul de căutat

    @property
    def db_path(self) -> Path:
        return self.data_dir / "atelier.db"

    @property
    def photos_dir(self) -> Path:
        return self.data_dir / "poze"


def _parse_ids(raw: str) -> frozenset[int]:
    ids = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
    return frozenset(ids)


def _fail(message: str) -> None:
    """Eroare de configurare: start.bat se oprește (cod 2) în loc să repornească la nesfârșit."""
    print(f"\n*** {message}\n")
    raise SystemExit(2)


def load_config(env_file: str | os.PathLike | None = None) -> Config:
    load_dotenv(env_file)
    token = os.getenv("TELEGRAM_TOKEN", "").strip()
    if not token:
        _fail("Lipsește TELEGRAM_TOKEN în fișierul .env (vezi .env.example).")
    if not os.getenv("ANTHROPIC_API_KEY", "").strip():
        _fail("Lipsește ANTHROPIC_API_KEY în fișierul .env (vezi .env.example).")

    data_dir = Path(os.getenv("DATA_DIR", "date")).resolve()
    backup_raw = os.getenv("BACKUP_DIR", "").strip()
    return Config(
        telegram_token=token,
        allowed_user_ids=_parse_ids(os.getenv("ALLOWED_USER_IDS", "")),
        model=os.getenv("CLAUDE_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
        data_dir=data_dir,
        backup_dir=Path(backup_raw).resolve() if backup_raw else None,
        backup_hour=int(os.getenv("BACKUP_HOUR", "20")),
        bardi_search_url=os.getenv("BARDI_SEARCH_URL", "").strip(),
    )
