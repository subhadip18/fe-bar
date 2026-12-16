"""Dash wiring test: a callback only fires if ALL its Inputs exist on the page that holds its Outputs.
Regression for the empty work queue (queue listened to o-result, which only exists after a customer is opened).
Runs offline: the SDK client is stubbed, so no auth or network call happens."""
import os
import sys

import types

import databricks.sdk

databricks.sdk.WorkspaceClient = lambda *a, **k: types.SimpleNamespace(config=None)  # offline: no auth, no network
os.environ.update(LAKEBASE_ENDPOINT="projects/p/branches/b/endpoints/e", CHURN_ENDPOINT="x", LLM_ENDPOINT="y",
                  DATABRICKS_WAREHOUSE_ID="z")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import app as A  # noqa: E402
import views as V  # noqa: E402


def ids(component):
    found, stack = set(), [component]
    while stack:
        c = stack.pop()
        if isinstance(c, (list, tuple)):
            stack.extend(c)
            continue
        if getattr(c, "id", None) and isinstance(c.id, str):
            found.add(c.id)
        stack.extend(x for x in [getattr(c, "children", None)] if x is not None and not isinstance(x, str))
    return found


STATIC = ids(V.layout())
PAGES = {"agent": STATIC | ids(V.agent_view()), "manager": STATIC | ids(V.manager_view())}
PAGES["detail"] = PAGES["agent"] | ids(V.offer_form("network_credit")) | {"tp-btn", "tp-out"}  # incl. hist


def test_every_callback_input_exists_where_its_outputs_live():
    for key, cb in A.app.callback_map.items():
        outs = {o.split(".")[0] for o in key.strip(".").split("...") if not o.startswith("{")}
        ins = {i["id"] for i in cb["inputs"] if not str(i["id"]).startswith("{")}  # pattern-matching ALL may match 0
        page = next((p for p in ("agent", "manager", "detail") if outs <= PAGES[p]), None)
        assert page, f"outputs {outs} not found on any page"
        assert ins <= PAGES[page], f"{outs} never fires: inputs {ins - PAGES[page]} missing on the {page} page"


def test_dynamic_page_content_is_not_triggered_only_by_the_page_switch():
    """Regression for the empty manager view: role switch creates the page AND fired its loader in the same
    request, so the loader's outputs did not exist yet and the update was dropped (endless spinners)."""
    for key, cb in A.app.callback_map.items():
        outs = {o.split(".")[0] for o in key.strip(".").split("...") if not o.startswith("{")}
        ins = {i["id"] for i in cb["inputs"] if not str(i["id"]).startswith("{")}
        if outs and not outs <= STATIC and outs != {"page"}:
            assert ins != {"role"}, f"{outs} is only triggered by the page switch and fires before the page exists"


def test_detail_panel_content_has_a_trigger_inside_the_detail_panel():
    """Outputs that exist only once a customer is opened must not be fired solely by the selection itself
    (the selection is what builds the panel, so the outputs would not exist yet and the update is dropped)."""
    detail_only = PAGES["detail"] - PAGES["agent"]
    for key, cb in A.app.callback_map.items():
        outs = {o.split(".")[0] for o in key.strip(".").split("...") if not o.startswith("{")}
        ins = {i["id"] for i in cb["inputs"] if not str(i["id"]).startswith("{")}
        if outs and outs <= detail_only:
            assert ins & detail_only, f"{outs} fires only from {ins}, before the detail panel exists"


def test_detail_spinner_only_reacts_to_opening_a_customer():
    """Regression: dcc.Loading around the detail panel re-mounted the notes box on every keystroke (cursor jumped),
    because by default ANY nested callback output triggers it."""
    import dash
    loaders, stack = [], [V.agent_view()]
    while stack:
        c = stack.pop()
        if isinstance(c, dash.dcc.Loading) and getattr(c.children, "id", None) == "detail":
            loaders.append(c)
        kids = getattr(c, "children", None)
        stack.extend(kids if isinstance(kids, list) else [kids] if kids is not None and not isinstance(kids, str) else [])
    assert loaders and loaders[0].target_components == {"detail": "children"}
    notes = [c for c in [V.offer_form("x")] for c in c.children if getattr(c, "id", None) == "o-notes"]
    assert notes and notes[0].debounce is True


def test_selected_customer_is_highlighted_and_survives_queue_refresh():
    rows = [{"subscriber_id": s, "region": "Inland", "plan": "Basic", "last_outcome": None, "churn_probability": 0.2,
             "top_reasons": "Paid late this month"} for s in ("NW-000001", "NW-000002")]
    items = V.queue_list(rows, str, selected="NW-000002").children
    assert [bool(i.style) for i in items] == [False, True]  # redrawn list keeps the highlight
    styles = A.highlight("NW-000001", [{"type": "q", "sid": "NW-000001"}, {"type": "q", "sid": "NW-000002"}])
    assert styles[0] == V.SELECTED and styles[1] == {}


def test_llm_reply_is_text_even_when_the_model_returns_content_blocks():
    """Regression (found by src/ml/eval_talking_points.py): newer models can return a list of content blocks
    (reasoning + text) instead of a string; the talking-points panel must get plain text."""
    import backend as B
    blocks = [{"type": "reasoning", "summary": [{"type": "summary_text", "text": ""}]},
              {"type": "text", "text": "- Line one\n- Line two\n- Line three"}]
    assert B.reply_text(blocks) == "- Line one\n- Line two\n- Line three"
    assert B.reply_text("- plain string") == "- plain string"


def test_llm_reply_edge_cases_and_no_offer_skips_the_llm():
    import backend as B
    assert B.reply_text([{"type": "text", "text": None}, {"type": "text", "text": "ok"}]) == "ok"  # null text block
    assert B.reply_text(None) == ""
    row = {"plan": "Basic", "contract_type": "12-month", "tenure_months": 3, "top_reasons": "Paid late this month"}
    assert "no offer" in B.talking_points(row, "no_offer").lower()  # stubbed client: an LLM call here would raise
