"""Funcții mici, fără dependențe: numere de înmatriculare, VIN, linkuri piese."""

from __future__ import annotations

import re
from urllib.parse import quote

# B 123 ABC / B 12 ABC / BH 12 ABC (fără numere provizorii sau speciale)
_PLATE_RE = re.compile(r"^(B\d{2,3}|[A-Z]{2}\d{2})[A-Z]{3}$")
_VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")


def normalize_plate(text: str | None) -> str:
    """'bh-12 abc' -> 'BH12ABC'."""
    if not text:
        return ""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def looks_like_plate(text: str | None) -> bool:
    return bool(_PLATE_RE.match(normalize_plate(text)))


def format_plate(plate: str | None) -> str:
    """'BH12ABC' -> 'BH-12-ABC' (pentru afișare)."""
    p = normalize_plate(plate)
    m = re.match(r"^([A-Z]{1,2})(\d{2,3})([A-Z]{3})$", p)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else (plate or "")


def normalize_vin(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def is_valid_vin(vin: str | None) -> bool:
    """Format VIN: 17 caractere, fără I, O, Q."""
    return bool(_VIN_RE.match(normalize_vin(vin)))


def engine_key(marca, model, cod_motor, cilindree_cm3, putere_kw) -> str:
    """Cheia sub care se salvează datele tehnice (o motorizare)."""
    parts = [
        (marca or "?").strip().upper(),
        (model or "?").strip().upper(),
        (cod_motor or "?").strip().upper(),
        str(cilindree_cm3 or "?"),
        f"{putere_kw}KW" if putere_kw else "?",
    ]
    return "|".join(parts)


def parts_search_link(code: str | None, template: str) -> str | None:
    """Link de căutare după cod de piesă pe site-ul furnizorului, dacă e configurat.

    Ex. template "https://www.bardiauto.ro/webshop/cikkszam-kereso/{q}" și cod
    "8200 768 913" -> ".../cikkszam-kereso/8200768913".
    """
    if not code or not template or "{q}" not in template:
        return None
    clean = re.sub(r"[\s.]", "", code.strip())
    if not clean:
        return None
    return template.replace("{q}", quote(clean, safe="-"))


def split_message(text: str, limit: int = 4000) -> list[str]:
    """Telegram acceptă max. 4096 caractere pe mesaj."""
    if len(text) <= limit:
        return [text]
    chunks, current = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            chunks.append(current)
            current = ""
        current += line
    if current:
        chunks.append(current)
    return chunks
