"""Uneltele (tools) pe care asistentul le poate folosi asupra bazei de date locale."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from .db import Database, vehicle_title
from .util import format_plate, parts_search_link


@dataclass
class ChatState:
    """Starea unei conversații Telegram (în memorie)."""

    vehicle_id: int | None = None
    # Istoric doar-text al ultimelor schimburi (fără blocuri de gândire/unelte).
    history: list[dict] = field(default_factory=list)
    # Butoane de afișat după răspuns, ex. ("confirm_tehnic", id_date_tehnice)
    ui_actions: list[tuple[str, int]] = field(default_factory=list)


def _vehicle_summary(v: dict) -> dict:
    return {
        "vehicul_id": v["id"],
        "titlu": vehicle_title(v),
        "nr": format_plate(v.get("nr_inmatriculare")),
        "vin": v.get("vin"),
        "an": v.get("an_fabricatie"),
        "cod_motor": v.get("cod_motor"),
        "cod_motor_confirmat": bool(v.get("cod_motor_confirmat")),
        "proprietar": v.get("proprietar"),
        "ultim_km": v.get("ultim_km"),
    }


_KM = {"type": "integer", "description": "Kilometrajul, dacă e cunoscut."}
_VID = {"type": "integer", "description": "ID-ul fișei mașinii."}

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "cauta_vehicul",
        "description": "Caută mașini în baza atelierului după nr. de înmatriculare, VIN, "
                       "nume proprietar, marcă sau model.",
        "input_schema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "selecteaza_vehicul",
        "description": "Face mașina dată 'mașina curentă' a conversației și întoarce fișa ei "
                       "cu istoricul (notițe, coduri de eroare, piese).",
        "input_schema": {
            "type": "object",
            "properties": {"vehicul_id": _VID},
            "required": ["vehicul_id"],
        },
    },
    {
        "name": "actualizeaza_vehicul",
        "description": "Actualizează codul de motor (când omul îl confirmă sau îl corectează) "
                       "sau kilometrajul unei mașini.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vehicul_id": _VID,
                "cod_motor": {"type": "string"},
                "cod_motor_confirmat": {"type": "boolean",
                                        "description": "true doar dacă omul l-a confirmat."},
                "km": _KM,
            },
            "required": ["vehicul_id"],
        },
    },
    {
        "name": "citeste_date_tehnice",
        "description": "Citește datele tehnice salvate (ulei, antigel, cantități etc.) pentru "
                       "motorizarea mașinii. Verifică ÎNTÂI aici înainte de orice căutare.",
        "input_schema": {
            "type": "object",
            "properties": {"vehicul_id": _VID},
            "required": ["vehicul_id"],
        },
    },
    {
        "name": "salveaza_date_tehnice",
        "description": "Salvează date tehnice găsite pentru motorizarea mașinii. Se salvează ca "
                       "NEVERIFICATE; omul le confirmă apoi cu un buton. Pune doar valori "
                       "găsite în surse, nu estimări.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vehicul_id": _VID,
                "descriere_motorizare": {"type": "string",
                                         "description": "ex. 'Dacia Logan 1.5 dCi K9K 66 kW'"},
                "date": {
                    "type": "object",
                    "description": "Câmpuri text. Folosește cheile: ulei_motor_vascozitate, "
                                   "ulei_motor_norma, ulei_motor_cantitate_cu_filtru_l, "
                                   "antigel_tip, antigel_cantitate_l, ulei_cutie_tip, "
                                   "ulei_cutie_cantitate_l, lichid_frana, cuplu_roti_nm, "
                                   "interval_revizie, alte_observatii.",
                    "additionalProperties": {"type": "string"},
                },
                "sursa": {"type": "string", "description": "De unde provin datele (site/URL)."},
            },
            "required": ["vehicul_id", "descriere_motorizare", "date", "sursa"],
        },
    },
    {
        "name": "salveaza_coduri_eroare",
        "description": "Salvează codurile de eroare citite la mașină, cu interpretarea scurtă.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vehicul_id": _VID,
                "km": _KM,
                "coduri": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "cod": {"type": "string"},
                            "descriere": {"type": "string"},
                            "interpretare": {"type": "string",
                                             "description": "Cauze probabile, pe scurt."},
                        },
                        "required": ["cod"],
                    },
                },
            },
            "required": ["vehicul_id", "coduri"],
        },
    },
    {
        "name": "cazuri_similare",
        "description": "Caută în istoricul atelierului cazuri REZOLVATE cu același cod de eroare "
                       "(întâi pe același motor/marcă) și ce a rezolvat problema.",
        "input_schema": {
            "type": "object",
            "properties": {"cod": {"type": "string"}, "vehicul_id": _VID},
            "required": ["cod"],
        },
    },
    {
        "name": "noteaza_rezolvare",
        "description": "Notează ce a rezolvat în final un cod de eroare la o mașină "
                       "(ex. 'supapa EGR înlocuită').",
        "input_schema": {
            "type": "object",
            "properties": {
                "vehicul_id": _VID,
                "cod": {"type": "string"},
                "rezolvare": {"type": "string"},
            },
            "required": ["vehicul_id", "cod", "rezolvare"],
        },
    },
    {
        "name": "adauga_notita",
        "description": "Adaugă în fișa mașinii o notiță despre ce s-a lucrat sau s-a constatat.",
        "input_schema": {
            "type": "object",
            "properties": {"vehicul_id": _VID, "text": {"type": "string"}, "km": _KM},
            "required": ["vehicul_id", "text"],
        },
    },
    {
        "name": "adauga_piese",
        "description": "Pune piese pe lista de comandă a mașinii. Pentru piesele cu cod OE "
                       "întoarce și link direct de căutare la furnizor; pentru restul, textul "
                       "de căutat.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vehicul_id": _VID,
                "piese": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "denumire": {"type": "string", "description": "ex. 'Discuri frână față'"},
                            "detalii": {"type": "string",
                                        "description": "Specificații: diametru, ventilat, punte..."},
                            "cod_oe": {"type": "string",
                                       "description": "Codul OE/original al piesei, doar dacă "
                                                      "ești sigur (din el se face linkul)."},
                            "text_cautare": {"type": "string",
                                             "description": "Ce să caute la furnizor, ex. "
                                                            "'disc frana fata Logan 1.5 dCi 259'"},
                        },
                        "required": ["denumire", "text_cautare"],
                    },
                },
            },
            "required": ["vehicul_id", "piese"],
        },
    },
    {
        "name": "piese_de_comandat",
        "description": "Lista tuturor pieselor de comandat, pe toate mașinile.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "marcheaza_piese",
        "description": "Schimbă statusul unor piese: 'comandat', 'montat' sau 'anulat'.",
        "input_schema": {
            "type": "object",
            "properties": {
                "piese_ids": {"type": "array", "items": {"type": "integer"}},
                "status": {"type": "string", "enum": ["comandat", "montat", "anulat"]},
            },
            "required": ["piese_ids", "status"],
        },
    },
    {
        "name": "masini_recente",
        "description": "Mașinile cu activitate în ultimele N zile (ce e în lucru în atelier).",
        "input_schema": {
            "type": "object",
            "properties": {"zile": {"type": "integer", "description": "Implicit 7."}},
        },
    },
]


class ToolError(Exception):
    """Eroare afișată asistentului ca rezultat de unealtă (is_error)."""


class ToolBox:
    def __init__(self, db: Database, parts_url_template: str = ""):
        self.db = db
        self.parts_url_template = parts_url_template
        self._handlers: dict[str, Callable[[ChatState, dict], Any]] = {
            "cauta_vehicul": self.cauta_vehicul,
            "selecteaza_vehicul": self.selecteaza_vehicul,
            "actualizeaza_vehicul": self.actualizeaza_vehicul,
            "citeste_date_tehnice": self.citeste_date_tehnice,
            "salveaza_date_tehnice": self.salveaza_date_tehnice,
            "salveaza_coduri_eroare": self.salveaza_coduri_eroare,
            "cazuri_similare": self.cazuri_similare,
            "noteaza_rezolvare": self.noteaza_rezolvare,
            "adauga_notita": self.adauga_notita,
            "adauga_piese": self.adauga_piese,
            "piese_de_comandat": self.piese_de_comandat,
            "marcheaza_piese": self.marcheaza_piese,
            "masini_recente": self.masini_recente,
        }

    def run(self, name: str, state: ChatState, args: dict) -> tuple[str, bool]:
        """Execută unealta; întoarce (rezultat_json, is_error)."""
        handler = self._handlers.get(name)
        if handler is None:
            return f"Unealtă necunoscută: {name}", True
        try:
            result = handler(state, args or {})
            return json.dumps(result, ensure_ascii=False, default=str), False
        except ToolError as e:
            return str(e), True
        except (KeyError, TypeError, ValueError) as e:
            return f"Parametri invalizi pentru {name}: {e}", True

    # ------------------------------------------------------------------ helpers
    def _vehicle(self, args: dict) -> dict:
        vid = args.get("vehicul_id")
        if vid is None:
            raise ToolError("Lipsește vehicul_id. Caută sau selectează întâi mașina.")
        v = self.db.get_vehicle(int(vid))
        if not v:
            raise ToolError(f"Nu există mașina cu fișa #{vid}.")
        return v

    # -------------------------------------------------------------------- tools
    def cauta_vehicul(self, state: ChatState, args: dict):
        found = self.db.find_vehicles(args["text"])
        return {"rezultate": [_vehicle_summary(v) for v in found]}

    def selecteaza_vehicul(self, state: ChatState, args: dict):
        v = self._vehicle(args)
        state.vehicle_id = v["id"]
        return {"vehicul": _vehicle_summary(v), "istoric": self.db.history(v["id"])}

    def actualizeaza_vehicul(self, state: ChatState, args: dict):
        v = self._vehicle(args)
        fields: dict[str, Any] = {}
        if args.get("cod_motor"):
            fields["cod_motor"] = args["cod_motor"].strip().upper()
            fields["cod_motor_confirmat"] = 1 if args.get("cod_motor_confirmat") else 0
        self.db.update_vehicle(v["id"], **fields)
        if args.get("km"):
            self.db.set_km(v["id"], int(args["km"]))
        return {"ok": True, "vehicul": _vehicle_summary(self.db.get_vehicle(v["id"]))}

    def citeste_date_tehnice(self, state: ChatState, args: dict):
        v = self._vehicle(args)
        key = self.db.engine_key_for(v["id"])
        data = self.db.get_tech_data(key)
        result: dict[str, Any] = {"cheie_motorizare": key,
                                  "cod_motor_confirmat": bool(v.get("cod_motor_confirmat"))}
        if not data:
            result["gasit"] = False
            return result
        result.update(gasit=True, verificat=bool(data["verificat"]), date=data["date"],
                      sursa=data["sursa"], verificat_la=data["verificat_la"],
                      descriere=data["descriere"])
        if not data["verificat"]:
            state.ui_actions.append(("confirm_tehnic", data["id"]))
        return result

    def salveaza_date_tehnice(self, state: ChatState, args: dict):
        v = self._vehicle(args)
        date = {str(k): str(val) for k, val in (args.get("date") or {}).items() if val}
        if not date:
            raise ToolError("Nu am primit nicio valoare de salvat.")
        key = self.db.engine_key_for(v["id"])
        tid = self.db.save_tech_data(key, args["descriere_motorizare"], date, args["sursa"])
        state.ui_actions.append(("confirm_tehnic", tid))
        return {"ok": True, "id": tid, "verificat": False,
                "nota": "Salvat ca neverificat; omul primește buton de confirmare."}

    def salveaza_coduri_eroare(self, state: ChatState, args: dict):
        v = self._vehicle(args)
        ids = self.db.add_dtcs(v["id"], args.get("coduri") or [], args.get("km"))
        return {"ok": True, "salvate": len(ids)}

    def cazuri_similare(self, state: ChatState, args: dict):
        vid = args.get("vehicul_id") or state.vehicle_id
        return {"cazuri": self.db.similar_cases(args["cod"], vid)}

    def noteaza_rezolvare(self, state: ChatState, args: dict):
        v = self._vehicle(args)
        n = self.db.resolve_dtc(v["id"], args["cod"], args["rezolvare"])
        if n == 0:
            # Codul nu fusese salvat: îl salvăm acum, direct cu rezolvarea.
            self.db.add_dtcs(v["id"], [{"cod": args["cod"]}])
            n = self.db.resolve_dtc(v["id"], args["cod"], args["rezolvare"])
        return {"ok": True, "actualizate": n}

    def adauga_notita(self, state: ChatState, args: dict):
        v = self._vehicle(args)
        nid = self.db.add_note(v["id"], args["text"], args.get("km"))
        return {"ok": True, "id": nid}

    def adauga_piese(self, state: ChatState, args: dict):
        v = self._vehicle(args)
        piese = args.get("piese") or []
        ids = self.db.add_parts(v["id"], piese)
        out = []
        for pid, p in zip(ids, [p for p in piese if (p.get("denumire") or "").strip()]):
            out.append({"id": pid, "denumire": p["denumire"],
                        "text_cautare": p.get("text_cautare") or p["denumire"],
                        "link_furnizor": parts_search_link(p.get("cod_oe"),
                                                           self.parts_url_template)})
        return {"ok": True, "piese": out}

    def piese_de_comandat(self, state: ChatState, args: dict):
        rows = self.db.pending_parts()
        return {"piese": [
            {"id": r["id"], "masina": f"{r['marca']} {r['model']} "
                                      f"{format_plate(r['nr_inmatriculare'])}".strip(),
             "denumire": r["denumire"], "detalii": r["detalii"], "data": r["data"]}
            for r in rows
        ]}

    def marcheaza_piese(self, state: ChatState, args: dict):
        n = self.db.set_parts_status([int(i) for i in args["piese_ids"]], args["status"])
        return {"ok": True, "actualizate": n}

    def masini_recente(self, state: ChatState, args: dict):
        rows = self.db.recent_vehicles(int(args.get("zile") or 7))
        return {"masini": [_vehicle_summary(v) | {"ultima_activitate": v["ultima_activitate"]}
                           for v in rows]}
