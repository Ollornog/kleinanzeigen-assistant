"""Values that follow the defaults: comparing, dropping, pinned values (no web framework)."""
from kassist import catalog, inherit


def test_drop_removes_nested_values_and_empty_parents():
    values = {"pricing": {"type": "FIXED", "start": 5}, "shipping": {"enabled": True}, "facts": {"condition": {"value": "ok", "show": True}}}
    inherit.drop(values, "pricing.type")
    inherit.drop(values, "shipping.enabled")
    inherit.drop(values, "facts.condition.show")
    inherit.drop(values, "republish.max")                        # not there: nothing happens
    assert values == {"pricing": {"start": 5}, "facts": {"condition": {"value": "ok"}}}


def test_default_norm_and_what_the_editor_sends():
    defaults = {"pricing": {"type": "FIXED"}, "seller": "Alex", "texts": ["legal", "payment"]}
    assert inherit.default(defaults, "pricing.type") == "FIXED" and inherit.default({}, "pricing.type") == "NEGOTIABLE"
    assert inherit.default({}, "seller") is None                           # no default seller: nothing to follow
    assert inherit.norm("texts", ["payment", "legal"]) == inherit.norm("texts", ["legal", "payment"])
    assert inherit.norm("seller", "Alex") == inherit.norm("seller", "alex")
    assert inherit.norm("shipping.enabled", True) == "true" and inherit.norm("facts.condition.show", False) == ""
    form = {"shipping.enabled": "true", "facts.condition.show": "on"}
    lists = {"texts": ["payment", "legal"]}
    sent = lambda p: inherit.submitted(p, form.get, lambda n: lists.get(n, []))
    assert sent("texts") == "legal|payment" and sent("shipping.enabled") == "true"
    assert sent("facts.condition.show") == "on" and sent("sell_directly") == "false"


def test_follows_lists_unset_fields_and_key_data_only_when_filled():
    raw = {"pricing": {"start": 5, "type": "FIXED"}, "facts": {"condition": {"value": "ok"}}}
    marks = inherit.follows(raw, {"texts": ["legal"]})
    assert "pricing.type" not in marks and marks["texts"] == "legal" and marks["shipping.enabled"] == "false"
    assert marks["facts.condition.show"] == "on" and "facts.function.show" not in marks


def test_keep_following_drops_only_unchanged_fields():
    values = {"pricing": {"type": "NEGOTIABLE", "start": 5}, "shipping": {"enabled": True}, "texts": ["legal"]}
    marks = {"pricing.type": "NEGOTIABLE", "shipping.enabled": "false", "texts": "legal", "nonsense": "x"}
    sent = {"pricing.type": "NEGOTIABLE", "shipping.enabled": "true", "texts": "legal"}
    inherit.keep_following(values, marks, sent)
    assert values == {"pricing": {"start": 5}, "shipping": {"enabled": True}}   # changed shipping is stored


def test_pinned_and_changed():
    raw = {"pricing": {"type": "NEGOTIABLE"}, "shipping": {"enabled": True}, "republish": {"max": 3}}
    assert inherit.pinned(raw, {}) == ["pricing.type"]                           # equal to the built-in default
    assert inherit.pinned(raw, {"shipping": {"enabled": True}}) == ["pricing.type", "shipping.enabled"]
    assert inherit.pinned(raw, {}, ["shipping.enabled"]) == []
    old, new = {"pricing": {"type": "NEGOTIABLE"}}, {"pricing": {"type": "FIXED"}, "republish": {"max": 2}}
    assert inherit.changed(old, new) == ["pricing.type"]                          # max 2 is the built-in anyway


def test_unpin_rewrites_the_item_and_keeps_the_market_block(tmp_path):
    folder = tmp_path / "Helm"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(b"\xff\xd8")
    catalog.save_listing(folder, {"title": "Shark Helm", "description": "x", "pricing": {"start": 50, "type": "NEGOTIABLE"}})
    catalog.write_market(folder, {"at": "2026-11-29 12:00", "median": 40})
    inherit.unpin(folder, ["pricing.type", "nonsense"], catalog.Catalog())
    assert catalog.load_listing(folder, catalog.Catalog(defaults={"pricing": {"type": "FIXED"}})).price_type == "FIXED"
    raw = catalog.load_raw(folder)
    assert raw["pricing"].get("type") is None and raw["pricing"]["start"] == 50       # null = not set: follows
    assert raw["market"][0]["median"] == 40
