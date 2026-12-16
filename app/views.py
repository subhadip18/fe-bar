"""Layouts: Agent (queue + call workspace) and Manager (KPIs, trend, offers, capacity planner).
Every data panel has explicit loading (dcc.Loading), empty and error states (rendered by app.py helpers)."""
import dash_bootstrap_components as dbc
import plotly.express as px
from dash import dcc, html

REGIONS = ["Coastal", "Inland", "Metro North", "Metro South", "Rural East"]
OFFER_LABELS = {"network_credit": "Network credit", "contract_renewal_bonus": "Contract renewal bonus",
                "plan_upgrade": "Plan upgrade (same price)", "loyalty_discount": "Loyalty discount",
                "device_upgrade": "Early device upgrade", "no_offer": "No offer made"}
OUTCOMES = ["pending", "accepted", "declined", "no_answer"]


def card(title, body, extra=None, **kw):
    return dbc.Card([dbc.CardHeader([html.Span(title, className="fw-semibold"), extra or ""],
                                    className="d-flex justify-content-between align-items-center"),
                     dbc.CardBody(body)], className="shadow-sm h-100", **kw)


def header():
    return dbc.Navbar(dbc.Container([
        html.Div([html.Span("NorthWave", className="fw-bold me-1"), html.Span("Retention", className="text-muted")],
                 className="fs-5"),
        dbc.RadioItems(id="role", value="agent", inline=True, className="btn-group", inputClassName="btn-check",
                       labelClassName="btn btn-outline-primary", labelCheckedClassName="active",
                       options=[{"label": "Agent", "value": "agent"}, {"label": "Manager", "value": "manager"}]),
    ], fluid=True), className="border-bottom bg-white mb-3")


def agent_view():
    filters = html.Div([
        dcc.Dropdown(id="f-region", options=REGIONS, placeholder="All regions", clearable=True, className="mb-2"),
        dbc.Checkbox(id="f-ending", label="Contract ending in next 60 days", value=False),
    ], className="mb-2")
    queue = card("Work queue · High risk", [filters, dcc.Loading(html.Div(id="queue"))],
                 html.Small("ranked by churn probability", className="text-muted"))
    # Spinner only for opening a customer: by default ANY nested output (e.g. typing in notes) would re-mount the form.
    detail = card("Customer", dcc.Loading(html.Div(id="detail", children=empty("Select a customer from the queue.")),
                                          target_components={"detail": "children"}))
    return dbc.Row([dbc.Col(queue, lg=5), dbc.Col(detail, lg=7)], className="g-3")


def offer_form(recommended):
    return html.Div([
        html.Hr(),
        html.Div("Log the call", className="fw-semibold mb-2"),
        dbc.Row([
            dbc.Col(dbc.Select(id="o-type", value=recommended,
                               options=[{"label": v, "value": k} for k, v in OFFER_LABELS.items()]), md=6),
            dbc.Col(dbc.Select(id="o-outcome", value="pending",
                               options=[{"label": o.replace("_", " ").title(), "value": o} for o in OUTCOMES]), md=6),
        ], className="g-2 mb-2"),
        dbc.Textarea(id="o-notes", placeholder="Notes (do not enter phone numbers, emails or addresses)",
                     maxLength=500, className="mb-2", debounce=True),  # value updates on blur, not per keystroke
        dbc.Button("Save offer", id="o-save", color="primary"),
        html.Div(id="o-result", className="mt-2"),
        html.Div("History", className="fw-semibold mt-3 mb-1"),
        dcc.Store(id="detail-ready", data=True),  # fires the history load once this panel exists
        html.Div(id="hist"),
    ])


BADGE = {"accepted": "success", "declined": "secondary", "pending": "warning", "no_answer": "dark"}
SELECTED = {"borderLeft": "4px solid #0d6efd", "background": "#eef4ff"}  # readable with the red risk %


def queue_list(rows, pct, selected=None):
    if not rows:
        return empty("No High-risk customers match.")
    return dbc.ListGroup([dbc.ListGroupItem([
        html.Div([html.Span(r["subscriber_id"], className="fw-semibold me-2"),
                  html.Span(f"{r['region']} · {r['plan']}", className="text-muted small"),
                  dbc.Badge(r["last_outcome"].replace("_", " "), color=BADGE.get(r["last_outcome"], "dark"),
                            className="ms-2") if r["last_outcome"] else None,
                  html.Span(pct(r["churn_probability"]), className="float-end fw-semibold text-danger")]),
        html.Div(r["top_reasons"].split(";")[0], className="small text-muted"),
    ], id={"type": "q", "sid": r["subscriber_id"]}, action=True, n_clicks=0,
        style=SELECTED if r["subscriber_id"] == selected else {}) for r in rows], flush=True)


def history_list(hist):
    if not hist:
        return empty("No previous offers.")
    return html.Ul([html.Li(f"{h['created_at']:%d %b %H:%M} · {OFFER_LABELS.get(h['offer_type'], h['offer_type'])} · "
                            f"{h['outcome'].replace('_', ' ')}") for h in hist])


def manager_view():
    return html.Div([
        dcc.Store(id="mgr-ready", data=True),  # fires the loader once this page exists (not on the role switch)
        dcc.Loading(dbc.Row(id="kpis", className="g-3 mb-3")),
        dbc.Row([
            dbc.Col(card("Churn rate by region · 12 months", dcc.Loading(dcc.Graph(id="trend", config={"displayModeBar": False}))), lg=7),
            dbc.Col(card("Offer acceptance · matched to churn reason vs not",
                         dcc.Loading(dcc.Graph(id="offers", config={"displayModeBar": False}))), lg=5),
        ], className="g-3 mb-3"),
        card("Capacity planner: what it takes to reach the 1.6% target", [
            dbc.Row([
                dbc.Col([dbc.Label("Contacts per month"),
                         dcc.Slider(id="cap", min=1000, max=16000, step=500, value=4000,
                                    marks={m: f"{m // 1000}k" for m in (1000, 4000, 8000, 12000, 16000)})], md=6),
                dbc.Col([dbc.Label("Save rate (accepted and stayed)"),
                         dcc.Slider(id="save", min=0.05, max=0.6, step=0.05, value=0.25,
                                    marks={v: f"{int(v * 100)}%" for v in (0.05, 0.25, 0.3, 0.5, 0.6)})], md=6),
            ]),
            dcc.Loading(html.Div(id="plan-out", className="mt-3")),
            html.Small("Expected churners reached = sum of model probabilities of the top-N risk list (current scores). "
                       "Save rate is a business assumption owned by the retention team.", className="text-muted"),
        ], html.A("Ask Genie →", id="genie-link", target="_blank", className="btn btn-sm btn-outline-primary")),
    ])


def empty(text):
    return html.Div(text, className="text-muted text-center py-5")


def error(text):
    return dbc.Alert(text, color="danger", className="mb-0")


def kpi(label, value, sub=None):
    return dbc.Col(dbc.Card(dbc.CardBody([
        html.Div(label, className="text-muted small"),
        html.Div(value, className="fs-3 fw-semibold", style={"fontVariantNumeric": "tabular-nums"}),
        html.Div(sub or "", className="small text-muted"),
    ]), className="shadow-sm h-100"), md=3)


def layout():
    # Stores live in the static layout: callbacks only fire when all their Inputs exist on the page.
    return html.Div([header(), dbc.Container(html.Div(id="page"), fluid=True), dcc.Store(id="sel"), dcc.Store(id="saved")],
                    style={"background": "#f6f7f9", "minHeight": "100vh"})

def trend_fig(trend):
    f1 = px.line(trend, x="m", y="cr", color="region", labels={"m": "", "cr": "Churn rate", "region": ""})
    f1.update_yaxes(tickformat=".1%").update_layout(margin=dict(l=10, r=10, t=10, b=10), height=320,
                                                    plot_bgcolor="white", legend=dict(orientation="h", y=-0.15))
    f1.add_vrect(x0="2026-06-01", x1="2026-07-28", fillcolor="orange", opacity=0.12, line_width=0,
                 annotation_text="INC-0601 Coastal backhaul", annotation_position="top left")
    return f1


def offers_fig(offers):
    bars = [{"offer": OFFER_LABELS.get(o["offer"], o["offer"]), "ar": o["ar"],
             "m": "Matched to churn reason" if o["matched"] == "Yes" else "Not matched"} for o in offers]
    f2 = px.bar(sorted(bars, key=lambda o: o["offer"]), x="ar", y="offer", color="m", orientation="h", barmode="group",
                labels={"ar": "Acceptance rate", "offer": "", "m": ""},
                color_discrete_map={"Matched to churn reason": "#0d6efd", "Not matched": "#adb5bd"})
    f2.update_xaxes(tickformat=".0%").update_layout(margin=dict(l=10, r=10, t=10, b=10), height=320, plot_bgcolor="white",
                                                    legend=dict(orientation="h", y=-0.2))
    return f2
