"""Baza de date locală (SQLite): mașini, date tehnice, coduri de eroare, notițe, piese."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .util import engine_key, format_plate, normalize_plate, normalize_vin

SCHEMA = """
CREATE TABLE IF NOT EXISTS vehicule (
    id INTEGER PRIMARY KEY,
    nr_inmatriculare TEXT,
    vin TEXT,
    marca TEXT,
    model TEXT,
    tip_varianta TEXT,
    an_fabricatie INTEGER,
    data_prima_inmatriculare TEXT,
    cilindree_cm3 INTEGER,
    putere_kw INTEGER,
    combustibil TEXT,
    cod_motor TEXT,
    cod_motor_confirmat INTEGER NOT NULL DEFAULT 0,
    proprietar TEXT,
    ultim_km INTEGER,
    poza_talon TEXT,
    creat_la TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    actualizat_la TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_vehicule_nr ON vehicule(nr_inmatriculare);
CREATE INDEX IF NOT EXISTS ix_vehicule_vin ON vehicule(vin);

CREATE TABLE IF NOT EXISTS date_tehnice (
    id INTEGER PRIMARY KEY,
    cheie_motor TEXT NOT NULL UNIQUE,
    descriere TEXT,
    date_json TEXT NOT NULL,
    sursa TEXT,
    verificat INTEGER NOT NULL DEFAULT 0,
    verificat_la TEXT,
    actualizat_la TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS coduri_eroare (
    id INTEGER PRIMARY KEY,
    vehicul_id INTEGER NOT NULL REFERENCES vehicule(id),
    data TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    km INTEGER,
    cod TEXT NOT NULL,
    descriere TEXT,
    interpretare TEXT,
    rezolvare TEXT,
    rezolvat_la TEXT
);
CREATE INDEX IF NOT EXISTS ix_coduri_cod ON coduri_eroare(cod);

CREATE TABLE IF NOT EXISTS notite (
    id INTEGER PRIMARY KEY,
    vehicul_id INTEGER NOT NULL REFERENCES vehicule(id),
    data TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    km INTEGER,
    text TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS piese (
    id INTEGER PRIMARY KEY,
    vehicul_id INTEGER NOT NULL REFERENCES vehicule(id),
    data TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    denumire TEXT NOT NULL,
    detalii TEXT,
    cod_oe TEXT,
    status TEXT NOT NULL DEFAULT 'de_comandat'
);
"""

VEHICLE_FIELDS = (
    "nr_inmatriculare", "vin", "marca", "model", "tip_varianta", "an_fabricatie",
    "data_prima_inmatriculare", "cilindree_cm3", "putere_kw", "combustibil",
    "cod_motor", "proprietar", "poza_talon",
)


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ vehicule
    def upsert_vehicle(self, data: dict[str, Any]) -> tuple[int, bool]:
        """Salvează mașina din talon. Întoarce (id, exista_deja).

        Se potrivește după VIN, apoi după numărul de înmatriculare.
        Câmpurile goale din talonul nou nu le șterg pe cele existente.
        """
        clean = {k: data.get(k) for k in VEHICLE_FIELDS if data.get(k) not in (None, "")}
        if "nr_inmatriculare" in clean:
            clean["nr_inmatriculare"] = normalize_plate(clean["nr_inmatriculare"])
        if "vin" in clean:
            clean["vin"] = normalize_vin(clean["vin"])

        existing = None
        if clean.get("vin"):
            existing = self.conn.execute(
                "SELECT id FROM vehicule WHERE vin = ?", (clean["vin"],)
            ).fetchone()
        if existing is None and clean.get("nr_inmatriculare"):
            existing = self.conn.execute(
                "SELECT id FROM vehicule WHERE nr_inmatriculare = ? "
                "AND (vin IS NULL OR vin = '' OR ? IS NULL)",
                (clean["nr_inmatriculare"], clean.get("vin")),
            ).fetchone()

        if existing:
            vid = existing["id"]
            if clean:
                sets = ", ".join(f"{k} = ?" for k in clean)
                self.conn.execute(
                    f"UPDATE vehicule SET {sets}, actualizat_la = datetime('now','localtime') "
                    "WHERE id = ?",
                    (*clean.values(), vid),
                )
            self.conn.commit()
            return vid, True

        cols = ", ".join(clean)
        marks = ", ".join("?" for _ in clean)
        cur = self.conn.execute(
            f"INSERT INTO vehicule ({cols}) VALUES ({marks})", tuple(clean.values())
        )
        self.conn.commit()
        return cur.lastrowid, False

    def get_vehicle(self, vid: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM vehicule WHERE id = ?", (vid,)).fetchone()
        return dict(row) if row else None

    def update_vehicle(self, vid: int, **fields: Any) -> None:
        allowed = {"cod_motor", "cod_motor_confirmat", "ultim_km", "proprietar",
                   "nr_inmatriculare", "an_fabricatie"}
        fields = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if "nr_inmatriculare" in fields:
            fields["nr_inmatriculare"] = normalize_plate(fields["nr_inmatriculare"])
        if not fields:
            return
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.conn.execute(
            f"UPDATE vehicule SET {sets}, actualizat_la = datetime('now','localtime') WHERE id = ?",
            (*fields.values(), vid),
        )
        self.conn.commit()

    def set_km(self, vid: int, km: int | None) -> None:
        if km:
            self.conn.execute(
                "UPDATE vehicule SET ultim_km = MAX(COALESCE(ultim_km, 0), ?) WHERE id = ?",
                (km, vid),
            )
            self.conn.commit()

    def find_vehicles(self, text: str, limit: int = 10) -> list[dict]:
        """Caută după nr. înmatriculare, VIN, proprietar, marcă sau model."""
        text = (text or "").strip()
        if not text:
            return []
        plate = normalize_plate(text)
        like = f"%{text.upper()}%"
        rows = self.conn.execute(
            """
            SELECT * FROM vehicule
            WHERE nr_inmatriculare = :plate
               OR vin = :plate
               OR (length(:plate) >= 4 AND (nr_inmatriculare LIKE :plike OR vin LIKE :plike))
               OR upper(proprietar) LIKE :like
               OR upper(marca || ' ' || COALESCE(model, '')) LIKE :like
            ORDER BY (nr_inmatriculare = :plate OR vin = :plate) DESC, actualizat_la DESC
            LIMIT :limit
            """,
            {"plate": plate, "plike": f"%{plate}%", "like": like, "limit": limit},
        ).fetchall()
        return [dict(r) for r in rows]

    def recent_vehicles(self, days: int = 7, limit: int = 30) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT v.*, MAX(a.data) AS ultima_activitate FROM vehicule v
            JOIN (
                SELECT vehicul_id, data FROM notite
                UNION ALL SELECT vehicul_id, data FROM coduri_eroare
                UNION ALL SELECT vehicul_id, data FROM piese
                UNION ALL SELECT id, creat_la FROM vehicule
            ) a ON a.vehicul_id = v.id
            WHERE a.data >= datetime('now', 'localtime', ?)
            GROUP BY v.id ORDER BY ultima_activitate DESC LIMIT ?
            """,
            (f"-{int(days)} days", limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def engine_key_for(self, vid: int) -> str | None:
        v = self.get_vehicle(vid)
        if not v:
            return None
        return engine_key(v["marca"], v["model"], v["cod_motor"], v["cilindree_cm3"], v["putere_kw"])

    # ------------------------------------------------------------- date tehnice
    def get_tech_data(self, key: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM date_tehnice WHERE cheie_motor = ?", (key,)
        ).fetchone()
        if not row:
            return None
        out = dict(row)
        out["date"] = json.loads(out.pop("date_json"))
        return out

    def save_tech_data(self, key: str, descriere: str, date: dict, sursa: str) -> int:
        """Salvează date noi ca NEVERIFICATE (le confirmă omul, cu butonul)."""
        payload = json.dumps(date, ensure_ascii=False)
        self.conn.execute(
            """
            INSERT INTO date_tehnice (cheie_motor, descriere, date_json, sursa, verificat)
            VALUES (?, ?, ?, ?, 0)
            ON CONFLICT(cheie_motor) DO UPDATE SET
                descriere = excluded.descriere, date_json = excluded.date_json,
                sursa = excluded.sursa, verificat = 0, verificat_la = NULL,
                actualizat_la = datetime('now', 'localtime')
            """,
            (key, descriere, payload, sursa),
        )
        self.conn.commit()
        return self.conn.execute(
            "SELECT id FROM date_tehnice WHERE cheie_motor = ?", (key,)
        ).fetchone()["id"]

    def verify_tech_data(self, tid: int) -> dict | None:
        self.conn.execute(
            "UPDATE date_tehnice SET verificat = 1, verificat_la = datetime('now','localtime') "
            "WHERE id = ?",
            (tid,),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM date_tehnice WHERE id = ?", (tid,)).fetchone()
        return dict(row) if row else None

    # ----------------------------------------------------------- coduri eroare
    def add_dtcs(self, vid: int, coduri: list[dict], km: int | None = None) -> list[int]:
        ids = []
        for c in coduri:
            cod = (c.get("cod") or "").strip().upper()
            if not cod:
                continue
            cur = self.conn.execute(
                "INSERT INTO coduri_eroare (vehicul_id, km, cod, descriere, interpretare) "
                "VALUES (?, ?, ?, ?, ?)",
                (vid, km, cod, c.get("descriere"), c.get("interpretare")),
            )
            ids.append(cur.lastrowid)
        self.conn.commit()
        self.set_km(vid, km)
        return ids

    def resolve_dtc(self, vid: int, cod: str, rezolvare: str) -> int:
        """Notează ce a rezolvat problema, pe ultimele apariții nerezolvate ale codului."""
        cur = self.conn.execute(
            "UPDATE coduri_eroare SET rezolvare = ?, rezolvat_la = datetime('now','localtime') "
            "WHERE vehicul_id = ? AND cod = ? AND rezolvare IS NULL",
            (rezolvare, vid, cod.strip().upper()),
        )
        self.conn.commit()
        return cur.rowcount

    def similar_cases(self, cod: str, vid: int | None = None, limit: int = 10) -> list[dict]:
        """Cazuri anterioare REZOLVATE cu același cod; întâi cele pe același motor/marcă."""
        v = self.get_vehicle(vid) if vid else None
        rows = self.conn.execute(
            """
            SELECT c.cod, c.data, c.km, c.descriere, c.rezolvare,
                   v.marca, v.model, v.cod_motor, v.cilindree_cm3, v.putere_kw,
                   v.nr_inmatriculare, v.id AS vehicul_id
            FROM coduri_eroare c JOIN vehicule v ON v.id = c.vehicul_id
            WHERE c.cod = :cod AND c.rezolvare IS NOT NULL
            ORDER BY (COALESCE(v.cod_motor, '') <> '' AND v.cod_motor = :motor) DESC,
                     (upper(v.marca) = upper(:marca)) DESC, c.data DESC
            LIMIT :limit
            """,
            {
                "cod": cod.strip().upper(),
                "motor": (v or {}).get("cod_motor") or "",
                "marca": (v or {}).get("marca") or "",
                "limit": limit,
            },
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------ notițe, piese
    def add_note(self, vid: int, text: str, km: int | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO notite (vehicul_id, km, text) VALUES (?, ?, ?)", (vid, km, text)
        )
        self.conn.commit()
        self.set_km(vid, km)
        return cur.lastrowid

    def add_parts(self, vid: int, piese: list[dict]) -> list[int]:
        ids = []
        for p in piese:
            name = (p.get("denumire") or "").strip()
            if not name:
                continue
            cur = self.conn.execute(
                "INSERT INTO piese (vehicul_id, denumire, detalii, cod_oe) VALUES (?, ?, ?, ?)",
                (vid, name, p.get("detalii"), p.get("cod_oe")),
            )
            ids.append(cur.lastrowid)
        self.conn.commit()
        return ids

    def pending_parts(self) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT p.*, v.nr_inmatriculare, v.marca, v.model FROM piese p
            JOIN vehicule v ON v.id = p.vehicul_id
            WHERE p.status = 'de_comandat' ORDER BY p.data
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def set_parts_status(self, ids: list[int], status: str) -> int:
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        cur = self.conn.execute(
            f"UPDATE piese SET status = ? WHERE id IN ({marks})", (status, *ids)
        )
        self.conn.commit()
        return cur.rowcount

    # ------------------------------------------------------------------ istoric
    def history(self, vid: int, limit: int = 15) -> dict[str, list[dict]]:
        def q(sql: str) -> list[dict]:
            return [dict(r) for r in self.conn.execute(sql, (vid, limit)).fetchall()]

        return {
            "notite": q("SELECT data, km, text FROM notite WHERE vehicul_id = ? "
                        "ORDER BY data DESC, id DESC LIMIT ?"),
            "coduri_eroare": q("SELECT data, km, cod, descriere, rezolvare FROM coduri_eroare "
                               "WHERE vehicul_id = ? ORDER BY data DESC, id DESC LIMIT ?"),
            "piese": q("SELECT id, data, denumire, detalii, cod_oe, status FROM piese "
                       "WHERE vehicul_id = ? ORDER BY data DESC, id DESC LIMIT ?"),
        }

    # ------------------------------------------------------------------- backup
    def backup_to(self, dest: str | Path) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(dest)
        with target:
            self.conn.backup(target)
        target.close()
        return dest


def vehicle_title(v: dict) -> str:
    """'Dacia Logan 1.5 (1461 cm³, 66 kW) · BH-12-ABC'"""
    name = " ".join(x for x in (v.get("marca"), v.get("model")) if x) or "Mașină"
    specs = []
    if v.get("cilindree_cm3"):
        specs.append(f"{v['cilindree_cm3']} cm³")
    if v.get("putere_kw"):
        specs.append(f"{v['putere_kw']} kW")
    if v.get("combustibil"):
        specs.append(v["combustibil"].lower())
    out = name + (f" ({', '.join(specs)})" if specs else "")
    if v.get("nr_inmatriculare"):
        out += f" · {format_plate(v['nr_inmatriculare'])}"
    return out


def vehicle_card(v: dict) -> str:
    lines = [f"🚗 {vehicle_title(v)}"]
    if v.get("an_fabricatie") or v.get("data_prima_inmatriculare"):
        lines.append(f"An: {v.get('an_fabricatie') or '?'}"
                     + (f" · prima înmatr.: {v['data_prima_inmatriculare']}"
                        if v.get("data_prima_inmatriculare") else ""))
    if v.get("cod_motor"):
        mark = "✅" if v.get("cod_motor_confirmat") else "❓ probabil"
        lines.append(f"Motor: {v['cod_motor']} {mark}")
    if v.get("vin"):
        lines.append(f"VIN: {v['vin']}")
    if v.get("proprietar"):
        lines.append(f"Proprietar: {v['proprietar']}")
    if v.get("ultim_km"):
        lines.append(f"Ultimii km: {v['ultim_km']:,}".replace(",", "."))
    lines.append(f"Fișa #{v['id']}")
    return "\n".join(lines)
