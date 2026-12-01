"""GUI: pages render, forms round-trip into listing.yaml / config, guards hold. No browser, no network."""
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from kassist import catalog, config, engine, llm
from kassist.config import DEFAULTS, Settings, _merge
from kassist.gui import create_app, forms, i18n
from kassist.inbox import conversation_row
from kassist.state import Store

DE = {"accept-language": "de-DE"}


@pytest.fixture
def gui(tmp_path, monkeypatch):
    src = tmp_path / "src"
    (src / "Helm").mkdir(parents=True)
    (src / "Helm" / "a.jpg").write_bytes(b"\xff\xd8\xff")
    (src / "Helm" / "listing.yaml").write_text(
        "approved: false\ntitle: Shark Helm Größe S\ndescription: Kaum getragen.\npricing: {start: 100, reduce_to: 90}\n",
        encoding="utf-8")
    (src / "Neu").mkdir()
    (src / "Neu" / "x_inserat_v1.md").write_text(
        "## Titel\nKVM-Switch 2x2 wie neu\n\n## Verkaufstext\nText.\n\n## Preise\n- Zielpreis: 42 EUR (mit 49 EUR einstellen)\n",
        encoding="utf-8")
    cfg_path = tmp_path / "config.yaml"
    raw = _merge(DEFAULTS, {"source_dir": str(src), "data_dir": str(tmp_path / "data"),
                            "sellers": {"alex": {"name": "Alex", "location": {"zipcode": "10115", "city": "Berlin"}}},
                            "text_blocks": {"legal": "Privatverkauf."},
                            "listing_defaults": {**DEFAULTS["listing_defaults"], "seller": "alex", "texts": ["legal"]}})
    config.save(raw, cfg_path)
    settings = config.load(cfg_path)
    monkeypatch.setattr(engine, "notify", lambda *a: None)
    return TestClient(create_app(settings, cfg_path)), settings, src, cfg_path


def test_i18n_tables_match():
    assert set(i18n.EN) == set(i18n.DE)
    assert i18n.pick("de-AT,de;q=0.9") == "de" and i18n.pick("en-US") == "en" and i18n.pick(None) == "en"


def test_pages_render_with_c22_assets(gui):
    c, settings, src, _ = gui
    for url in ("/", "/items/Helm", "/items/Neu", "/settings", "/settings/browse", "/inbox", "/log"):
        r = c.get(url, headers=DE)
        assert r.status_code == 200, url
        assert '/static/c22/css/c22.css' in r.text
    assert "Text stumpf übernehmen" in c.get("/items/Neu", headers=DE).text
    assert c.get("/static/c22/css/c22.css").status_code == 200
    assert c.get("/static/c22/js/basecoat.all.min.js").status_code == 200


def test_items_page_is_a_skeleton_and_rows_come_as_fragment(gui):
    c, settings, src, _ = gui
    from PIL import Image
    Image.new("RGB", (1600, 1200), (200, 30, 30)).save(src / "Helm" / "a.jpg", "JPEG")
    page = c.get("/", headers=DE).text
    assert 'class="ka-thumb skeleton"' in page and 'data-src="/fragments/items"' in page and "Shark" not in page
    rows = c.get("/fragments/items", headers=DE).text
    assert "/thumb/Helm/a.jpg?s=160" in rows and "noch keine Anzeige" in rows and "neu" in rows
    r = c.get("/thumb/Helm/a.jpg?s=160")
    small = Image.open(__import__("io").BytesIO(r.content))
    assert r.status_code == 200 and max(small.size) == 160
    cached = list((settings.data_dir / "thumbs").glob("*.jpg"))
    assert len(cached) == 1
    c.get("/thumb/Helm/a.jpg?s=150")                       # snaps to 160: same cache file
    assert len(list((settings.data_dir / "thumbs").glob("*.jpg"))) == 1
    assert c.get("/photo/Helm/a.jpg").content == (src / "Helm" / "a.jpg").read_bytes()
    assert c.get("/thumb/Helm/..%2F..%2Fconfig.yaml").status_code == 404
    (src / "Helm" / "b.jpg").write_bytes(b"not an image")
    assert c.get("/thumb/Helm/b.jpg").content == b"not an image"     # broken image: original as fallback


def test_editor_save_round_trips_all_fields_and_keeps_market(gui):
    c, settings, src, _ = gui
    catalog.write_market(src / "Helm", {"at": "2026-11-22 10:00", "query": "q", "offers": 3, "used": 3,
                                        "min": 80, "p25": 85, "median": 90, "p75": 95, "max": 99})
    form = {"approved": "on", "title": "Shark Helm Größe S", "description": "Zeile 1\r\n\r\nZeile 3",
            "texts": ["legal"], "seller": "alex", "category": "Auto, Rad & Boot > Motorradteile",
            "pricing.start": "110", "pricing.reduce_to": "95", "pricing.min_sale": "90", "pricing.type": "FIXED",
            "pricing.schedule.step": "10%", "fixed_step": "on", "availability.until": "2027-03-31", "shipping.enabled": "true",
            "shipping.options": ["DHL_2", "Hermes_S"], "republish.enabled": "false", "price_check.exclude": "visier, pinlock",
            "attributes": "condition: like_new"}
    r = c.post("/items/Helm", data=form, follow_redirects=False)
    assert r.status_code == 303
    text = (src / "Helm" / "listing.yaml").read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    assert data["approved"] is True and data["description"] == "Zeile 1\n\nZeile 3\n"
    assert data["pricing"] == {"start": 110, "reduce_to": 95, "min_sale": 90, "type": "FIXED",
                               "schedule": {"hold_days": None, "steps": None, "step": "10%", "every_days": None}}
    assert data["shipping"] == {"enabled": True, "options": ["DHL_2", "Hermes_S"]} and data["republish"]["enabled"] is False
    assert data["price_check"]["exclude"] == ["visier", "pinlock"] and data["attributes"] == {"condition": "like_new"}
    assert data["market"][0]["median"] == 90 and text.count(catalog.MARKET_MARKER) == 1
    li = catalog.load_listing(src / "Helm", settings.catalog())
    assert li.approved and li.schedule.hold_days == 14 and li.description.endswith("Privatverkauf.")
    page = c.get("/items/Helm", headers=DE).text
    assert 'value="110"' in page and 'value="Hermes_S" checked' in page and "visier, pinlock" in page


def test_editor_rejects_invalid_values_without_writing(gui):
    c, settings, src, _ = gui
    before = (src / "Helm" / "listing.yaml").read_text(encoding="utf-8")
    r1 = c.post("/items/Helm", data={"title": "Helm Größe S", "description": "x", "pricing.start": "50",
                                      "pricing.reduce_to": "60"})
    r2 = c.post("/items/Helm", data={"title": "Helm Größe S", "description": "x", "pricing.start": "abc"})
    assert (src / "Helm" / "listing.yaml").read_text(encoding="utf-8") == before
    assert "floor" in r1.text and "not a number" in r2.text           # error shown after the redirect


def test_import_template_new_item_and_photo_upload(gui):
    c, settings, src, _ = gui
    c.post("/items/Neu/import")
    assert catalog.load_listing(src / "Neu", settings.catalog()).schedule.start == 49
    c.post("/items/new", data={"name": "Rasierer Braun"})
    assert (src / "Rasierer Braun").is_dir()
    c.post("/items/Rasierer Braun/template")
    assert "pricing:" in (src / "Rasierer Braun" / "listing.yaml").read_text(encoding="utf-8")
    c.post("/items/Rasierer Braun/photos", files=[("files", ("b.jpg", b"\xff\xd8", "image/jpeg")),
                                                   ("files", ("evil.sh", b"#!", "text/plain")),
                                                   ("files", ("../../x.jpg", b"\xff\xd8", "image/jpeg"))])
    names = sorted(p.name for p in (src / "Rasierer Braun").iterdir())
    assert names == ["b.jpg", "listing.yaml", "x.jpg"] and not (src.parent / "x.jpg").exists()


def test_path_tricks_are_refused(gui):
    c, settings, src, _ = gui
    (src.parent / "secret.jpg").write_bytes(b"x")
    assert c.get("/photo/..%2F/secret.jpg").status_code == 404
    assert c.get("/photo/Helm/..%2F..%2Fsecret.jpg").status_code == 404
    assert c.post("/items/new", data={"name": "../out"}, follow_redirects=False).status_code == 303
    assert not (src.parent / "out").exists()
    assert c.post("/items/.hidden/template", follow_redirects=False).status_code == 303


def test_host_and_origin_guard(gui):
    c, *_ = gui
    assert c.get("/", headers={"host": "evil.example"}).status_code == 403
    r = c.post("/items/new", data={"name": "X"}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403
    assert c.post("/items/new", data={"name": "Y"}, headers={"origin": "http://127.0.0.1:8765"},
                  follow_redirects=False).status_code == 303


def test_settings_save_and_folder_choice(gui, tmp_path):
    c, settings, src, cfg_path = gui
    data = {"source_dir": str(src), "seller.key": ["alex", "sam", ""], "seller.name": ["Alex", "Sam", ""],
            "seller.zipcode": ["10115", "", ""], "seller.city": ["Berlin", "", ""],
            "block.key": ["legal", "pay", ""], "block.text": ["Privatverkauf.", "Bar oder PayPal.", ""],
            "d.seller": "sam", "d.texts": ["legal", "pay"], "d.type": "NEGOTIABLE", "d.hold_days": "7", "d.step": "3", "d.steps": "4",
            "d.every_days": "7", "d.after_days": "14", "d.max": "1", "d.republish": "on",
            "l.max_publish": "2", "l.max_actions": "5", "l.pause_min": "30", "l.pause_max": "90",
            "llm.command": "claude -p --model sonnet"}
    assert c.post("/settings", data=data, follow_redirects=False).status_code == 303
    saved = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert saved["sellers"]["sam"] == {"name": "Sam"} and saved["text_blocks"]["pay"] == "Bar oder PayPal."
    assert saved["listing_defaults"]["seller"] == "sam" and saved["listing_defaults"]["texts"] == ["legal", "pay"]
    assert saved["limits"] == {"max_publish": 2, "max_actions": 5, "pause_seconds": [30, 90]}
    assert settings.raw["listing_defaults"]["pricing"]["schedule"]["hold_days"] == 7     # reloaded in place
    assert settings.raw["listing_defaults"]["pricing"]["schedule"]["steps"] == 4
    c.post("/settings", data=dict(data, **{"d.steps": ""}))
    assert settings.raw["listing_defaults"]["pricing"]["schedule"]["steps"] == 3          # empty = default (3 equal steps)
    bad = dict(data, **{"d.seller": "nobody"})
    c.post("/settings", data=bad)
    assert yaml.safe_load(cfg_path.read_text(encoding="utf-8"))["listing_defaults"]["seller"] == "sam"
    other = tmp_path / "other"
    other.mkdir()
    (other / "Sub").mkdir()
    assert "Sub" in c.get(f"/settings/browse?path={other}").text
    c.post("/settings/folder", data={"path": str(other)})
    assert settings.source_dir == other


def test_inbox_thread_and_send(gui, monkeypatch):
    c, settings, *_ = gui
    store = Store(settings.db_path)
    store.upsert_conversation(conversation_row({"id": "c1", "buyerName": "Anna", "adTitle": "Helm"}))
    store.add_message({"id": "m1", "conversation_id": "c1", "outgoing": 0, "text": "Gehen 60?", "sent_at": "1"})
    did = store.add_draft("c1", "[SCAM?]\nLieber Abholung.", "m1")
    store.close()
    sent = []
    monkeypatch.setattr(engine, "send_reply", lambda s, st, cid, text, draft_id=None: sent.append((cid, text, draft_id)))
    page = c.get("/inbox/c1").text
    assert "Gehen 60?" in page and "Lieber Abholung." in page
    c.post("/inbox/c1/send", data={"text": "[SCAM?]\nLieber Abholung.", "draft_id": str(did)})
    assert sent == [("c1", "Lieber Abholung.", did)]
    c.post("/inbox/c1/send", data={"text": "  ", "draft_id": ""})
    assert len(sent) == 1


def test_price_check_from_editor_shows_market(gui, monkeypatch):
    c, settings, src, _ = gui

    def fake(settings_, store, key=None, query=None, ai=False, **kw):
        catalog.write_market(src / key, {"at": "2026-11-22 12:00", "query": query or "Helm", "offers": 5, "used": 4,
                                         "min": 70, "p25": 80, "median": 88, "p75": 92, "max": 99,
                                         "ai": {"comparable": 3, "median": 85, "suggestion":
                                                {"start": 99, "reduce_to": 89, "min_sale": 80}, "note": "Passt."}})
        return {"query": "Helm", "median": 88, "ai": {"median": 85}}
    monkeypatch.setattr(engine, "price_check", fake)
    c.post("/items/Helm/prices", data={"ai": "on"})
    page = c.get("/items/Helm", headers=DE).text
    assert "88" in page and "99 → 89 €" in page and "Passt." in page


def test_form_helpers_reverse_each_other():
    raw = {"approved": True, "title": "T T T T T", "description": "a\nb\n", "pricing": {"start": 5, "reduce_to": 4},
           "shipping": {"enabled": False}, "price_check": {"exclude": ["x", "y"]}, "attributes": {"k": "v"}}
    form = forms.listing_form(raw)
    back = forms.listing_values(form, ["legal"])
    assert back["pricing"] == {"start": 5, "reduce_to": 4} and back["shipping"] == {"enabled": False}
    assert back["description"] == "a\nb\n" and back["price_check"]["exclude"] == ["x", "y"]
    assert back["attributes"] == {"k": "v"} and back["texts"] == ["legal"] and back["approved"] is True


def _jpeg(color=(200, 10, 10)):
    return b"\xff\xd8\xff\xe0" + bytes(color) * 10


def test_editor_has_action_card_help_plan_and_categories(gui):
    c, settings, src, _ = gui
    page = c.get("/items/Helm", headers=DE).text
    assert 'class="ka-actions-grid"' in page and "Speichern" in page and "data-approve" not in page   # no approve toggle
    assert "Anzeige aufgeben</span></button>" in page
    assert "data-confirm" not in page.split('class="btn ka-state"', 1)[1].split(">", 1)[0]   # no extra question
    head = page.split('class="ka-actions-grid"', 1)[1].split("</header>", 1)[0]
    menu = head.split('id="more-menu"', 1)[1].split("</details>", 1)[0]
    visible = head.replace(menu, "")
    assert visible.count('data-size="icon"') == 1 and 'form="f-reserve"' in visible     # pause beside the main action
    assert "Anzeige aufgeben</span></button>" in visible and visible.index("more-menu") < visible.index("ka-state")
    for form in ('data-open="sold-dialog"', 'form="f-withdraw"', 'form="f-archive"', 'form="f-trash"'):
        assert form in menu, form                                                    # the rest under "More"
    assert menu.index("f-withdraw") < menu.index("<hr>") < menu.index("f-archive")   # Kleinanzeigen above, local below
    assert 'class="ka-menu-item ka-danger" form="f-trash"' in menu
    bar = page.split('class="ka-savebar" id="unsaved"', 1)[1].split("</div>", 1)[0]
    assert "hidden" in bar.split(">", 1)[0] and 'id="discard"' in bar and 'form="listing-form"' in bar and "Speichern" in bar
    assert "Pflicht vor dem Aufgeben" in page and "Preisverlauf" in page and "Ende der Senkung" in page
    assert '<script type="application/json" id="cat-data">' in page and "PC-Zub" in page
    assert 'class="ka-about"' in page and "github.com/Ollornog" in page and "/static/icon.svg" in page
    # approved in listing.yaml (no toggle in the page any more)
    c.post("/items/Helm", data={"approved": "on", "title": "Shark Helm Größe S", "description": "x",
                                "pricing.start": "100", "category": "Auto, Rad & Boot > Motorradteile & Zubehör"})
    page = c.get("/items/Helm", headers=DE).text
    assert "Anzeige aufgeben</span></button>" in page
    assert 'data-confirm="Anzeige jetzt' not in page                                    # approved (yaml): no extra question
    assert 'data-icon-lu="trash"' in page and 'data-icon-lu="archive"' in page


def test_photo_order_cover_and_skip_saved_with_form(gui):
    c, settings, src, _ = gui
    for n in ("b.jpg", "c.jpg"):
        (src / "Helm" / n).write_bytes(_jpeg())
    form = {"title": "Shark Helm Größe S", "description": "Kaum getragen.", "pricing.start": "100",
            "photos.order": ["c.jpg", "a.jpg", "b.jpg"], "photos.skip": ["a.jpg"]}
    c.post("/items/Helm", data=form)
    li = catalog.load_listing(src / "Helm", settings.catalog())
    assert [p.name for p in li.images] == ["c.jpg", "b.jpg"]
    page = c.get("/items/Helm").text
    assert page.index("/photo/Helm/c.jpg") < page.index("/photo/Helm/b.jpg") < page.index("/photo/Helm/a.jpg")


def test_crop_saves_copy_replaces_original_in_order(gui):
    c, settings, src, _ = gui
    (src / "Helm" / "b.jpg").write_bytes(_jpeg())
    r = c.post("/items/Helm/photos/crop", data={"source": "a.jpg"}, files={"file": ("crop.jpg", _jpeg(), "image/jpeg")})
    assert r.json() == {"name": "a-crop1.jpg"}
    li = catalog.load_listing(src / "Helm", settings.catalog())
    assert [p.name for p in li.images] == ["a-crop1.jpg", "b.jpg"] and (src / "Helm" / "a.jpg").exists()
    r = c.post("/items/Helm/photos/crop", data={"source": "a.jpg"}, files={"file": ("crop.jpg", _jpeg(), "image/jpeg")})
    assert r.json()["name"] == "a-crop2.jpg"
    assert c.post("/items/Helm/photos/crop", data={"source": "../x.jpg"},
                  files={"file": ("c.jpg", _jpeg(), "image/jpeg")}).status_code == 400
    assert c.post("/items/Helm/photos/crop", data={"source": "a.jpg"},
                  files={"file": ("c.jpg", b"<svg/>", "image/jpeg")}).status_code == 400


def test_run_now_approves_first_and_calls_engine_for_this_item(gui, monkeypatch):
    c, settings, src, _ = gui
    calls = []
    monkeypatch.setattr(engine, "run_item", lambda s, st, key: calls.append(key) or f"{key}: published")
    r = c.post("/items/Helm/run")                         # no category: approval refused, nothing sent
    assert calls == [] and "category" in r.text.lower()
    raw = yaml.safe_load((src / "Helm" / "listing.yaml").read_text(encoding="utf-8"))
    raw["category"] = "Auto, Rad & Boot > Motorradteile & Zubehör"
    catalog.save_listing(src / "Helm", raw, settings.catalog())
    r = c.post("/items/Helm/run")
    assert calls == ["Helm"] and "published" in r.text
    assert catalog.load_listing(src / "Helm", settings.catalog()).approved


def test_bot_error_summary_reads_error_lines():
    from kassist.bot import BotResult
    out = ("banner\n[INFO] Config: x\n2026-11-22 16:26:24,862 [ERROR] 1 validation error for [ads/kvm.yaml]:\n"
           "- category: Field required\n[INFO] done\n")
    assert BotResult(False, out).error == "1 validation error for [ads/kvm.yaml]:\n- category: Field required"
    assert BotResult(False, "a\nb\nc").error == "a\nb\nc"


def test_price_plan_dates_and_end():
    from datetime import date
    from kassist.gui.viewmodels import price_plan
    from kassist.pricing import PriceSchedule
    plan = price_plan(PriceSchedule(49, 42, 14, "5", 7), date(2026, 11, 22))
    assert [(s["day"].isoformat(), s["price"], s["last"]) for s in plan] == [
        ("2026-11-22", 49, False), ("2026-12-06", 44, False), ("2026-12-13", 42, True)]
    assert price_plan(PriceSchedule(49, 49), date(2026, 11, 22)) == [{"day": date(2026, 11, 22), "price": 49, "last": True}]


def test_plan_is_shown_while_listing_is_invalid(gui):
    c, settings, src, _ = gui
    (src / "Helm" / "listing.yaml").write_text(
        "approved: true\ntitle: Shark Helm Größe S\ndescription: x\npricing: {start: 100, reduce_to: 90}\n", encoding="utf-8")
    page = c.get("/items/Helm", headers=DE).text
    assert "category is required" in page and "Ende der Senkung" in page and "Anzahl Senkungen" in page


def test_settings_auto_and_browser_switches(gui):
    c, settings, src, cfg_path = gui
    base = {"source_dir": str(src), "seller.key": ["alex"], "seller.name": ["Alex"], "seller.zipcode": ["10115"],
            "seller.city": ["Berlin"], "block.key": ["legal"], "block.text": ["Privatverkauf."], "d.seller": "alex",
            "d.texts": ["legal"], "d.type": "NEGOTIABLE", "l.max_publish": "3", "l.max_actions": "8",
            "l.pause_min": "45", "l.pause_max": "150", "llm.command": "claude -p"}
    c.post("/settings", data=dict(base, **{"a.enabled": "on", "a.sync_hours": "12", "a.inbox_minutes": "10",
                                           "b.show_during_actions": "on"}))
    assert settings.raw["auto"] == {"enabled": True, "on_start": False, "sync_minutes": 720, "inbox_minutes": 10}
    assert settings.raw["browser"] == {"start_minimized": False, "show_during_actions": True, "close_with_window": False}
    r = c.post("/settings", data=dict(base, **{"a.sync_hours": "0.5", "a.inbox_minutes": "1"}))
    assert "at most every" in r.text and settings.raw["auto"]["sync_minutes"] == 720          # too often: refused


def test_staged_changes_banner_and_approve_button(gui):
    c, settings, src, _ = gui
    from kassist import catalog as cat_mod
    (src / "Helm" / "listing.yaml").write_text(
        "approved: true\ntitle: Shark Helm Größe S\ndescription: x\ncategory: Auto, Rad & Boot\npricing: {start: 100}\n",
        encoding="utf-8")
    li = cat_mod.load_listing(src / "Helm", settings.catalog())
    store = Store(settings.db_path)
    store.save_item(ItemState("Helm", status="online", ad_id=7, price=100, published_hash="old",
                              approved_hash="old", published_snapshot='{"title": "Alter Titel"}'))
    store.close()
    page = c.get("/items/Helm", headers=DE).text
    card = page.split('class="card ka-stand"', 1)[1].split("</section>", 1)[0]          # in the state card, no banner
    assert "<dt>Geändert</dt>" in card and "<dd class=\"ka-staged\" data-variant=\"pending\">Titel, " in card and "<small>noch nicht übertragen" in card and 'class="alert"' not in page
    assert "Änderungen übertragen</span></button>" in page
    store = Store(settings.db_path)                       # approved but not sent yet (e.g. the send failed)
    engine.approve_changes(settings, store, "Helm")
    store.close()
    page = c.get("/items/Helm", headers=DE).text
    assert "geht mit dem nächsten Sync raus" in page


from kassist.state import ItemState  # noqa: E402


def test_ai_settings_store_key_and_test_button(gui, monkeypatch):
    c, settings, src, cfg_path = gui
    from kassist import llm
    base = {"source_dir": str(src), "seller.key": ["alex"], "seller.name": ["Alex"], "seller.zipcode": ["10115"],
            "seller.city": ["Berlin"], "block.key": ["legal"], "block.text": ["Privatverkauf."], "d.seller": "alex",
            "d.texts": ["legal"], "d.type": "NEGOTIABLE", "l.max_publish": "3", "l.max_actions": "8",
            "l.pause_min": "45", "l.pause_max": "150", "llm.command": "claude -p",
            "llm.provider": "mistral", "llm.model": "mistral-medium-2508", "llm.key": "sk-test"}
    monkeypatch.setattr(llm, "mistral_models", lambda key=None: ["mistral-medium-2508", "mistral-small-2506"])
    c.post("/settings", data=base)
    assert config.load_secrets()["MISTRAL_API_KEY"] == "sk-test"
    assert settings.raw["llm"]["provider"] == "mistral" and settings.raw["llm"]["model"] == "mistral-medium-2508"
    assert "sk-test" not in cfg_path.read_text(encoding="utf-8")
    page = c.get("/settings", headers=DE).text
    assert "sk-test" not in page and "gespeichert – leer lassen" in page and "mistral-small-2506" in page
    r = c.post("/settings", data=dict(base, **{"llm.model": "mistral-large-latest", "llm.key": ""}))
    assert "pinned model" in r.text and settings.raw["llm"]["model"] == "mistral-medium-2508"
    asked = []
    monkeypatch.setattr(llm, "ask", lambda s, provider, prompt, json_mode=False: asked.append(provider) or "Ja, bereit.")
    r = c.post("/settings/ai-test?provider=command", data=dict(base, **{"llm.key": ""}))
    assert "command: Ja, bereit." in r.text and asked == ["command"]       # the button tests its own provider
    assert "❌" in c.post("/settings/ai-test?provider=evil", data=dict(base, **{"llm.key": ""})).text


def test_ai_settings_both_providers_and_fallback_switch(gui, monkeypatch):
    c, settings, src, cfg_path = gui
    from kassist import llm
    base = {"source_dir": str(src), "seller.key": ["alex"], "seller.name": ["Alex"], "seller.zipcode": ["10115"],
            "seller.city": ["Berlin"], "block.key": ["legal"], "block.text": ["Privatverkauf."], "d.seller": "alex",
            "d.texts": ["legal"], "d.type": "NEGOTIABLE", "l.max_publish": "3", "l.max_actions": "8",
            "l.pause_min": "45", "l.pause_max": "150", "llm.command": "cat",
            "llm.provider": "command", "llm.model": "mistral-medium-2508", "llm.key": "sk-test", "llm.fallback": "on"}
    monkeypatch.setattr(llm, "mistral_models", lambda key=None: ["mistral-medium-2508"])
    c.post("/settings", data=base)
    cfg = settings.raw["llm"]
    assert cfg["provider"] == "command" and cfg["model"] == "mistral-medium-2508" and cfg["fallback"] is True
    page = c.get("/settings", headers=DE).text
    assert page.count("✅ eingerichtet") == 2 and "Claude (lokales Programm)" in page and "mistral-medium-2508" in page
    c.post("/settings", data={k: v for k, v in base.items() if k != "llm.fallback"})
    assert settings.raw["llm"]["fallback"] is False


def test_reply_mode_setting(gui):
    c, settings, src, cfg_path = gui
    base = {"source_dir": str(src), "seller.key": ["alex"], "seller.name": ["Alex"], "seller.zipcode": ["10115"],
            "seller.city": ["Berlin"], "block.key": ["legal"], "block.text": ["Privatverkauf."], "d.seller": "alex",
            "d.texts": ["legal"], "d.type": "NEGOTIABLE", "l.max_publish": "3", "l.max_actions": "8",
            "l.pause_min": "45", "l.pause_max": "150", "llm.command": "claude -p"}
    c.post("/settings", data=dict(base, **{"r.mode": "auto", "r.max_auto": "2"}))
    assert settings.raw["replies"] == {"mode": "auto", "max_auto": 2}
    r = c.post("/settings", data=dict(base, **{"r.mode": "auto", "r.max_auto": "50"}))
    assert "1 to 10" in r.text and settings.raw["replies"]["max_auto"] == 2
    page = c.get("/settings", headers=DE).text
    assert "Antworten an Käufer" in page and 'value="auto" checked' in page


def test_camera_capture_saves_jpeg_with_unique_names(gui):
    c, settings, src, _ = gui
    jpeg = b"\xff\xd8\xff\xe0camera"
    names = [c.post("/items/Helm/photos/capture", files={"file": ("camera.jpg", jpeg, "image/jpeg")}).json()["name"]
             for _ in range(2)]
    assert names[0].startswith("cam-") and names[0] != names[1]
    assert all((src / "Helm" / n).read_bytes() == jpeg for n in names)
    assert c.post("/items/Helm/photos/capture", files={"file": ("x.jpg", b"<svg/>", "image/jpeg")}).status_code == 400
    assert c.post("/items/nope/photos/capture", files={"file": ("x.jpg", jpeg, "image/jpeg")}).status_code == 400
    assert 'id="cam-open"' in c.get("/items/Helm").text


def _fake_bot(monkeypatch):
    from kassist import bot
    calls = []
    monkeypatch.setattr(bot, "set_active_only", lambda *a: None)
    monkeypatch.setattr(engine, "run_bot", lambda s, cmd, ads=None: calls.append((cmd, ads)) or bot.BotResult(True, "ok"))
    return calls


def test_trash_and_archive_delete_an_online_ad_first(gui, monkeypatch):
    c, settings, src, _ = gui
    calls = _fake_bot(monkeypatch)
    store = Store(settings.db_path)
    store.save_item(ItemState("Helm", status="online", ad_id=7))
    store.close()
    c.post("/items/Helm/trash")
    assert calls == [("delete", "7")] and not (src / "Helm").exists()
    moved = list((src / ".papierkorb").iterdir())
    assert len(moved) == 1 and moved[0].name.startswith("Helm-") and (moved[0] / "listing.yaml").is_file()
    assert "Helm" not in c.get("/fragments/items").text                     # hidden from the list
    store = Store(settings.db_path)
    assert store.item("Helm").status == "new"                                # state row removed
    store.close()
    assert c.post("/items/.papierkorb/trash", follow_redirects=False).status_code == 303
    r = c.post("/items/Neu/archive", headers=DE)                             # never online: no bot call
    assert "Archiviert" in r.text and calls == [("delete", "7")] and (src / "archiv" / "Neu").is_dir()
    assert "archiv" not in c.get("/fragments/items").text
    assert c.get("/items/archiv", follow_redirects=False).status_code == 303


def test_settings_rows_have_delete_buttons(gui):
    c, *_ = gui
    page = c.get("/settings", headers=DE).text
    assert page.count("data-delete-row") >= 2


def test_success_banners_say_what_happened(gui):
    c, settings, src, _ = gui
    r = c.post("/items/Helm", data={"title": "Shark Helm Größe S", "description": "x", "pricing.start": "100"}, headers=DE)
    assert "✅ Gespeichert." in r.text
    r = c.post("/items/Helm/photos", files=[("files", ("n.jpg", b"\xff\xd8", "image/jpeg"))], headers=DE)
    assert "✅ 1 Foto(s) hinzugefügt." in r.text
    r = c.post("/items/Helm", data={"title": "Shark Helm Größe S", "description": "x", "pricing.start": "100"},
               headers={"accept-language": "en"})
    assert "✅ Saved." in r.text


def test_text_block_order_follows_the_form(gui):
    c, settings, src, cfg_path = gui
    base = {"source_dir": str(src), "seller.key": ["alex"], "seller.name": ["Alex"], "seller.zipcode": ["10115"],
            "seller.city": ["Berlin"], "d.seller": "alex", "d.type": "NEGOTIABLE", "l.max_publish": "3",
            "l.max_actions": "8", "l.pause_min": "45", "l.pause_max": "150", "llm.command": "claude -p",
            "block.key": ["pay", "legal", ""], "block.text": ["Bar.", "Privatverkauf.", ""], "d.texts": ["pay", "legal"]}
    c.post("/settings", data=base)
    assert list(settings.raw["text_blocks"]) == ["pay", "legal"]
    page = c.get("/settings").text
    assert page.index('value="pay"') < page.index('value="legal"') and "ka-grip" in page



def test_fixed_step_switch_in_the_editor(gui):
    c, settings, src, _ = gui
    base = {"title": "Shark Helm Größe S", "description": "x", "pricing.start": "100", "pricing.reduce_to": "80",
            "pricing.schedule.steps": "4", "pricing.schedule.step": "7"}
    c.post("/items/Helm", data=base)                                   # switch off: steps count, step ignored
    li = catalog.load_listing(src / "Helm", settings.catalog())
    assert li.schedule.count == 4
    c.post("/items/Helm", data=dict(base, fixed_step="on"))           # switch on: fixed 7 EUR, count ignored
    li = catalog.load_listing(src / "Helm", settings.catalog())
    assert li.schedule.count == 0 and li.schedule.step == "7"
    assert 'name="fixed_step" id="fixed-step" checked' in c.get("/items/Helm").text
    c.post("/items/Helm", data=dict(base, **{"pricing.schedule.steps": ""}))   # off, no count: step not kept
    assert catalog.load_raw(src / "Helm")["pricing"]["schedule"].get("step") is None
    assert catalog.load_listing(src / "Helm", settings.catalog()).schedule.count == 3


def test_names_keep_their_case_and_match_any_case(gui):
    c, settings, src, cfg_path = gui
    base = {"source_dir": str(src), "seller.key": ["Alex"], "seller.name": ["Alex B."], "seller.zipcode": ["10115"],
            "seller.city": ["Berlin"], "d.seller": "Alex", "d.type": "NEGOTIABLE", "l.max_publish": "3",
            "l.max_actions": "8", "l.pause_min": "45", "l.pause_max": "150", "llm.command": "claude -p",
            "block.key": ["Rechtliches"], "block.text": ["Privatverkauf."], "d.texts": ["Rechtliches"]}
    c.post("/settings", data=base)
    assert "Alex" in settings.raw["sellers"] and settings.raw["listing_defaults"]["seller"] == "Alex"
    (src / "Helm" / "listing.yaml").write_text("title: Shark Helm Größe S\ndescription: x\nseller: ALEX\n"
                                               "texts: [RECHTLICHES]\npricing: {start: 100}\n", encoding="utf-8")
    li = catalog.load_listing(src / "Helm", settings.catalog())
    assert li.seller == "Alex" and li.contact["name"] == "Alex B." and li.description.endswith("Privatverkauf.")


def test_folder_scan_is_cached_until_kassist_changes_something(gui, monkeypatch):
    c, settings, src, _ = gui
    calls = []
    real = catalog.scan
    monkeypatch.setattr(catalog, "scan", lambda *a, **k: calls.append(1) or real(*a, **k))
    c.get("/fragments/items")
    c.get("/fragments/items")
    assert len(calls) == 1                                        # second view from the cache
    (src / "Neu2").mkdir()
    assert "Neu2" not in c.get("/fragments/items").text           # outside change: shows after the TTL …
    c.post("/items/Helm", data={"title": "Shark Helm Größe S", "description": "x", "pricing.start": "100"})
    assert "Neu2" in c.get("/fragments/items").text and len(calls) == 2   # … or after any change by kassist


def test_static_files_cached_and_versioned(gui):
    c, *_ = gui
    page = c.get("/").text
    assert "/static/app.css?v=" in page and "/static/c22/css/c22.css?v=" in page
    assert c.get("/static/app.css").headers["cache-control"] == "max-age=86400"
    assert "cache-control" not in {k.lower() for k in c.get("/fragments/items").headers}


def test_inbox_is_a_skeleton_with_rows_as_fragment(gui):
    c, settings, *_ = gui
    store = Store(settings.db_path)
    store.upsert_conversation(conversation_row({"id": "c9", "buyerName": "Ben", "adTitle": "Helm"}))
    store.close()
    page = c.get("/inbox", headers=DE).text
    assert 'data-src="/fragments/inbox"' in page and "Ben" not in page
    rows = c.get("/fragments/inbox", headers=DE).text
    assert "Ben" in rows and "/inbox/c9" in rows


def test_model_list_is_cached_per_key(monkeypatch):
    from kassist import llm
    calls = []
    monkeypatch.setattr(llm, "_request", lambda path, key, body=None, timeout=60: calls.append(key) or {"data": [{"id": "m-1"}]})
    assert llm.mistral_models("k1") == ["m-1"] and llm.mistral_models("k1") == ["m-1"] and calls == ["k1"]
    llm.mistral_models("k2")
    assert calls == ["k1", "k2"]


def test_condition_texts_are_editable(gui):
    c, settings, src, cfg_path = gui
    base = {"source_dir": str(src), "seller.key": ["alex"], "seller.name": ["Alex"], "seller.zipcode": ["10115"],
            "seller.city": ["Berlin"], "block.key": ["legal"], "block.text": ["Privatverkauf."], "d.seller": "alex",
            "d.texts": ["legal"], "d.type": "NEGOTIABLE", "l.max_publish": "3", "l.max_actions": "8",
            "l.pause_min": "45", "l.pause_max": "150", "llm.command": "cat", "cond.defect": "Kaputt, nur Teile."}
    c.post("/settings", data=base)
    assert settings.catalog().condition_texts["defect"] == "Kaputt, nur Teile."
    assert settings.catalog().condition_texts["new"].startswith("Zustand: neu")   # others keep the default
    assert "Kaputt, nur Teile." in cfg_path.read_text(encoding="utf-8")


def test_facts_in_editor(gui):
    c, settings, src, _ = gui
    page = c.get("/items/Helm", headers=DE).text
    assert 'name="facts.condition"' in page and "Gebraucht, wie neu" in page and 'name="facts.market_new"' in page
    assert "idealo" not in page and 'id="facts-preview"' in page and 'name="fx.label"' in page
    c.post("/items/Helm", data={"title": "Shark Helm Größe S", "description": "x", "pricing.start": "100",
                                "facts.condition": "new_sealed", "facts.condition.show": "on",
                                "facts.purchase_price": "199,00", "facts.market_used": "80",
                                "fx.label": ["Lieferumfang", "Gekauft", ""], "fx.value": ["Visier", "2023", ""],
                                "fx.show": ["0"]})
    facts = catalog.load_raw(src / "Helm")["facts"]
    assert facts["condition"] == {"value": "new_sealed", "show": True}
    assert facts["purchase_price"] == {"value": 199, "show": False} and facts["market_used"] == {"value": 80, "show": False}
    assert facts["extra"] == [{"label": "Lieferumfang", "value": "Visier", "show": True},
                              {"label": "Gekauft", "value": "2023", "show": False}]
    form = c.get("/items/Helm", headers=DE).text
    assert 'value="new_sealed" data-text="Zustand: neu und originalverpackt (OVP)." selected' in form
    assert 'value="Gekauft"' in form and 'name="fx.show" value="1" data-fact-show' in form
    assert "Zustandstexte" in c.get("/settings", headers=DE).text


def test_median_button_from_the_last_price_check(gui):
    c, settings, src, _ = gui
    catalog.write_market(src / "Helm", {"date": "2026-11-22", "median": 85, "min": 50, "max": 120})
    page = c.get("/items/Helm", headers=DE).text
    assert 'data-take=\'{"f-market_used": 85}\'' in page and "KI " not in page.split('id="median-take"')[1].split("</div>")[0]


def test_ai_figures_can_be_taken_over(gui):
    c, settings, src, _ = gui
    catalog.write_market(src / "Helm", {"at": "2026-11-22 12:00", "median": 85, "ai": {
        "comparable": 3, "median": 80, "new_price": 249, "new_price_note": "UVP 2021",
        "suggestion": {"start": 99, "reduce_to": 89, "min_sale": 80}, "note": "Markt gesättigt."}})
    page = c.get("/items/Helm", headers=DE).text
    card = page.split('id="market-card"')[1]                                   # AI text, then suggestion, then the check
    assert card.index("Markt gesättigt.") < card.index("KI-Vorschlag:") < card.index('value="prices"')
    median = page.split('id="median-take"')[1].split("</div>")[0]
    assert 'data-take=\'{"f-market_used": 85}\'' in median and 'data-take=\'{"f-market_used": 80}\'' in median
    assert 'data-take=\'{"f-market_new": 249}\'' in page.split('id="new-take"')[1].split("</div>")[0]
    assert ('data-take=\'{"f-pricing.min_sale": 80, "f-pricing.reduce_to": 89, "f-pricing.start": 99}\'' in
            page.split('id="market-card"')[1])                                    # the suggestion in one click
    assert "Neupreis (KI-Schätzung):</b> 249 € (UVP 2021)" in page
    for field in ("f-market_used", "f-market_new", "f-pricing.start", "f-pricing.reduce_to", "f-pricing.min_sale"):
        assert f'id="{field}"' in page, field                                     # every target exists
    js = c.get("/static/item.js").text
    assert "document.addEventListener('click', (ev) => {\n      const b = ev.target.closest('[data-take]');" in js
    assert "['#market-card', '#median-take', '#new-take'].forEach" in js
    assert "target.classList.add('ka-flash');" in js and "b.setAttribute('data-taken', '');" in js   # a click answers
    assert 'data-taken="übernommen"' in page
    catalog.write_market(src / "Helm", {"at": "2026-11-23 12:00", "median": 90})   # newest check without AI
    page = c.get("/items/Helm", headers=DE).text
    assert 'data-take=\'{"f-market_new"' not in page and 'data-take=\'{"f-pricing' not in page                                           # no stale AI figures


def test_more_menu_and_save_bar_behaviour(gui):
    c, *_ = gui
    js = c.get("/static/item.js").text
    assert "discard.addEventListener('click', () => { dirty = false; location.reload(); });" in js
    assert "if (menu.open && !menu.contains(ev.target)) menu.open = false;" in js and "ev.key === 'Escape'" in js
    assert "'.ka-actions-grid .btn, .ka-menu-item, [data-busy]'" in js
    assert 'title="Mehr">' in c.get("/items/Helm", headers=DE).text
    page = c.get("/items/Helm", headers=DE).text
    assert "<span>Bei Kleinanzeigen löschen</span>" in page and "<span>In den Papierkorb</span>" in page


def test_sold_dialog_files_folder_with_price_and_note(gui):
    c, settings, src, _ = gui
    page = c.get("/items/Helm", headers=DE).text
    assert 'id="sold-dialog"' in page and 'action="/items/Helm/sold-archive"' in page and 'name="note"' in page
    assert 'form="f-archive"' in page and 'form="f-trash"' in page and 'form="f-withdraw"' in page
    back = page.split('class="btn ka-back"', 1)[1].split("</a>", 1)[0]                 # arrow only, name as label
    assert 'aria-label="Zurück zu allen Artikeln"' in back and 'data-icon-lu="arrow-left"' in back
    assert back.rstrip().endswith("</svg>")
    for url in ("/items/Helm", "/items/Neu"):                            # no browser dialogs
        assert "return confirm(" not in c.get(url, headers=DE).text, url
    js = c.get("/static/item.js").text                                   # data-confirm: only the C22 dialog
    assert "confirm(" not in js.replace("C22.confirm(", "") and "data-open" in js
    neu = c.get("/items/Neu", headers=DE).text                          # no listing: only program actions
    assert 'form="f-archive"' in neu and 'form="f-trash"' in neu and 'form="f-withdraw"' not in neu
    assert "ka-state" not in neu and 'class="ka-savebar"' not in neu
    r = c.post("/items/Helm/sold-archive", data={"price": "12,50 €", "note": "abgeholt"}, headers=DE)
    assert "Als verkauft abgelegt" in r.text and not (src / "Helm").exists()
    sale = yaml.safe_load((src / "verkauft" / "Helm" / "sale.yaml").read_text(encoding="utf-8"))
    assert sale["price"] == 12.5 and sale["note"] == "abgeholt"
    assert "verkauft" not in c.get("/fragments/items").text               # the archive is not an item
    assert c.get("/items/verkauft", follow_redirects=False).status_code == 303
    assert c.post("/items/new", data={"name": "verkauft"}, follow_redirects=False).status_code == 303
    assert not any((src / "verkauft").glob("verkauft*")) and (src / "verkauft" / "Helm").is_dir()
    r = c.post("/items/Neu/sold-archive", data={"price": "zwölf"}, headers=DE)
    assert "not a price" in r.text and (src / "Neu").is_dir()


def test_portal_button_replaces_itself_by_state(gui):
    from datetime import date
    from kassist import planner
    from kassist.gui import viewmodels
    c, settings, src, _ = gui
    li = catalog.load_listing(src / "Helm", settings.catalog())
    pa = lambda status, approved=True, actions=(), **kw: viewmodels.portal_action(   # noqa: E731
        li.__class__(**{**li.__dict__, "approved": approved}), ItemState("Helm", status=status, **kw), list(actions))
    publish = planner.Action("publish", "Helm", 100, "new listing")
    assert pa("new", approved=False) == {"label": "on.publish", "form": "f-run", "confirm": None, "icon": "upload"}
    assert pa("new", actions=[publish])["label"] == "on.publish" and pa("new", actions=[publish])["confirm"] is None
    assert pa("new")["label"] == "on.sync"                                      # approved, not due yet
    assert pa("online", ad_id=1)["form"] == "f-sync"                            # online and current
    assert pa("online", ad_id=1, actions=[planner.Action("update_price", "Helm", 90, "")])["label"] == "on.price"
    assert pa("withdrawn")["label"] == "on.relist" and pa("withdrawn")["confirm"] == "cf.relist"
    assert pa("sold")["label"] == "on.relist"
    assert viewmodels.portal_action(None, ItemState("X"), [], has_listing=False)["form"] == "f-sync"
    reserved = c.get("/items/Helm", headers=DE).text
    assert 'aria-label="Reservieren"' in reserved and 'aria-label="Fortsetzen"' not in reserved
    sold_btn = lambda html: html.split('data-open="sold-dialog"', 1)[1].split(">", 1)[0]   # noqa: E731
    assert "disabled" in sold_btn(reserved)                                     # not online: nothing to sell there
    store = Store(settings.db_path)
    store.save_item(ItemState("Helm", status="reserved", ad_id=3))
    store.close()
    page = c.get("/items/Helm", headers=DE).text                                # play replaces pause
    assert 'aria-label="Fortsetzen"' in page and 'aria-label="Reservieren"' not in page
    assert "disabled" not in sold_btn(page) and 'class="btn ka-state"' in page


def test_open_window_reloads_after_a_restart_but_not_over_unsaved_edits(gui):
    c, *_ = gui
    page = c.get("/items/Helm").text
    boot = page.split('data-boot="', 1)[1].split('"', 1)[0]
    assert boot and c.get("/status").json()["boot"] == boot          # same run: no reload
    assert "s.boot && s.boot !== box.dataset.boot && clean()) { location.reload()" in page and "const clean = () => !(window.kaDirty && window.kaDirty());" in page
    assert "window.kaDirty = () => dirty;" in c.get("/static/item.js").text


def test_shipping_packages_in_editor_and_settings(gui):
    c, settings, src, cfg_path = gui
    page = c.get("/items/Helm", headers=DE).text
    assert 'name="shipping.options" value="DHL_2"' in page and 'title="DHL 31,5"' in page and "31,5 kg</label>" in page and "Versandpakete" in page
    assert "shipping.cost" not in page
    base = {"title": "Shark Helm Größe S", "description": "x", "pricing.start": "100", "shipping.enabled": "true"}
    r = c.post("/items/Helm", data=base | {"shipping.options": ["DHL_2", "DHL_5"]}, headers=DE)
    assert "one package size" in r.text                                       # mixed sizes refused
    c.post("/items/Helm", data=base | {"shipping.options": ["Hermes_L"]})
    page = c.get("/items/Helm").text
    assert 'value="Hermes_L" checked' in page and 'value="DHL_10" checked' not in page
    sp = c.get("/settings", headers=DE).text
    assert 'name="d.shipping_options" value="Hermes_Päckchen"' in sp


def test_function_bought_used_round_trip_and_show_defaults_from_settings(gui):
    c, settings, src, cfg_path = gui
    base = {"title": "Shark Helm Größe S", "description": "x", "pricing.start": "100"}
    c.post("/items/Helm", data=base | {"facts.function": "ok", "facts.function.show": "on", "facts.bought_used": "true"})
    data = yaml.safe_load((src / "Helm" / "listing.yaml").read_text(encoding="utf-8"))
    assert data["facts"]["function"] == {"value": "ok", "show": True}
    assert data["facts"]["bought_used"] == {"value": True, "show": False}
    page = c.get("/items/Helm", headers=DE).text
    assert '<option value="true" data-text="Gebraucht gekauft (aus zweiter Hand)" selected>' in page
    assert 'data-text="Funktion: in Ordnung" selected' in page
    # settings: "in the text" defaults; an item without the value takes them for its tick
    form = {k: v for k, v in {"source_dir": str(src), "d.fact_show": ["function", "market_new"],
                              "l.pause_min": "45", "l.pause_max": "150", "a.sync_hours": "24",
                              "a.inbox_minutes": "10"}.items()}
    c.post("/settings", data=form)
    assert settings.raw["listing_defaults"]["facts"]["market_new"] == {"show": True}
    assert settings.raw["listing_defaults"]["facts"]["condition"] == {"show": False}
    page = c.get("/items/Neu", headers=DE).text            # no listing yet: nothing to tick
    (src / "Neu" / "listing.yaml").write_text("title: KVM\ndescription: x\npricing: {start: 40}\n", encoding="utf-8")
    page = c.get("/items/Neu", headers=DE).text
    assert 'name="facts.market_new.show" data-fact-show data-order="4" checked> im Text</label>' in page
    assert 'name="facts.condition.show" data-fact-show data-order="0" aria-label="im Text" checked' not in page


def test_editor_ad_left_selling_right_rare_settings_folded(gui):
    c, *_ = gui
    page = c.get("/items/Helm", headers=DE).text
    main = page.split('class="ka-stack ka-main-col"', 1)[1].split('class="ka-stack ka-side"', 1)[0]
    side = page.split('class="ka-stack ka-side"', 1)[1].split("</form>", 1)[0]
    for name in ('id="photos"', 'name="title"', 'name="description"', 'id="facts"', 'name="texts"', 'name="category"', 'name="seller"'):
        assert name in main, name                                                    # the ad, in its order
    assert main.index('id="photos"') < main.index('name="title"') < main.index('id="facts"') < main.index('name="category"')
    assert 'name="pricing.start"' not in main
    price = side.split('class="card ka-pricecard"', 1)[1].split('<div class="card">', 1)[0]
    for name in ("pricing.start", "pricing.reduce_to", "pricing.min_sale", "pricing.type", "pricing.schedule.hold_days"):
        assert f'name="{name}"' in price, name                                     # everything about the price
    assert 'class="field ka-money ka-money-main"' in price
    plan = price.split('<details class="ka-fold" id="plan-fold">', 1)[1].split("</details>", 1)[0]
    assert "pricing.schedule.every_days" in plan and "Schritte ab" in plan.split("</summary>", 1)[0]
    row = price.split('class="ka-pricerow"', 1)[1]                              # max, min, type side by side
    assert row.index('name="pricing.start"') < row.index('name="pricing.reduce_to"') < row.index('name="pricing.type"') < row.index('name="pricing.min_sale"')
    assert price.index('name="pricing.min_sale"') < price.index('id="plan-fold"') < price.index('name="sell_directly"')   # last price, plan, buy directly
    ship = side.split(">Versand</h2>", 1)[1].split("</section>", 1)[0]
    assert all(f'name="{n}"' in ship for n in ("shipping.enabled", "shipping.options")) and "sell_directly" not in ship
    market = side.split(">Markt (letzte Suchen)</h2>", 1)[1].split('<details class="card ka-fold ka-more"', 1)[0]
    assert 'name="facts.purchase_price"' in market and 'id="market-card"' in market
    assert market.index('name="facts.market_used"') < market.index('id="market-card"')   # typed prices outside the reloaded part
    more = side.split('id="more-fold"', 1)[1].split("</details>", 1)[0]
    for name in ("availability.from", "location.zipcode", "republish.enabled", "price_check.query", "attributes"):
        assert f'name="{name}"' in more, name
    assert "alles wie üblich" in more.split("</summary>", 1)[0] and "<details" in page and " open" not in page.split('id="more-fold"', 1)[0][-40:]
    assert "Noch nicht bei Kleinanzeigen." in side.split('class="card ka-stand"', 1)[1].split("</section>", 1)[0]
    assert side.index("ka-stand") < side.index("ka-pricecard") < side.index(">Versand</h2>") < side.index("Markt (letzte")


def test_publish_or_send_button_saves_the_form_first(gui, monkeypatch):
    c, settings, src, _ = gui
    seen = []
    import asyncio

    def fake_run(s, st, key):                  # like the real one: blocking, with its own event loop
        asyncio.run(asyncio.sleep(0))
        seen.append(catalog.load_raw(src / key)["title"])
        return f"{key}: published"
    monkeypatch.setattr(engine, "run_item", fake_run)
    page = c.get("/items/Helm").text
    assert 'form="listing-form" name="then" value="run"' in page                 # state button submits the editor
    form = {"title": "Shark Helm Größe M", "description": "x", "pricing.start": "100",
            "category": "Auto, Rad & Boot > Motorradteile & Zubehör", "then": "run"}
    r = c.post("/items/Helm", data=form)
    assert seen == ["Shark Helm Größe M"] and "published" in r.text            # saved before the run
    r = c.post("/items/Helm", data=form | {"title": ""})                         # invalid: nothing is sent
    assert seen == ["Shark Helm Größe M"]


def test_price_check_saves_what_is_typed_first(gui, monkeypatch):
    c, settings, src, _ = gui
    seen = []

    def fake_check(s, st, key=None, query=None, ai=False):
        seen.append((catalog.load_raw(src / key)["title"], ai))
        return {"query": "helm", "median": 90}
    monkeypatch.setattr(engine, "price_check", fake_check)
    monkeypatch.setattr(llm, "available", lambda s: True)
    page = c.get("/items/Helm", headers=DE).text
    button = page.split('name="then" value="prices"', 1)[1].split(">", 1)[0]
    assert 'form="listing-form"' in page.split('name="then" value="prices"', 1)[0][-200:] and "data-guard" not in button
    assert "data-inline" in button and "mit KI-Gegencheck" in page and 'id="market-card"' in page
    form = {"title": "Shark Helm Größe M", "description": "x", "pricing.start": "100",
            "category": "Auto, Rad & Boot > Motorradteile & Zubehör", "then": "prices"}
    r = c.post("/items/Helm", data=form)
    assert seen == [("Shark Helm Größe M", True)] and "median 90" in r.text     # saved, then checked with AI
    monkeypatch.setattr(llm, "available", lambda s: False)                    # no AI set up: prices only
    assert "ohne KI-Gegencheck" in c.get("/items/Helm", headers=DE).text
    r = c.post("/items/Helm", data=form | {"title": "Shark Helm Größe L"}, headers={"x-kassist-inline": "1"})
    assert r.json() == {"ok": True} and seen[-1] == ("Shark Helm Größe L", False)   # from the page: no redirect
    r = c.post("/items/Helm", data=form | {"title": ""}, headers={"x-kassist-inline": "1"})
    assert r.status_code == 422 and r.json()["error"] and len(seen) == 2       # invalid: the page shows why


def test_price_check_in_the_page_updates_only_its_part(gui):
    c, *_ = gui
    js = c.get("/static/item.js").text
    assert "'X-Kassist-Inline': '1'" in js and "['#market-card', '#median-take', '#new-take'].forEach" in js
    assert "line.textContent = error || (flash ? flash.textContent.trim() : '')" in js   # message in the card, no jump
    assert "window.kaOwnsDone = () => inlineRunning" in js
    base = c.get("/items/Helm").text
    assert "if (window.kaOwnsDone && window.kaOwnsDone()) box.dataset.doneSeq" in base   # no reload over it
    assert 'id="median-take"' in base and 'id="market-msg" role="status"' in base


def test_choosing_key_data_ticks_in_text(gui):
    c, *_ = gui
    js = c.get("/static/item.js").text
    assert "const follow = () => { box.checked = field.value.trim() !== ''; };" in js


def test_editor_shows_default_values_instead_of_default(gui):
    c, settings, src, cfg_path = gui
    page = c.get("/items/Helm", headers=DE).text
    assert ">Vorgabe</option>" not in page and "Vorgabe (" not in page        # values, no "default" choice
    assert '<option value="false" selected>nein</option>' in page.split('id="f-shipping.enabled"', 1)[1].split("</select>", 1)[0]
    assert '<option value="true" selected>ja</option>' in page.split('id="f-republish.enabled"', 1)[1].split("</select>", 1)[0]
    assert '<option value="NEGOTIABLE" selected>' in page.split('id="f-type"', 1)[1].split("</select>", 1)[0]
    assert '<option value="alex" selected>alex</option>' in page                 # the default seller, preselected


def test_sell_directly_needs_a_package_and_goes_to_the_bot(gui):
    from kassist import bot
    c, settings, src, _ = gui
    base = {"title": "Shark Helm Größe S", "description": "x", "pricing.start": "100", "approved": "on",
            "category": "Auto, Rad & Boot > Motorradteile & Zubehör", "sell_directly": "true"}
    r = c.post("/items/Helm", data=base | {"shipping.enabled": "false"}, headers=DE)
    assert "sell_directly (Direkt kaufen) needs shipping with at least one package" in r.text
    r = c.post("/items/Helm", data=base | {"shipping.enabled": "true", "shipping.options": ["DHL_2"], "pricing.type": "GIVE_AWAY"},
               headers=DE)
    assert "sell_directly (Direkt kaufen) needs a fixed price or VB" in r.text   # the error, not the hint
    c.post("/items/Helm", data=base | {"shipping.enabled": "true", "shipping.options": ["DHL_2"], "pricing.type": "FIXED"})
    li = catalog.load_listing(src / "Helm", settings.catalog())
    assert li.sell_directly and yaml.safe_load(bot.write_ad(settings, li, 100, True).read_text())["sell_directly"] is True
    assert 'id="f-sell_directly"' in c.get("/items/Helm", headers=DE).text


def test_default_packages_are_ticked_when_the_item_has_none(gui):
    c, settings, src, cfg_path = gui
    raw = dict(settings.raw)
    raw["listing_defaults"] = {**raw["listing_defaults"], "shipping": {"enabled": True, "options": ["DHL_5", "Hermes_M"]}}
    config.save(raw, cfg_path)
    settings.raw = config.load(cfg_path).raw
    page = c.get("/items/Helm", headers=DE).text
    assert 'value="DHL_5" checked' in page and 'value="Hermes_M" checked' in page and 'value="DHL_2" checked' not in page
    assert '<option value="true" selected>ja</option>' in page.split('id="f-shipping.enabled"', 1)[1].split("</select>", 1)[0]
    c.post("/items/Helm", data={"title": "Shark Helm Größe S", "description": "x", "pricing.start": "100",
                                "shipping.enabled": "true", "shipping.options": ["DHL_2"]})
    page = c.get("/items/Helm", headers=DE).text                                 # the item's own choice wins
    assert 'value="DHL_2" checked' in page and 'value="DHL_5" checked' not in page


BLOCKING_MODULES = ("engine", "llm", "bot", "browser", "ai_assist_mod")


def test_async_routes_never_call_blocking_code_directly():
    """Engine, bot, browser and AI calls block (some start their own event loop with asyncio.run): an async
    route must hand them to run_in_threadpool, never call them on the request's event loop."""
    import ast
    app_src = (Path(__file__).parent.parent / "src" / "kassist" / "gui" / "app.py").read_text(encoding="utf-8")

    def direct_calls(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue                                   # nested helpers run in the worker thread
            if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                    and isinstance(child.func.value, ast.Name) and child.func.value.id in BLOCKING_MODULES
                    and not child.func.attr.isupper()):
                yield f"{child.func.value.id}.{child.func.attr} (line {child.lineno})"
            yield from direct_calls(child)
    found = [f"{fn.name}: {call}" for fn in ast.walk(ast.parse(app_src)) if isinstance(fn, ast.AsyncFunctionDef)
             for call in direct_calls(fn)]
    assert found == []


def test_price_check_action_and_reply_run_off_the_event_loop(gui, monkeypatch):
    import asyncio
    c, settings, src, _ = gui
    seen = []

    def loop_using(name, result):                          # like the real engine: blocking, own event loop
        def fake(settings, st, *args, **kwargs):
            asyncio.run(asyncio.sleep(0))
            st.item("Helm")                                # the store is usable in this thread
            seen.append(name)
            return result
        return fake
    monkeypatch.setattr(engine, "price_check", loop_using("prices", {"query": "helm", "median": 90}))
    monkeypatch.setattr(engine, "manual", loop_using("reserve", "Helm: reserved"))
    monkeypatch.setattr(engine, "send_reply", loop_using("send", None))
    assert "median 90" in c.post("/items/Helm/prices", data={"ai": "on"}).text
    assert "reserved" in c.post("/items/Helm/action", data={"what": "reserve"}).text
    c.post("/inbox/c1/send", data={"text": "Hallo"})
    assert seen == ["prices", "reserve", "send"]


def test_long_kleinanzeigen_actions_show_that_they_run(gui):
    c, *_ = gui
    page = c.get("/items/Helm", headers=DE).text
    assert 'data-busy="Preise werden geprüft …"' in page and 'class="btn ka-state" data-busy="Läuft …"' in page
    for form in ("f-reserve", "f-withdraw", "f-archive", "f-trash"):
        assert f'form="{form}" data-guard data-busy' in page, form
    js = c.get("/static/item.js").text
    assert "ev.submitter" in js and "data-spin" in js and "[data-busy]" in js


def test_background_job_answers_at_once_spins_and_reports(gui, monkeypatch):
    c, settings, src, _ = gui
    sched = c.app.state.scheduler
    sched._thread = object()                               # the background loop "runs": jobs are only queued
    monkeypatch.setattr(engine, "price_check", lambda s, st, **k: {"query": "helm", "median": 90})
    r = c.post("/items/Helm/prices", data={}, headers=DE, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/items/Helm"      # back at once
    page = c.get("/items/Helm", headers=DE).text
    button = page.split('name="then" value="prices"', 1)[1].split(">", 1)[0]
    assert "data-spin disabled" in button                                         # the pressed button spins
    assert "Preise prüfen: Helm" in page                                          # the sidebar says what runs
    assert c.get("/status").json()["job"] is None and c.get("/status").json()["queue"][0]["kind"] == "prices"
    sched._run_job(sched._jobs.popleft())                                         # the loop's turn
    assert c.get("/status").json()["done_seq"] == 1
    page = c.get("/items/Helm", headers=DE).text
    assert "helm: median 90 €" in page and "data-spin disabled" not in page.split('name="then" value="prices"', 1)[1].split(">", 1)[0]


def test_item_gone_after_a_job_shows_the_jobs_message(gui):
    c, settings, src, _ = gui
    sched = c.app.state.scheduler
    sched._thread = object()
    c.post("/items/Neu/archive")
    sched._run_job(sched._jobs.popleft())
    page = c.get("/items/Neu", headers=DE)                                        # the reload of the old page
    assert "Archiviert" in page.text and "unknown item" not in page.text


def _marks(page):
    """The hidden "follows the default" markers of the editor, as the browser would send them."""
    import re
    return {f"inherit:{p}": v for p, v in re.findall(r'<input type="hidden" name="inherit:([^"]+)" value="([^"]*)">', page)}


def test_fields_follow_the_defaults_until_changed(gui):
    c, settings, src, cfg_path = gui
    page = c.get("/items/Helm", headers=DE).text
    marks = _marks(page)
    assert marks["inherit:pricing.type"] == "NEGOTIABLE" and marks["inherit:seller"] == "alex"
    assert marks["inherit:texts"] == "legal" and marks["inherit:shipping.enabled"] == "false"
    tag = page.split('data-dflt="pricing.type"', 1)[1].split("</span>", 2)
    assert "data-follows" in tag[0] and "Vorgabe" in tag[1]                        # shown as following the default
    form = {"title": "Shark Helm Größe S", "description": "Kaum getragen.", "pricing.start": "100",
            "pricing.reduce_to": "90", "pricing.type": "NEGOTIABLE", "seller": "alex", "texts": ["legal"],
            "shipping.enabled": "false", "republish.enabled": "true", "sell_directly": "false", **marks}
    c.post("/items/Helm", data=form)
    raw = catalog.load_raw(src / "Helm")
    assert (raw.get("pricing") or {}).get("type") is None and raw.get("seller") is None and raw.get("texts") is None
    assert (raw.get("shipping") or {}).get("enabled") is None and raw.get("sell_directly") is None
    cfg = dict(settings.raw)
    cfg["listing_defaults"] = {**cfg["listing_defaults"], "pricing": {"type": "FIXED"}}
    config.save(cfg, cfg_path)
    assert catalog.load_listing(src / "Helm", config.load(cfg_path).catalog()).price_type == "FIXED"   # follows
    c.post("/items/Helm", data=form | {"shipping.enabled": "true", "shipping.options": ["DHL_2"]})       # changed: stored
    raw = catalog.load_raw(src / "Helm")
    assert raw["shipping"]["enabled"] is True and raw["shipping"]["options"] == ["DHL_2"]
    assert 'data-dflt="shipping.enabled"' in (page := c.get("/items/Helm", headers=DE).text)
    assert "data-follows" not in page.split('data-dflt="shipping.enabled"', 1)[1].split(">", 1)[0]   # "own value"
    js = c.get("/static/item.js").text
    assert "form.append(Object.assign(document.createElement('input'), { type: 'hidden', name: `inherit:${path}`" in js


def test_without_markers_nothing_typed_is_lost(gui):
    c, settings, src, _ = gui
    c.post("/items/Helm", data={"title": "Shark Helm Größe S", "description": "x", "pricing.start": "100",
                                "pricing.type": "NEGOTIABLE"})                    # e.g. no JavaScript, no markers
    assert catalog.load_raw(src / "Helm")["pricing"]["type"] == "NEGOTIABLE"


def test_settings_ask_before_items_follow_the_defaults(gui):
    c, settings, src, cfg_path = gui
    catalog.save_listing(src / "Helm", {"title": "Shark Helm Größe S", "description": "x",
                                        "pricing": {"start": 100, "type": "NEGOTIABLE"}})
    page = c.get("/settings", headers=DE).text
    pinned = page.split('id="pinned"', 1)[1]
    assert "<b>Helm</b>: Preisart Verhandlungsbasis (VB)</span>" in pinned and 'name="paths:Helm" value="pricing.type"' in pinned
    assert catalog.load_raw(src / "Helm")["pricing"]["type"] == "NEGOTIABLE"         # nothing changed by looking
    base = {"source_dir": str(src), "seller.key": ["alex"], "seller.name": ["Alex"], "seller.zipcode": ["10115"],
            "seller.city": ["Berlin"], "block.key": ["legal"], "block.text": ["Privatverkauf."], "d.seller": "alex",
            "d.texts": ["legal"], "l.max_publish": "3", "l.max_actions": "8",
            "l.pause_min": "45", "l.pause_max": "150", "llm.command": "claude -p"}
    c.post("/settings", data=base | {"d.type": "FIXED"})                            # the default changes
    page = c.get("/settings", headers=DE).text
    banner = page.split('id="pinned-change"', 1)[1]
    assert "Vorgabe geändert" in banner and "Preisart Verhandlungsbasis (VB) → Festpreis" in banner and 'id="pinned"' not in page
    r = c.post("/settings/follow", data={"follow": "Helm", "paths:Helm": "pricing.type,bogus"}, headers=DE)
    assert "1 Artikel folgen wieder der Vorgabe" in r.text and 'id="pinned-change"' not in r.text
    assert catalog.load_raw(src / "Helm")["pricing"].get("type") is None
    assert catalog.load_listing(src / "Helm", settings.catalog()).price_type == "FIXED"
    catalog.save_listing(src / "Helm", {"title": "Shark Helm Größe S", "description": "x",
                                        "pricing": {"start": 100, "type": "FIXED"}})
    c.post("/settings", data=base | {"d.type": "NEGOTIABLE"})
    c.post("/settings/follow/dismiss")                                              # "keep their values"
    assert 'id="pinned-change"' not in c.get("/settings", headers=DE).text
    assert catalog.load_raw(src / "Helm")["pricing"]["type"] == "FIXED"


def test_settings_sections_and_new_defaults(gui):
    c, settings, src, cfg_path = gui
    page = c.get("/settings", headers=DE).text
    tabs = page.split('role="tablist"', 1)[1].split("</nav>", 1)[0]
    assert [t for t in ("Anzeigen-Vorgaben", "Texte", "Verkäufer", "Allgemein", "KI") if t in tabs] == \
        ["Anzeigen-Vorgaben", "Texte", "Verkäufer", "Allgemein", "KI"]
    assert tabs.index("Anzeigen-Vorgaben") < tabs.index("Texte") < tabs.index("Verkäufer") < tabs.index("Allgemein")
    defaults = page.split('id="panel-defaults"', 1)[1].split('id="panel-texts"', 1)[0]
    for name in ("d.type", "d.reduce_pct", "d.min_pct", "d.shipping", "d.shipping_options", "d.sell_directly",
                 "d.seller", "d.texts", "d.fact_show", "d.republish", "d.exclude"):
        assert f'name="{name}"' in defaults, name                                    # every item default in one place
    assert 'name="block.key"' in page.split('id="panel-texts"', 1)[1].split('id="panel-sellers"', 1)[0]
    base = {"source_dir": str(src), "seller.key": ["alex"], "seller.name": ["Alex"], "seller.zipcode": ["10115"],
            "seller.city": ["Berlin"], "block.key": ["legal"], "block.text": ["Privatverkauf."], "d.seller": "alex",
            "d.texts": ["legal"], "d.type": "NEGOTIABLE", "l.max_publish": "3", "l.max_actions": "8",
            "l.pause_min": "45", "l.pause_max": "150", "llm.command": "claude -p"}
    c.post("/settings", data=base | {"d.reduce_pct": "80", "d.min_pct": "70", "d.exclude": "defekt, Suche ,"})
    d = settings.raw["listing_defaults"]
    assert d["pricing"]["reduce_to_percent"] == 80 and d["pricing"]["min_sale_percent"] == 70
    assert d["price_check"] == {"exclude": ["defekt", "Suche"]}
    page = c.get("/settings", headers=DE).text
    assert 'name="d.reduce_pct" min="1" max="100" value="80"' in page and 'value="defekt, Suche"' in page
    assert catalog.load_listing(src / "Helm", settings.catalog()).min_sale == 70     # Helm: start 100, own reduce_to 90
    r = c.post("/settings", data=base | {"d.reduce_pct": "120"})
    assert "1 to 100 percent" in r.text and settings.raw["listing_defaults"]["pricing"]["reduce_to_percent"] == 80
    r = c.post("/settings", data=base | {"d.reduce_pct": "60", "d.min_pct": "70"})
    assert "lowest sale price above" in r.text
    c.post("/settings", data=base)                                                    # emptied: gone again
    assert "reduce_to_percent" not in settings.raw["listing_defaults"]["pricing"]
    assert "price_check" not in settings.raw["listing_defaults"]


def test_stand_card_says_since_when_and_the_next_price_step(gui):
    from datetime import date, timedelta
    from kassist.state import ItemState
    c, settings, src, _ = gui
    store = Store(settings.db_path)
    store.save_item(ItemState("Helm", status="online", ad_id=7, price=100, published_on=date.today() - timedelta(days=2)))
    store.close()
    card = c.get("/items/Helm", headers=DE).text.split('class="card ka-stand"', 1)[1].split("</section>", 1)[0]
    since = (date.today() - timedelta(days=2)).strftime("%d.%m.")
    step = (date.today() + timedelta(days=12)).strftime("%d.%m.")                  # 14 days hold, then the first step
    assert f"<dd>online seit {since}</dd>" in card and "<dt>Preis jetzt</dt><dd class=\"ka-num\">100 €</dd>" in card
    assert "<dt>Nächster Schritt</dt>" in card and f"€ am {step}</dd>" in card
    assert "Noch nicht bei Kleinanzeigen" not in card
    store = Store(settings.db_path)
    store.save_item(ItemState("Helm", status="expired", ad_id=7, price=100, published_on=date.today() - timedelta(days=70)))
    store.close()
    card = c.get("/items/Helm", headers=DE).text.split('class="card ka-stand"', 1)[1].split("</section>", 1)[0]
    assert "abgelaufen" in card and "seit" not in card and "Nächster Schritt" not in card   # gone: no "since", no step
    assert "Noch nicht bei Kleinanzeigen" not in card                                       # it was online before


def test_help_texts_sit_behind_an_info_button(gui):
    c, *_ = gui
    page = c.get("/items/Helm", headers=DE).text
    assert '<script src="/static/hints.js' in page and "classList.add('js')" in page and 'data-hint-label="Hilfe anzeigen"' in page
    assert "<p>Max. 65 Zeichen" in page or "<p>" in page.split('id="f-title"', 1)[1][:300]   # the text stays in the page
    css = c.get("/static/app.css").text
    assert "html.js .ka-content .field > p { display: none; }" in css and ".field.ka-hint-open > p { display: block; }" in css
    js = c.get("/static/hints.js").text
    assert "document.querySelectorAll('.ka-content .field > p')" in js and "field.classList.toggle('ka-hint-open')" in js
    assert 'data-hint-label="Hilfe anzeigen"' in c.get("/settings", headers=DE).text


def test_editor_layout_tiles_packages_and_reference_prices(gui):
    c, *_ = gui
    page = c.get("/items/Helm", headers=DE).text
    grid = page.split('id="photos"', 1)[1].split("</section>", 1)[0]
    assert grid.index('class="ka-photo"') < grid.index('class="ka-addphoto"') < grid.index('id="cam-open"')   # add tiles last, in the grid
    assert "ka-photo-footer" not in page and grid.count('class="ka-addphoto"') == 2
    packs = page.split('class="ka-packages"', 1)[1].split("<p>", 1)[0]
    assert packs.count('class="ka-packsize"') == 3 and packs.index("ka-packsize") < packs.index('name="shipping.options"')
    for size in packs.split('class="ka-packsize"')[1:]:                         # per size: DHL left, Hermes right
        dhl, hermes = size.split('class="ka-packcol"')[1:3]
        assert "Hermes_" not in dhl and "DHL_" not in hermes
    refs = page.split('class="ka-refprices"', 1)[1].split('id="market-card"', 1)[0]
    assert refs.count('class="ka-ref"') == 3 and refs.count('class="ka-money-box"') == 3 and refs.count('class="ka-intext"') == 3
    head = page.split('class="ka-actions-grid"', 1)[1].split("</header>", 1)[0]
    assert "ka-bigbtn" not in head and "<br>" not in head                                 # main action: one line, normal height


def test_overview_ticks_online_ads_with_changes_and_sends_them(gui, monkeypatch):
    c, settings, src, _ = gui
    (src / "Helm" / "listing.yaml").write_text(
        "approved: true\ntitle: Shark Helm Größe S\ndescription: x\ncategory: Auto, Rad & Boot\npricing: {start: 100}\n",
        encoding="utf-8")
    store = Store(settings.db_path)
    store.save_item(ItemState("Helm", status="online", ad_id=7, price=100, published_hash="old",
                              published_snapshot='{"title": "Alter Titel"}'))
    store.save_item(ItemState("Helm2", status="online", ad_id=8, price=50))       # nothing staged
    store.close()
    rows = c.get("/fragments/items", headers=DE).text
    helm = rows.split('value="Helm"', 1)
    assert len(helm) == 2 and 'name="keys"' in helm[0][-200:] and 'form="send-form"' in helm[1][:80]
    assert 'value="Helm2"' not in rows and ">geändert, nicht online</span>" in rows
    page = c.get("/", headers=DE).text
    assert 'id="send-form" method="post" action="/items/send-changes"' in page and "Änderungen übertragen (" in page
    ticks = []
    monkeypatch.setattr(engine, "tick", lambda s, st, **k: ticks.append(st.item("Helm").approved_hash) or ["Helm: changes sent"])
    monkeypatch.setattr(engine, "poll_inbox", lambda s, st: None)
    r = c.post("/items/send-changes", data={"keys": ["Helm", "Helm2", "../x"]}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    li = engine.listings(settings)["Helm"]
    assert ticks == [catalog.content_hash(li)]                                  # approved before the sync ran
    store = Store(settings.db_path)
    assert store.item("Helm2").approved_hash is None                            # not staged: left alone
    store.close()
    after = c.get("/fragments/items", headers=DE).text
    assert "geht mit dem Sync raus" in after and 'name="keys"' not in after          # approved, waiting: no tick box
    ticks.clear()
    r = c.post("/items/send-changes", data={"keys": ["Helm", "Helm2"]}, follow_redirects=False)
    assert ticks == [] and "Nichts zu übertragen." in c.get("/", headers=DE).text   # already approved / unchanged: no sync


def test_sidebar_shows_where_the_sync_stands(gui):
    c, *_ = gui
    sched = c.app.state.scheduler
    sched.running = "sync"
    sched.progress = {"done": 1, "total": 9, "next": "KVM Switch", "pause_until": 1795924280.0}
    page = c.get("/", headers=DE).text
    line = page.split('id="sync-status">', 1)[1].split("</span>", 1)[0]
    assert line.startswith("1 von 9 fertig · Pause bis ") and line.endswith(" · als Nächstes: KVM Switch")
    sched.progress = {"done": 1, "total": 9, "current": "KVM Switch"}
    assert '>2 von 9: KVM Switch</span>' in c.get("/", headers=DE).text
    sched.progress = {"phase": "check"}
    assert ">Abgleich mit Kleinanzeigen …</span>" in c.get("/", headers=DE).text
    assert "s.running ? progress(s.progress)" in page and 'data-t-pause="{done} von {total} fertig' in page
    sched.running, sched.progress = None, None


def test_invalid_save_answers_with_the_validation_sentence_only(gui):
    """CodeQL py/stack-trace-exposure on save_item (dismissed as a false positive): the text sent back is the
    app's own validation sentence, never a traceback, a source path or the data folder."""
    c, settings, src, _ = gui
    for data, sentence in (({"title": "Helm Größe S", "description": "x", "pricing.start": "abc"}, "not a number"),
                           ({"title": "", "description": "x", "pricing.start": "50"}, "")):
        r = c.post("/items/Helm", data=data, headers={"x-kassist-inline": "1"})
        body = r.text
        assert r.status_code == 422 and sentence in r.json()["error"]
        for leak in ("Traceback", "File \"", ".py", str(src), str(settings.data_dir)):
            assert leak not in body, leak
