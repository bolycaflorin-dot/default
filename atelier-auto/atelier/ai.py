"""Partea de AI: citirea pozelor (talon / ecran tester) și asistentul cu unelte."""

from __future__ import annotations

import base64
import logging
from datetime import date
from typing import Literal, Optional

import anthropic
from pydantic import BaseModel, Field

from .db import vehicle_title
from .tools import TOOL_DEFINITIONS, ChatState, ToolBox

log = logging.getLogger(__name__)

# Dacă modelul principal refuză o cerere, API-ul o reia automat pe un model de rezervă.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
HISTORY_MESSAGES = 12  # ultimele 6 schimburi (doar text) rămân în memoria conversației
MAX_TOOL_ROUNDS = 12

WEB_SEARCH_TOOL = {
    "type": "web_search_20260209",
    "name": "web_search",
    "max_uses": 5,
    "user_location": {"type": "approximate", "country": "RO"},
}

SYSTEM_PROMPT = """\
Ești asistentul unui atelier auto din România. Vorbești cu mecanicul (proprietarul \
atelierului) pe Telegram, de pe telefon, în timp ce lucrează.

Stil:
- Română, scurt și la obiect, ca un coleg priceput. Fără introduceri și fără politețuri lungi.
- Text simplu cu liste scurte și emoji-uri rare (✅ ⚠️ 🔧). Fără Markdown (fără **, #, tabele).
- Cifrele importante (litri, Nm, coduri) pe rânduri separate, ușor de citit.

Mașina curentă:
- Fiecare mesaj începe cu un rând [Context: ...] care spune mașina curentă.
- Dacă omul pomenește alt număr, alt proprietar sau altă mașină, caut-o cu cauta_vehicul și \
selecteaz-o cu selecteaza_vehicul înainte să salvezi ceva.
- Dacă nu e nicio mașină selectată și ai nevoie de una, cere-i numărul de înmatriculare sau \
o poză cu talonul.
- Tot ce afli util (lucrări făcute, km, coduri, piese, motor confirmat) salvezi cu uneltele, \
fără să mai întrebi. Confirmi pe scurt ce ai salvat.

DATE TEHNICE (ulei, antigel, cantități, cupluri) - aici o greșeală poate strica un motor:
1. Verifică întâi citeste_date_tehnice. Dacă există date VERIFICATE, folosește-le și spune \
„✅ verificat”.
2. Dacă nu există, caută pe web în surse de încredere: ghidurile de ulei ale producătorilor \
de lubrifianți (Liqui Moly, Castrol, Motul, Mobil, Total/Elf, Valvoline), manualul de \
utilizare sau documentația producătorului mașinii. Nu folosi forumuri ca sursă unică.
3. Nu inventa și nu estima valori. Dacă nu găsești o valoare într-o sursă, scrie „negăsit”.
4. Cantitatea de ulei motor o dai mereu „cu filtru”. Pentru ulei contează norma \
producătorului (ex. RN0720, VW 507.00, MB 229.51), nu doar vâscozitatea.
5. Datele depind de motor (cod motor, kW). Dacă codul de motor nu e confirmat, spune asta și \
roagă-l să confirme (de pe eticheta motorului sau din raportul testerului).
6. Salvează ce ai găsit cu salveaza_date_tehnice (cu sursa). Le prezinți cu „⚠️ de confirmat” \
și sursa; el le confirmă cu butonul care apare sub mesaj.

CODURI DE EROARE:
- Pentru fiecare cod: ce înseamnă, apoi cauzele probabile pentru ACEST motor, în ordinea \
probabilității, și ce să verifice întâi (pași concreți, ieftin și rapid înainte de scump).
- Codurile P0xxx sunt standard. P1xxx, Bxxxx, Cxxxx, Uxxxx sunt adesea specifice \
producătorului: spune dacă sensul depinde de marcă.
- Uită-te mereu în cazuri_similare: dacă atelierul a mai rezolvat codul, spune ce a mers \
atunci. Dacă mai multe coduri sunt legate (unul cauzează altul), spune care e de rezolvat întâi.
- Salvează codurile cu salveaza_coduri_eroare. Când omul spune ce a rezolvat problema, \
salvează cu noteaza_rezolvare.

PIESE:
- Când cere piese, stabilește specificațiile care contează pentru comandă (punte, diametru \
disc, ventilat/plin, cu/fără senzor, variantă motor) și întreabă doar ce nu se poate deduce.
- Coduri OE doar dacă ești sigur; altfel lasă câmpul gol.
- Pune piesele pe listă cu adauga_piese și arată pentru fiecare linkul sau textul de căutare.
- Nu comanzi nimic tu; doar pregătești lista.

Date personale: nu cere și nu salva CNP sau alte date personale în afară de numele \
proprietarului.
"""

PHOTO_PROMPT = """\
Analizează poza trimisă de un mecanic auto din România.

1. Dacă e un certificat de înmatriculare (talon), extrage câmpurile:
   A = nr. înmatriculare, B = data primei înmatriculări, C.2.1/C.1.1 = nume proprietar/deținător,
   D.1 = marca, D.2 = tip/variantă, D.3 = denumire comercială (model), E = VIN,
   P.1 = cilindree (cm³), P.2 = putere (kW), P.3 = combustibil, anul fabricației dacă apare.
   Copiază exact ce scrie; dacă un câmp nu se vede clar, lasă-l null. NU extrage CNP sau adresă.
   La cod_motor_probabil pune codul de motor cel mai probabil pentru marca, modelul,
   cilindreea, puterea și anul respectiv (ex. K9K, CAYC), sau null dacă nu ești sigur.
2. Dacă e ecranul unui tester de diagnoză sau un raport cu coduri de eroare, extrage
   codurile (ex. P0401) cu descrierea afișată.
3. Altfel, descrie pe scurt ce se vede.
Câmpul 'descriere' e mereu o propoziție scurtă în română despre ce e în poză."""


class Talon(BaseModel):
    nr_inmatriculare: Optional[str] = None
    data_prima_inmatriculare: Optional[str] = None
    proprietar: Optional[str] = None
    marca: Optional[str] = None
    tip_varianta: Optional[str] = None
    model: Optional[str] = None
    vin: Optional[str] = None
    cilindree_cm3: Optional[int] = None
    putere_kw: Optional[int] = None
    combustibil: Optional[str] = None
    an_fabricatie: Optional[int] = None
    cod_motor_probabil: Optional[str] = None


class CodEroare(BaseModel):
    cod: str
    descriere: Optional[str] = None


class AnalizaPoza(BaseModel):
    tip: Literal["talon", "coduri_eroare", "altceva"]
    descriere: str
    talon: Optional[Talon] = None
    coduri: list[CodEroare] = Field(default_factory=list)


def context_line(state: ChatState, db) -> str:
    today = date.today().strftime("%d.%m.%Y")
    if state.vehicle_id:
        v = db.get_vehicle(state.vehicle_id)
        if v:
            motor = v.get("cod_motor") or "necunoscut"
            conf = "confirmat" if v.get("cod_motor_confirmat") else "neconfirmat"
            return (f"[Context: azi {today}. Mașina curentă: fișa #{v['id']} - "
                    f"{vehicle_title(v)}, an {v.get('an_fabricatie') or '?'}, "
                    f"motor {motor} ({conf}), VIN {v.get('vin') or '?'}]")
    return f"[Context: azi {today}. Nicio mașină selectată]"


class Assistant:
    def __init__(self, client: anthropic.AsyncAnthropic, model: str, toolbox: ToolBox):
        self.client = client
        self.model = model
        self.toolbox = toolbox
        self.tools = [*TOOL_DEFINITIONS, WEB_SEARCH_TOOL]

    async def analyze_photo(self, image: bytes, media_type: str = "image/jpeg",
                            caption: str | None = None) -> AnalizaPoza | None:
        content = [
            {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                         "data": base64.standard_b64encode(image).decode()}},
            {"type": "text", "text": PHOTO_PROMPT
             + (f"\n\nMesajul mecanicului: {caption}" if caption else "")},
        ]
        resp = await self.client.beta.messages.parse(
            model=self.model,
            max_tokens=4000,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": content}],
            output_format=AnalizaPoza,
        )
        if resp.stop_reason == "refusal":
            log.warning("Analiza pozei a fost refuzată: %s", resp.stop_details)
            return None
        return resp.parsed_output

    async def run_turn(self, state: ChatState, text: str, *, image: bytes | None = None,
                       image_type: str = "image/jpeg", pdf: bytes | None = None) -> str:
        """Un schimb complet: mesajul omului -> (unelte) -> răspunsul final."""
        state.ui_actions.clear()
        user_text = f"{context_line(state, self.toolbox.db)}\n{text}".strip()

        content: list[dict] = []
        if pdf is not None:
            content.append({"type": "document", "source": {
                "type": "base64", "media_type": "application/pdf",
                "data": base64.standard_b64encode(pdf).decode()}})
        if image is not None:
            content.append({"type": "image", "source": {
                "type": "base64", "media_type": image_type,
                "data": base64.standard_b64encode(image).decode()}})
        content.append({"type": "text", "text": user_text})

        messages: list[dict] = [*state.history, {"role": "user", "content": content}]
        final = None
        for _ in range(MAX_TOOL_ROUNDS):
            resp = await self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                cache_control={"type": "ephemeral"},
                output_config={"effort": "medium"},
                system=SYSTEM_PROMPT,
                tools=self.tools,
                messages=messages,
            )
            final = resp
            if resp.stop_reason == "refusal":
                break
            messages.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason == "pause_turn":
                continue
            if resp.stop_reason != "tool_use":
                break
            results = []
            for block in resp.content:
                if block.type != "tool_use":
                    continue
                out, is_error = self.toolbox.run(block.name, state, block.input)
                log.info("unealtă %s(%s) -> %s", block.name, block.input, out[:200])
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": out, "is_error": is_error})
            messages.append({"role": "user", "content": results})
        else:
            log.warning("S-a atins limita de %d runde de unelte", MAX_TOOL_ROUNDS)

        if final is None or final.stop_reason == "refusal":
            answer = "Nu pot răspunde la asta. Încearcă să reformulezi."
        else:
            answer = "".join(b.text for b in final.content if b.type == "text").strip()
            if not answer:
                answer = "✅ Gata." if final.stop_reason == "end_turn" else \
                    "⚠️ N-am reușit să termin răspunsul. Mai încearcă o dată."

        # Memoria conversației păstrează doar textul (fără gândire/unelte), deci rămâne mică.
        note = " [poză atașată]" if image is not None else ""
        note += " [PDF atașat]" if pdf is not None else ""
        state.history.extend([
            {"role": "user", "content": user_text + note},
            {"role": "assistant", "content": answer},
        ])
        del state.history[:-HISTORY_MESSAGES]
        return answer
