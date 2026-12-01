# Asistent atelier auto (Telegram + Claude)

Un bot de Telegram pentru atelier:

- 📷 **Poză talon** → mașina intră în baza de date locală (nr., VIN, marcă, model, an, cm³, kW, combustibil, proprietar), cu motorul probabil de confirmat.
- 🔢 **Scrii numărul** (ex. `BH12ABC`) → fișa mașinii și istoricul, instant, fără AI.
- 🛢 **Date tehnice** (ulei, normă, cantitate cu filtru, antigel, cutie, cupluri) → întâi din baza atelierului (✅ verificat). Dacă nu există, le caută în surse de încredere și le salvează ca „⚠️ de confirmat”. Le confirmi cu un buton.
- ⚠️ **Coduri de eroare**, scrise, din poza ecranului testerului sau din raportul PDF Launch → ce înseamnă, cauze probabile pentru motorul respectiv, ce verifici întâi, și ce a mers la cazurile rezolvate anterior în atelier.
- 🔩 **Piese** → lista cu specificații și link (sau text) de căutare la furnizor. `/piese` arată tot ce e de comandat.
- 📝 **Notițe** („am schimbat ambreiajul, 187000 km”) → în fișa mașinii.

Toate datele stau **local**, pe PC-ul atelierului (`date/atelier.db` + pozele). La AI ajung doar mesajul și poza curentă.

---

## Instalare pe mini-PC (Windows 11)

### 1. Python
Instalează **Python 3.12 sau mai nou** de pe python.org. La instalare bifează **„Add python.exe to PATH”**.

### 2. Botul de Telegram
1. În Telegram caută **@BotFather** → `/newbot` → alege un nume (ex. „Atelier Asistent”) și un username (ex. `atelier_ion_bot`).
2. Copiază **tokenul** primit (arată ca `123456789:AA...`).

### 3. Cheia API Claude
1. Fă cont pe **platform.claude.com** și încarcă credit (de ex. 20 $).
2. Setează o **limită lunară** de cheltuieli (de ex. 20 $).
3. Creează o cheie API (Settings → API keys).

### 4. Configurare
1. Copiază folderul `atelier-auto` pe PC (ex. `C:\atelier-auto`).
2. Copiază `.env.example` ca **`.env`** și completează `TELEGRAM_TOKEN` și `ANTHROPIC_API_KEY`.
3. Pentru backup pune `BACKUP_DIR` pe un stick sau HDD extern (ex. `E:\backup-atelier`).
4. Dublu-click pe **`start.bat`**. Prima pornire durează 1–2 minute, cât instalează pachetele.
5. Pe telefon, deschide botul în Telegram și scrie `/start`. Botul îți răspunde cu **ID-ul tău**.
6. Pune ID-ul în `.env` la `ALLOWED_USER_IDS` (mai multe ID-uri se despart prin virgulă), închide fereastra și pornește din nou `start.bat`.

Botul răspunde **doar** ID-urilor din `ALLOWED_USER_IDS`.

### 5. Pornire automată
- **Task Scheduler** → *Create Basic Task* → „La pornirea calculatorului” (*When the computer starts*) → *Start a program* → `C:\atelier-auto\start.bat`. La proprietăți bifează *Run whether user is logged on or not*.
- Din **BIOS**, setează *Restore on AC power loss* = **Power On**, ca PC-ul să pornească singur după o pană de curent.
- La setările de energie din Windows, alege ca PC-ul să **nu intre niciodată în Sleep**.

### 6. Raportul Launch direct în Telegram
Pe tableta Launch X431 PRO instalează Telegram și conectează-te cu același cont. După diagnoză deschizi raportul, apeși **Share/Trimite → Telegram → botul atelierului**. Botul citește PDF-ul și salvează codurile la mașina curentă.

---

## Exemple de folosire

| Scrii | Primești |
|---|---|
| 📷 poză talon | datele citite + butonul „Salvează” |
| `BH12ABC` | fișa + ultimele lucrări și coduri |
| `ulei` | tip, normă, cantitate cu filtru (✅ verificat sau ⚠️ de confirmat) |
| `antigel și cutie` | tip și cantități |
| `P0401 P2002` | interpretare + ce verifici + cazuri rezolvate în atelier |
| `a fost supapa EGR` | notează rezolvarea (data viitoare o recomandă) |
| `îmi trebuie plăcuțe și discuri față` | listă cu specificații și căutare la furnizor |
| `am schimbat distribuția, 190000 km` | notiță în fișă |
| `ce mașini am în lucru?` | mașinile din ultimele zile |
| `/piese` | tot ce e de comandat |
| `/nou` | începi o conversație nouă (altă mașină) |

Pentru notițe dictate folosește **microfonul de pe tastatură**. Mesajele vocale Telegram nu sunt încă suportate.

---

## Costuri și setări

- Modelul implicit e `claude-opus-5-5`. Pentru cost mai mic pune `CLAUDE_MODEL=claude-sonnet-5-5` în `.env`.
- Fișa mașinii la căutarea după număr nu folosește AI, deci nu costă nimic.
- Linkuri directe Bardi: `BARDI_SEARCH_URL=https://www.bardiauto.ro/webshop/cikkszam-kereso/{q}` (căutare după cod de piesă). Linkul apare doar la piesele pentru care asistentul știe codul OE; pentru restul dă textul de căutat.

## Backup
- Automat, zilnic la ora `BACKUP_HOUR` (implicit 20:00): copie a bazei de date (se păstrează ultimele 30) + pozele.
- Manual: comanda `/backup`.
- Dacă backup-ul eșuează (de ex. discul extern nu e conectat), primești mesaj pe Telegram.

## Date personale
Botul salvează doar numele proprietarului din talon. **Nu** salvează CNP sau adresă. Baza de date stă pe PC-ul atelierului: ține PC-ul cu parolă și backup-ul într-un loc sigur.

## Pentru dezvoltare
```
python -m venv venv
venv\Scripts\pip install -r requirements.txt pytest pytest-asyncio
venv\Scripts\python -m pytest
```
Structura: `atelier/db.py` (baza de date), `atelier/tools.py` (uneltele asistentului), `atelier/ai.py` (Claude: citire poze + asistent), `atelier/bot.py` (Telegram).
