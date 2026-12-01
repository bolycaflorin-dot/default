import json
from types import SimpleNamespace

import pytest

from atelier.ai import AnalizaPoza, Assistant
from atelier.db import Database, vehicle_card
from atelier.tools import ChatState, ToolBox
from atelier.util import (
    engine_key, format_plate, is_valid_vin, looks_like_plate, normalize_plate,
    parts_search_link, split_message,
)

LOGAN = {
    "nr_inmatriculare": "bh 12 abc", "vin": "UU14SDAG453123456", "marca": "DACIA",
    "model": "LOGAN", "cilindree_cm3": 1461, "putere_kw": 66, "combustibil": "Motorina",
    "proprietar": "Ion Popescu", "an_fabricatie": 2015,
}


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    yield d
    d.close()


# ---------------------------------------------------------------- util
def test_plates():
    assert normalize_plate("bh-12 abc") == "BH12ABC"
    assert looks_like_plate("BH 12 ABC")
    assert looks_like_plate("B 123 ABC")
    assert looks_like_plate("b12xyz")
    assert not looks_like_plate("P0401")
    assert not looks_like_plate("ulei pentru logan")
    assert format_plate("BH12ABC") == "BH-12-ABC"
    assert format_plate("B123ABC") == "B-123-ABC"


def test_vin():
    assert is_valid_vin("UU14SDAG453123456")
    assert not is_valid_vin("UU14SDAG45312345")   # 16 caractere
    assert not is_valid_vin("UU14SDAG45312345O")  # conține O


def test_links_and_split():
    assert parts_search_link("8200768913", "") is None
    assert parts_search_link(None, "https://x.ro/c/{q}") is None
    assert parts_search_link("8200 768.913", "https://x.ro/c/{q}") == "https://x.ro/c/8200768913"
    assert parts_search_link("AST-5129", "https://x.ro/c/{q}") == "https://x.ro/c/AST-5129"
    long = "\n".join(f"linia {i} " + "x" * 50 for i in range(200))
    chunks = split_message(long, 1000)
    assert all(len(c) <= 1000 for c in chunks)
    assert "".join(chunks) == long


# ------------------------------------------------------------------ db
def test_upsert_by_vin_then_plate(db):
    vid, existed = db.upsert_vehicle(LOGAN)
    assert not existed
    v = db.get_vehicle(vid)
    assert v["nr_inmatriculare"] == "BH12ABC"
    # Același VIN, proprietar nou -> actualizare, nu duplicat
    vid2, existed2 = db.upsert_vehicle({**LOGAN, "proprietar": "Maria Pop", "marca": None})
    assert (vid2, existed2) == (vid, True)
    v = db.get_vehicle(vid)
    assert v["proprietar"] == "Maria Pop" and v["marca"] == "DACIA"
    # Fără VIN, același număr -> aceeași mașină
    vid3, existed3 = db.upsert_vehicle({"nr_inmatriculare": "BH12ABC", "model": "LOGAN MCV"})
    assert (vid3, existed3) == (vid, True)


def test_find_vehicles(db):
    vid, _ = db.upsert_vehicle(LOGAN)
    db.upsert_vehicle({"nr_inmatriculare": "B123XYZ", "marca": "VW", "model": "GOLF",
                       "proprietar": "Vasile"})
    assert db.find_vehicles("BH-12-ABC")[0]["id"] == vid
    assert db.find_vehicles("popescu")[0]["id"] == vid
    assert db.find_vehicles("golf")[0]["marca"] == "VW"
    assert db.find_vehicles("") == []


def test_tech_data_verification(db):
    vid, _ = db.upsert_vehicle({**LOGAN})
    db.update_vehicle(vid, cod_motor="K9K", cod_motor_confirmat=1)
    key = db.engine_key_for(vid)
    assert key == engine_key("DACIA", "LOGAN", "K9K", 1461, 66)
    tid = db.save_tech_data(key, "Logan K9K", {"ulei_motor_vascozitate": "5W-30"}, "liqui-moly")
    assert db.get_tech_data(key)["verificat"] == 0
    db.verify_tech_data(tid)
    assert db.get_tech_data(key)["verificat"] == 1
    # Date noi peste cele verificate -> redevin neverificate
    db.save_tech_data(key, "Logan K9K", {"ulei_motor_vascozitate": "5W-40"}, "alta sursa")
    assert db.get_tech_data(key)["verificat"] == 0


def test_dtc_similar_cases(db):
    a, _ = db.upsert_vehicle(LOGAN)
    b, _ = db.upsert_vehicle({"nr_inmatriculare": "CJ10AAA", "vin": "UU14SDAG453999999",
                              "marca": "DACIA", "model": "SANDERO"})
    c, _ = db.upsert_vehicle({"nr_inmatriculare": "IS10BBB", "marca": "VW", "model": "GOLF"})
    for vid in (a, b, c):
        db.update_vehicle(vid, cod_motor="K9K" if vid != c else "CAYC")
    db.add_dtcs(b, [{"cod": "p0401"}], km=150000)
    db.resolve_dtc(b, "P0401", "curățat EGR")
    db.add_dtcs(c, [{"cod": "P0401"}])
    db.resolve_dtc(c, "P0401", "furtun vacuum")
    cases = db.similar_cases("P0401", a)
    assert [x["rezolvare"] for x in cases] == ["curățat EGR", "furtun vacuum"]
    assert db.get_vehicle(b)["ultim_km"] == 150000


def test_recent_and_card(db):
    vid, _ = db.upsert_vehicle(LOGAN)
    db.add_note(vid, "schimbat ulei", km=187000)
    assert db.recent_vehicles(7)[0]["id"] == vid
    card = vehicle_card(db.get_vehicle(vid))
    assert "BH-12-ABC" in card and "187.000" in card


def test_backup(db, tmp_path):
    db.upsert_vehicle(LOGAN)
    out = db.backup_to(tmp_path / "bk" / "copie.db")
    copy = Database(out)
    assert copy.find_vehicles("BH12ABC")
    copy.close()


# --------------------------------------------------------------- tools
def test_toolbox_flow(db):
    vid, _ = db.upsert_vehicle(LOGAN)
    tb = ToolBox(db, "https://furnizor.ro/cauta/{q}")
    st = ChatState()

    out, err = tb.run("selecteaza_vehicul", st, {"vehicul_id": vid})
    assert not err and st.vehicle_id == vid

    out, err = tb.run("citeste_date_tehnice", st, {"vehicul_id": vid})
    assert json.loads(out)["gasit"] is False

    out, err = tb.run("salveaza_date_tehnice", st, {
        "vehicul_id": vid, "descriere_motorizare": "Logan 1.5 dCi",
        "date": {"ulei_motor_cantitate_cu_filtru_l": "4.5"}, "sursa": "test"})
    assert not err and st.ui_actions and st.ui_actions[0][0] == "confirm_tehnic"

    out, err = tb.run("adauga_piese", st, {"vehicul_id": vid, "piese": [
        {"denumire": "Filtru ulei", "text_cautare": "filtru ulei logan", "cod_oe": "8200768913"},
        {"denumire": "Discuri față", "text_cautare": "disc frana fata logan"},
        {"denumire": "", "text_cautare": "gol"}]})
    piese = json.loads(out)["piese"]
    assert len(piese) == 2
    assert piese[0]["link_furnizor"] == "https://furnizor.ro/cauta/8200768913"
    assert piese[1]["link_furnizor"] is None

    out, err = tb.run("marcheaza_piese", st, {"piese_ids": [p["id"] for p in piese],
                                               "status": "comandat"})
    assert json.loads(out)["actualizate"] == 2
    assert json.loads(tb.run("piese_de_comandat", st, {})[0])["piese"] == []

    out, err = tb.run("noteaza_rezolvare", st, {"vehicul_id": vid, "cod": "P2002",
                                                "rezolvare": "regenerare DPF"})
    assert json.loads(out)["actualizate"] == 1

    out, err = tb.run("adauga_notita", st, {"vehicul_id": 999, "text": "x"})
    assert err
    out, err = tb.run("nu_exista", st, {})
    assert err


# ------------------------------------------------------------ agent loop
def _block(**kw):
    return SimpleNamespace(**kw)


class FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})  # instantaneu
        return self.responses.pop(0)


async def test_agent_runs_tools_and_keeps_text_history(db):
    vid, _ = db.upsert_vehicle(LOGAN)
    tb = ToolBox(db)
    fake = FakeMessages([
        SimpleNamespace(stop_reason="tool_use", content=[
            _block(type="text", text="Salvez."),
            _block(type="tool_use", id="t1", name="adauga_notita",
                   input={"vehicul_id": vid, "text": "schimbat plăcuțe", "km": 190000}),
        ]),
        SimpleNamespace(stop_reason="end_turn", content=[_block(type="text", text="✅ Notat.")]),
    ])
    client = SimpleNamespace(beta=SimpleNamespace(messages=fake))
    asst = Assistant(client, "claude-opus-5-5", tb)
    st = ChatState(vehicle_id=vid)

    answer = await asst.run_turn(st, "am schimbat plăcuțele, 190000 km")
    assert answer == "✅ Notat."
    assert db.get_vehicle(vid)["ultim_km"] == 190000
    # A doua cerere conține rezultatul uneltei
    second = fake.calls[1]["messages"]
    assert second[-1]["content"][0]["type"] == "tool_result"
    assert second[-1]["content"][0]["is_error"] is False
    # Contextul mașinii curente e trimis, iar istoricul păstrează doar text
    assert "fișa #" in fake.calls[0]["messages"][-1]["content"][-1]["text"]
    assert [m["role"] for m in st.history] == ["user", "assistant"]
    assert all(isinstance(m["content"], str) for m in st.history)
    assert fake.calls[0]["fallbacks"] == "default"


async def test_agent_refusal(db):
    fake = FakeMessages([SimpleNamespace(stop_reason="refusal", content=[])])
    asst = Assistant(SimpleNamespace(beta=SimpleNamespace(messages=fake)), "m", ToolBox(db))
    answer = await asst.run_turn(ChatState(), "ceva")
    assert "Nu pot" in answer


def test_photo_schema():
    a = AnalizaPoza.model_validate({
        "tip": "talon", "descriere": "talon",
        "talon": {"nr_inmatriculare": "BH12ABC", "cilindree_cm3": 1461}})
    assert a.talon.cilindree_cm3 == 1461 and a.coduri == []
