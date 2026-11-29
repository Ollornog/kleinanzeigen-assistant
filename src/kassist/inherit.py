"""Item values that follow the settings' defaults (`listing_defaults`) instead of being stored in the item.

A field an item does not set takes the default when the listing is read (`catalog.deep_merge`), so a later
change of the default reaches every item that follows it. The editor shows such a value with a "default"
tag and leaves it out again when saving, unless the person changed it.

Values an item stores although they equal the default ("pinned", e.g. written by older kassist versions)
are never changed silently: the settings page lists them and asks (`pinned`, `unpin`).
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping

from . import catalog

# path -> how the editor sends it: text/int (one field), bool ("true"/"false"), list (ticked boxes), show (tick)
FIELDS: dict[str, str] = {
    "seller": "text", "texts": "list", "pricing.type": "text",
    "pricing.schedule.hold_days": "int", "pricing.schedule.every_days": "int", "pricing.schedule.steps": "int",
    "shipping.enabled": "bool", "shipping.options": "list", "sell_directly": "bool",
    "republish.enabled": "bool", "republish.after_days": "int", "republish.max": "int",
    **{f"facts.{key}.show": "show" for key, _line, _show in catalog.FACTS},
}
# what the listing uses when the settings say nothing (mirrors catalog.listing_from_dict)
BUILTIN: dict[str, Any] = {
    "texts": [], "pricing.type": "NEGOTIABLE", "pricing.schedule.hold_days": 14, "pricing.schedule.every_days": 7,
    "shipping.enabled": False, "shipping.options": [], "sell_directly": False,
    "republish.enabled": True, "republish.after_days": 14, "republish.max": 2,
    **{f"facts.{key}.show": show for key, _line, show in catalog.FACTS},
}


def _get(source: Mapping[str, Any], path: str) -> Any:
    cur: Any = source
    for part in path.split("."):
        if not isinstance(cur, Mapping) or part not in cur:
            return None
        cur = cur[part]
    return cur


def default(defaults: Mapping[str, Any], path: str) -> Any:
    """The value an item gets for `path` when it does not set it (None: there is no default)."""
    value = _get(defaults, path)
    return BUILTIN.get(path) if value in (None, "") else value


def norm(path: str, value: Any) -> str:
    """One comparable string per value, the same for stored values and for what the editor sends."""
    kind = FIELDS[path]
    if value is None:
        return ""
    if kind == "bool":
        return "true" if value in (True, "true") else "false"
    if kind == "show":
        return "on" if value in (True, "on") else ""
    if kind == "list":
        return "|".join(sorted(str(v) for v in value))
    if kind == "text" and path == "seller":
        return str(value).strip().lower()                 # seller names match regardless of case
    return str(value).strip()


def submitted(path: str, get: Callable[[str], Any], getlist: Callable[[str], list[Any]]) -> str:
    """What the editor form sends for `path`, normalized like `norm`."""
    kind = FIELDS[path]
    if kind == "list":
        return norm(path, [v for v in getlist(path) if str(v)])
    raw = get(path)
    return norm(path, "" if raw is None else str(raw))


def drop(values: dict[str, Any], path: str) -> None:
    """Remove `path` from nested `values`; parents left empty go too."""
    parts = path.split(".")
    trail = [values]
    for part in parts[:-1]:
        nxt = trail[-1].get(part)
        if not isinstance(nxt, dict):
            return
        trail.append(nxt)
    trail[-1].pop(parts[-1], None)
    for depth in range(len(parts) - 1, 0, -1):
        if trail[depth] == {}:
            trail[depth - 1].pop(parts[depth - 1], None)


def follows(raw: Mapping[str, Any], defaults: Mapping[str, Any]) -> dict[str, str]:
    """Paths the item leaves to the defaults, with the normalized default (the editor sends it back to say
    "still the default")."""
    out = {}
    for path in FIELDS:
        if path.startswith("facts.") and _get(raw, path.rsplit(".", 1)[0]) is None:
            continue                                      # no such key data: nothing to show or store
        if _get(raw, path) is None and default(defaults, path) is not None:
            out[path] = norm(path, default(defaults, path))
    return out


def keep_following(values: dict[str, Any], marks: Mapping[str, str], sent: Mapping[str, str]) -> None:
    """Saving the editor: a field that followed the default (`marks`: path -> default shown) and still
    holds that value is left out, so it keeps following; a changed one is stored."""
    for path, shown in marks.items():
        if path in FIELDS and sent.get(path) == shown:
            drop(values, path)


def pinned(raw: Mapping[str, Any], defaults: Mapping[str, Any], paths: Iterable[str] | None = None) -> list[str]:
    """Paths the item stores with exactly the value `defaults` give (it would not notice a change)."""
    out = []
    for path in paths if paths is not None else FIELDS:
        value, base = _get(raw, path), default(defaults, path)
        if value is not None and base is not None and norm(path, value) == norm(path, base):
            out.append(path)
    return out


def changed(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    """Default paths whose value differs between two `listing_defaults`."""
    return [p for p in FIELDS if norm(p, default(old, p)) != norm(p, default(new, p))]


def unpin(folder, paths: Iterable[str], cat: catalog.Catalog) -> None:
    """Let the item follow the defaults again for `paths` (removed from its listing.yaml)."""
    raw = _pruned(catalog.load_raw(folder))       # the template writes unset fields as null
    for path in paths:
        if path in FIELDS:
            drop(raw, path)
    catalog.save_listing(folder, raw, cat)


def _pruned(value: Any) -> Any:
    """Without None/"" entries (nested), like the editor sends an item."""
    if isinstance(value, dict):
        out = {k: _pruned(v) for k, v in value.items() if v not in (None, "")}
        return {k: v for k, v in out.items() if v != {}}
    return value
