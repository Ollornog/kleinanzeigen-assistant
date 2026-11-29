"""View models: plain dicts for the templates. No HTML here, no web framework types."""
from __future__ import annotations

import shlex
from urllib.parse import quote
from datetime import date
from pathlib import Path
from typing import Any

from datetime import timedelta

from .. import bot, catalog, engine, inherit, planner
from ..config import Settings
from ..pricing import PriceSchedule, price_after
from ..state import ItemState, Store
from . import forms

STATE_VARIANT = {"new": "outline", "online": "success", "reserved": "warning", "expired": "muted",
                 "sold": "info", "withdrawn": "muted", "draft": "outline", "error": "destructive"}
LIVE = ("online", "reserved")   # an ad exists on Kleinanzeigen


def _thumb(folder: Path, images: list[Path]) -> str | None:
    return f"/thumb/{quote(folder.name)}/{quote(images[0].name)}?s=160" if images else None


def items(settings: Settings, store: Store, today: date | None = None,
          scanned: list[catalog.FolderState] | None = None) -> list[dict[str, Any]]:
    today = today or date.today()
    states = {i.key: i for i in store.items()}
    rows = []
    if scanned is None:
        try:
            scanned = catalog.scan(settings.source_dir, settings.catalog())
        except ValueError:
            return []
    for s in scanned:
        name = s.folder.name
        item = states.get(name, ItemState(name))
        li = s.listing
        status = "error" if s.error else (item.status if li else "draft")
        check = store.last_price_check(name)
        summary = (check or {}).get("summary") or {}
        staged = planner.staged(li, item) if li and not s.error else None   # changes not online yet
        rows.append({
            "key": name, "title": li.title if li else "", "category": (li.category or "") if li else "",
            "thumb": _thumb(s.folder, li.images if li else catalog.images_in(s.folder)),
            "status": status, "variant": STATE_VARIANT.get(status, "outline"),
            "error": s.error or item.last_error,
            "approved": bool(li and li.approved),
            "price": item.price if item.price is not None else (li.schedule.start if li else None),
            "reduce_to": li.schedule.floor if li else None, "min_sale": li.min_sale if li else None,
            "market": summary.get("median"), "market_ai": (summary.get("ai") or {}).get("median"),
            "staged": staged, "changed": engine.changed_fields(li, item) if staged else [],
            "next": "; ".join(f"{a.kind} {a.price} €" for a in planner.plan_item(li, item, today)) if li else "",
        })
    return rows


def last_ai(raw: dict) -> dict:
    """AI figures of the last price check that can be taken over: its median (used price), new price, suggestion."""
    last = (raw.get("market") or [None])[0]
    ai = last.get("ai") if isinstance(last, dict) and isinstance(last.get("ai"), dict) else {}
    return {"ai_median": ai.get("median"), "ai_new_price": ai.get("new_price"),
            "ai_new_note": ai.get("new_price_note") or "", "ai_suggestion": ai.get("suggestion")}


def item(settings: Settings, store: Store, key: str) -> dict[str, Any]:
    folder = settings.source_dir / key
    cat = settings.catalog()
    raw = catalog.load_raw(folder)
    has_listing = (folder / catalog.LISTING_FILE).is_file()
    listing, error = None, None
    if has_listing:
        try:
            listing = catalog.load_listing(folder, cat)
        except ValueError as exc:
            error = str(exc)
    drafts = sorted(folder.glob("*_inserat_*.md"))
    state = store.item(key)
    actions = planner.plan_item(listing, state, date.today()) if listing else []
    defaults = cat.defaults
    texts_checked = raw.get("texts") if raw.get("texts") is not None else defaults.get("texts") or []
    return {
        "key": key, "has_listing": has_listing, "importable": bool(drafts) and not has_listing,
        "sources": [p.name for p in catalog.text_sources(folder)] if not has_listing else [], "error": error,
        "conditions": [{"key": c, "text": cat.condition_texts.get(c, "")} for c in catalog.CONDITIONS],
        "functions": [{"key": f, "text": catalog.CHOICE_FACTS["function"][1][f]} for f in catalog.FUNCTIONS],
        "bought_used": [{"key": k, "text": catalog.CHOICE_FACTS["bought_used"][1][v]}
                        for k, v in (("true", True), ("false", False))],
        "extra_facts": list(((raw.get("facts") or {}).get("extra") or [])) + [{"label": "", "value": "", "show": True}],
        "last_median": next((m.get("median") for m in raw.get("market") or [] if isinstance(m, dict) and m.get("median")), None),
        **last_ai(raw),
        "form": with_defaults(forms.listing_form(raw, fact_show(defaults)), defaults), "texts": [{"key": k, "text": v, "checked": k in texts_checked}
                                                    for k, v in cat.text_blocks.items()],
        "sellers": sorted(cat.sellers), "default_seller": defaults.get("seller") or "",
        "placeholders": _placeholders(listing, defaults),
        "photos": photos(folder, raw.get("photos") or {}),
        "categories": sorted(bot.categories()),
        "plan": price_plan(schedule, state.schedule_origin or state.published_on or date.today())
        if (schedule := _schedule(folder, raw, cat, listing)) else [],
        "due": actions[0].kind if actions else None,
        "staged": planner.staged(listing, state) if listing else None,
        "portal_action": portal_action(listing, state, actions, has_listing),
        "changed": engine.changed_fields(listing, state) if listing else [],
        "title": raw.get("title") or "",
        "follows": inherit.follows(raw, defaults), "default_form": default_form(defaults),
        "stand": stand(state, listing, raw, cat),
        "state": state, "status": state.status, "variant": STATE_VARIANT.get(state.status, "outline"),
        "live": state.status in LIVE,
        "market": raw.get("market") or [],
        "next": "; ".join(f"{a.kind} {a.price} €" for a in actions),
    }


def stand(state: ItemState, listing: catalog.Listing | None, raw: dict[str, Any], cat: catalog.Catalog) -> dict[str, Any]:
    """The item's state in one line: online since, current price, the next planned price step."""
    online = state.status in ("online", "reserved") and state.published_on
    out: dict[str, Any] = {"since": state.published_on if online else None, "price": state.price if online else None,
                           "next": None}
    if online and listing is not None:
        today = date.today()
        steps = price_plan(listing.schedule, state.schedule_origin or state.published_on)
        out["next"] = next((s for s in steps[1:] if s["day"] > today), None)
    return out


def default_form(defaults: dict[str, Any]) -> dict[str, Any]:
    """Per field with a default: what "back to the default" puts into the editor and the normalized value
    it sends to say "follows the default" (inherit.norm)."""
    out: dict[str, Any] = {}
    for path, kind in inherit.FIELDS.items():
        value = inherit.default(defaults, path)
        if value is None or kind == "show":
            continue
        shown: Any = ("true" if value else "false") if kind == "bool" else \
            [str(v) for v in value] if kind == "list" else "" if kind == "int" else str(value)
        out[path] = {"value": shown, "norm": inherit.norm(path, value), "kind": kind}
    return out


def with_defaults(form: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    """Fields the item leaves open show the value the settings give, so the editor shows real values; the
    editor marks them "default" and saving leaves them out while they are unchanged (inherit)."""
    pick = {"shipping.enabled": bool((defaults.get("shipping") or {}).get("enabled", False)),
            "republish.enabled": bool((defaults.get("republish") or {}).get("enabled", True)),
            "sell_directly": bool(defaults.get("sell_directly", False))}
    for path, value in pick.items():
        if form.get(path, "") == "":
            form[path] = "true" if value else "false"
    if not form.get("shipping.options"):          # packages: the default ones are ticked, like any default
        form["shipping.options"] = list((defaults.get("shipping") or {}).get("options") or [])
    if not form.get("pricing.type"):
        form["pricing.type"] = (defaults.get("pricing") or {}).get("type") or "NEGOTIABLE"
    if not form.get("seller") and defaults.get("seller"):
        form["seller"] = str(defaults["seller"])
    return form


def fact_show(defaults: dict[str, Any]) -> dict[str, bool]:
    """The settings' "in the text" default per key data field (listing_defaults.facts.<key>.show)."""
    facts = defaults.get("facts") or {}
    return {k: bool((facts.get(k) or {}).get("show", forms.FACT_SHOW_DEFAULT[k])) for k in forms.FACT_KEYS}


def portal_action(listing: catalog.Listing | None, state: ItemState, actions: list,
                  has_listing: bool = True) -> dict[str, Any]:
    """The one Kleinanzeigen button that fits the state, so publish / send / price / list again / sync
    never stand side by side. form: the hidden form it submits; confirm: text key for the dialog."""
    sync = {"label": "on.sync", "form": "f-sync", "confirm": None, "icon": "refresh-cw"}
    run = {"form": "f-run", "confirm": None, "icon": "upload"}
    if not has_listing:
        return sync
    if state.status in LIVE:
        if listing is not None and planner.staged(listing, state):
            return run | {"label": "on.changes"}
        label = {"update_price": "on.price", "update_content": "on.changes",
                 "withdraw": "on.withdraw"}.get(actions[0].kind if actions else "")
        return run | {"label": label} if label else sync
    if state.status in planner.FINAL:
        return run | {"label": "on.relist", "confirm": "cf.relist"}
    if listing is None or not listing.approved:      # approve and publish in one step (an invalid listing says why)
        return run | {"label": "on.publish"}           # the click is the decision: no second question
    if actions and actions[0].kind == "publish":
        return run | {"label": "on.publish"}
    return sync                                      # approved, nothing due yet (start date, republish wait)


def photos(folder: Path, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """All photos in ad order (used ones first, cover first), skipped ones at the end."""
    skip = set(cfg.get("skip") or [])
    used = catalog.images_in(folder, cfg.get("order"), list(skip))
    rest = [p for p in catalog.all_images(folder) if p not in used]
    return [{"name": p.name, "url": f"/photo/{quote(folder.name)}/{quote(p.name)}",
             "thumb": f"/thumb/{quote(folder.name)}/{quote(p.name)}?s=480", "skipped": p.name in skip,
             "cover": i == 0 and p.name not in skip} for i, p in enumerate(used + rest)]


def price_plan(schedule: PriceSchedule, origin: date, limit: int = 12) -> list[dict[str, Any]]:
    """Price steps with their first day: [{day, price, last}]; one entry if there is no reduction."""
    steps = [{"day": origin, "price": schedule.start, "last": schedule.start <= schedule.floor}]
    for n in range(1, limit + 1):
        price = price_after(schedule, n)
        if price >= steps[-1]["price"]:
            break
        day = origin + timedelta(days=schedule.hold_days + (n - 1) * schedule.every_days)
        steps.append({"day": day, "price": price, "last": price <= schedule.floor})
    return steps


def _schedule(folder: Path, raw: dict[str, Any], cat: catalog.Catalog,
              listing: catalog.Listing | None) -> PriceSchedule | None:
    """The price schedule, also while the listing is not valid yet (e.g. approved without category)."""
    if listing is not None:
        return listing.schedule
    draft = catalog.load_draft(folder, cat)
    return draft.schedule if draft else None


def _placeholders(listing: catalog.Listing | None, defaults: dict[str, Any]) -> dict[str, str]:
    sched = (defaults.get("pricing") or {}).get("schedule") or {}
    rep = defaults.get("republish") or {}
    out = {"pricing.schedule.hold_days": str(sched.get("hold_days", 14)),
           "pricing.schedule.step": str(sched.get("step", "5")),
           "pricing.schedule.every_days": str(sched.get("every_days", 7)),
           "pricing.schedule.steps": str(sched.get("steps", "")),
           "republish.after_days": str(rep.get("after_days", 14)), "republish.max": str(rep.get("max", 2))}
    if listing:
        out.update({"location.zipcode": str(listing.contact.get("zipcode", "")),
                    "location.city": str(listing.contact.get("location", "")),
                    "pricing.reduce_to": str(listing.schedule.floor), "pricing.min_sale": str(listing.min_sale)})
    return out


LABELS = {"seller": "f.seller", "texts": "f.texts", "pricing.type": "f.type", "pricing.schedule.hold_days": "f.hold_days",
          "pricing.schedule.every_days": "f.every_days", "pricing.schedule.steps": "f.steps",
          "shipping.enabled": "f.shipping", "shipping.options": "f.packages", "sell_directly": "f.sell_directly",
          "republish.enabled": "f.republish", "republish.after_days": "f.after_days", "republish.max": "f.max"}


def label_key(path: str) -> str:
    """i18n key naming a default field (key data "in text" ticks: the key data's own label)."""
    return LABELS.get(path) or "f." + path.split(".")[1]


def pinned_items(settings: Settings, change: dict[str, Any] | None = None) -> dict[str, Any]:
    """Items that store a value equal to a default, so they would not follow it. After a default changed
    (`change`: old defaults and changed paths): the items that still store the old value."""
    defaults = settings.catalog().defaults
    compare, paths = (change["old"], change["paths"]) if change else (defaults, None)
    rows = []
    source = settings.source_dir
    for folder in sorted(source.iterdir()) if source.is_dir() else []:
        if not folder.is_dir() or not catalog.is_item_name(folder.name):
            continue
        raw = catalog.load_raw(folder)
        if not raw:
            continue
        found = inherit.pinned(raw, compare, paths)
        if found:
            rows.append({"key": folder.name, "paths": found,
                         "fields": [(p, label_key(p), inherit.default(compare, p), inherit.default(defaults, p))
                                    for p in found]})
    return {"after_change": bool(change), "rows": rows}


def settings_view(settings: Settings) -> dict[str, Any]:
    raw = settings.raw
    d = raw.get("listing_defaults") or {}
    sched = (d.get("pricing") or {}).get("schedule") or {}
    rep = d.get("republish") or {}
    lim = raw.get("limits") or {}
    pause = lim.get("pause_seconds") or [20, 55]
    return {
        "source_dir": str(settings.source_dir), "source_ok": settings.source_dir.is_dir(),
        "sellers": [{"key": k, "name": v.get("name", ""), "zipcode": (v.get("location") or {}).get("zipcode", ""),
                     "city": (v.get("location") or {}).get("city", "")} for k, v in (raw.get("sellers") or {}).items()],
        "blocks": [{"key": k, "text": v} for k, v in (raw.get("text_blocks") or {}).items()],
        "d": {"seller": d.get("seller", ""), "texts": d.get("texts") or [], "fact_show": fact_show(d), "type": (d.get("pricing") or {}).get("type", "NEGOTIABLE"),
              "hold_days": sched.get("hold_days", ""), "step": sched.get("step", ""), "every_days": sched.get("every_days", ""),
              "steps": sched.get("steps", ""), "shipping_options": (d.get("shipping") or {}).get("options") or [],
              "shipping": bool((d.get("shipping") or {}).get("enabled")), "sell_directly": bool(d.get("sell_directly")), "republish": bool(rep.get("enabled", True)),
              "after_days": rep.get("after_days", 14), "max": rep.get("max", 2),
              "reduce_pct": (d.get("pricing") or {}).get("reduce_to_percent") or "",
              "min_pct": (d.get("pricing") or {}).get("min_sale_percent") or "",
              "exclude": ", ".join((d.get("price_check") or {}).get("exclude") or [])},
        "l": {"max_publish": lim.get("max_publish", 6), "max_actions": lim.get("max_actions", 15),
              "pause_min": pause[0], "pause_max": pause[1]},
        "llm": _llm_view(raw.get("llm") or {}),
        "auto": raw.get("auto") or {}, "login_start": _autostart(),
        "conditions": [{"key": c, "text": (raw.get("condition_texts") or {}).get(c, "")} for c in catalog.CONDITIONS], "browser": raw.get("browser") or {}, "replies": raw.get("replies") or {},
    }


def _autostart() -> bool:
    from . import desktop
    return desktop.autostart_enabled()


def _llm_view(cfg: dict[str, Any]) -> dict[str, Any]:
    from .. import llm
    key_set = bool(llm.load_secrets().get(llm.MISTRAL_KEY))
    models, error = [], None
    if key_set:
        try:
            models = llm.mistral_models()
        except llm.LLMError as exc:
            error = str(exc)
    command = cfg.get("command") or []
    program = llm.find_program(command[0]) if command else None
    return {"provider": cfg.get("provider", "command"), "fallback": cfg.get("fallback", True),
            "model": cfg.get("model", ""), "models": models, "models_error": error, "key_set": key_set,
            "command": shlex.join(command), "program": program,
            "ready": {"command": program is not None, "mistral": key_set and bool(cfg.get("model"))}}


def browse(path: Path) -> dict[str, Any]:
    path = path.expanduser()
    if not path.is_dir():
        path = Path.home()
    try:
        dirs = sorted((p for p in path.iterdir() if p.is_dir() and not p.name.startswith(".")), key=lambda p: p.name.lower())
    except PermissionError:
        dirs = []
    return {"path": str(path), "parent": str(path.parent) if path.parent != path else None,
            "dirs": [{"name": p.name, "path": str(p)} for p in dirs[:500]]}
