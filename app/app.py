"""NorthWave Retention (Dash on Databricks Apps). Agent/Manager is a VIEW switch; access = app CAN_USE (bundle)."""
import logging, os
import dash_bootstrap_components as dbc
from dash import ALL, Dash, Input, Output, State, ctx, dcc, html, no_update
from flask import request

import analytics as An
import backend as B
from views import OFFER_LABELS, SELECTED, agent_view, offers_fig, trend_fig, empty, error, history_list, kpi, layout, manager_view, offer_form, queue_list

log = logging.getLogger("northwave")
app = Dash(__name__, external_stylesheets=[dbc.themes.BOOTSTRAP], suppress_callback_exceptions=True,
           title="NorthWave Retention")
app.layout = layout
pct = lambda v: f"{v * 100:.1f}%"


def safe(fn, *a):
    try:
        return fn(*a), None
    except Exception as e:  # log type + SQLSTATE only: DB error text can echo row values (notes, emails)
        log.error("%s failed: %s %s", fn.__name__, type(e).__name__, getattr(e, "sqlstate", "") or "")
        return None, error(f"Could not load data ({type(e).__name__}). Check the app logs.")


@app.callback(Output("page", "children"), Input("role", "value"))
def page(role):
    return manager_view() if role == "manager" else agent_view()


@app.callback(Output("queue", "children"), Input("f-region", "value"), Input("f-ending", "value"),
              Input("saved", "data"), State("sel", "data"))
def show_queue(region, ending, _saved, sel):
    rows, err = safe(B.queue, region, bool(ending))
    return err or queue_list(rows, pct, sel)


@app.callback(Output({"type": "q", "sid": ALL}, "style"), Input("sel", "data"), State({"type": "q", "sid": ALL}, "id"))
def highlight(sel, ids):  # selected customer stays marked in the queue
    return [SELECTED if i["sid"] == sel else {} for i in ids]


@app.callback(Output("sel", "data"), Input({"type": "q", "sid": ALL}, "n_clicks"), prevent_initial_call=True)
def select(clicks):
    if not ctx.triggered_id or not any(clicks):
        return no_update
    return ctx.triggered_id["sid"]


@app.callback(Output("detail", "children"), Input("sel", "data"), prevent_initial_call=True)
def show_detail(sid):
    (data, err) = safe(B.subscriber, sid)
    if err:
        return err
    row = data[0]
    if not row:
        return empty("Customer not in current scores.")
    live, live_err = safe(B.live_score, row)
    who, _ = safe(An.contact, sid)
    offer = B.recommended_offer(row["top_reasons"])
    rates, _ = safe(An.manager_kpis, An.slot())
    ar = next((o["ar"] for o in (rates[3] if rates else []) if o["offer"] == offer and o["matched"] == "Yes"), None)
    p, reasons, ms = live if live else (row["churn_probability"], row["top_reasons"], None)
    name = f"{who['first_name']} {who['last_name']} · {who['phone']}" if who else "Contact unavailable"
    return html.Div([
        html.Div([html.Span(sid, className="fs-5 fw-semibold me-2"),
                  html.Span(f"{row['region']} · {row['plan']} · {row['contract_type']}", className="text-muted")]),
        html.Div([name, html.Small("  (UC masks apply: app runs as its service principal)",
                                   className="text-muted")], className="mb-3"),
        dbc.Row([
            dbc.Col([html.Div("Churn risk next month", className="text-muted small"),
                     html.Div(pct(p), className="display-6 fw-semibold text-danger"),
                     html.Small(f"live score · {ms:.0f} ms" if ms else "batch score (live scoring unavailable)",
                                className="text-muted")], md=4),
            dbc.Col([html.Div("Why", className="text-muted small"),
                     html.Ul([html.Li(x.strip()) for x in reasons.split(";")], className="mb-0")], md=8),
        ], className="mb-3"),
        live_err or "",
        dbc.Alert([html.Strong(f"Recommended: {OFFER_LABELS[offer]}"),
                   html.Span(f" · accepted {pct(ar)} when matched to this reason" if ar else "")],
                  color="primary", className="py-2"),
        dbc.Button("✦ Talking points", id="tp-btn", color="light", size="sm", className="mb-2"),
        dcc.Loading(html.Div(id="tp-out"), type="dot"),
        offer_form(offer),
    ])


@app.callback(Output("tp-out", "children"), Input("tp-btn", "n_clicks"), State("sel", "data"),
              State("o-type", "value"), prevent_initial_call=True)
def tips(_n, sid, offer):
    data, err = safe(B.subscriber, sid)
    if err:
        return err
    text, err = safe(B.talking_points, data[0], offer)
    return err or dbc.Card(dbc.CardBody(html.Div(text, style={"whiteSpace": "pre-line"})), className="bg-light")


@app.callback(Output("hist", "children"), Input("detail-ready", "data"), Input("saved", "data"), State("sel", "data"))
def history(_ready, _saved, sid):  # on open + after every save
    data, err = safe(B.subscriber, sid)
    return err or history_list(data[1])


@app.callback(Output("o-result", "children"), Output("saved", "data"), Output("o-notes", "value"),
              Input("o-save", "n_clicks"), State("sel", "data"),
              State("o-type", "value"), State("o-outcome", "value"), State("o-notes", "value"),
              prevent_initial_call=True)
def save(_n, sid, offer, outcome, notes):
    agent = request.headers.get("X-Forwarded-Email")
    if not agent:  # every offer must be attributable to a signed-in agent
        return error("No signed-in user identity: offer not saved."), no_update, no_update
    data, err = safe(B.subscriber, sid)
    if err:
        return err, no_update, no_update
    res, err = safe(B.log_offer, sid, agent, offer, outcome, notes, data[0])
    if err:
        return err, no_update, no_update
    oid, created = res
    if not created:  # duplicate within 60 s (double click / retry): nothing written
        return dbc.Alert(f"Already saved as offer #{oid}.", color="info", className="py-2"), no_update, no_update
    return dbc.Alert(f"Saved offer #{oid} for {sid} ({agent}).", color="success", className="py-2"), oid, ""


@app.callback(Output("kpis", "children"), Output("trend", "figure"), Output("offers", "figure"),
              Output("genie-link", "href"), Input("mgr-ready", "data"))
def manager(_ready):
    data, err = safe(An.manager_kpis, An.slot())
    if err:
        return [dbc.Col(err)], {}, {}, no_update
    k, r, trend, offers = data
    cur, prev = k[0], k[1]
    d = (cur["cr"] - prev["cr"]) * 100
    tiles = [kpi(f"Churn rate · {cur['m']:%b %Y}", f"{cur['cr']:.2%}",
                 "flat vs prior month" if abs(d) < 0.005 else f"{d:+.2f} pt vs prior month"),
             kpi("MRR lost to churn", f"${cur['lost']:,.0f}", f"{cur['m']:%b %Y}"),
             kpi("High-risk MRR", f"${r['mrr']:,.0f}", "top 10% of base by risk"),
             kpi("Expected MRR loss", f"${r['exp']:,.0f}", "probability-weighted, next month")]
    f1, f2 = trend_fig(trend), offers_fig(offers)
    genie = f"{B.w.config.host}/genie/rooms/{os.getenv('GENIE_SPACE_ID', '')}"
    return tiles, f1, f2, genie


@app.callback(Output("plan-out", "children"), Input("cap", "value"), Input("save", "value"))
def planner(cap, save_rate):
    p, err = safe(An.score_curve, An.slot())
    if err:
        return err
    base, reached = sum(p), sum(p[:cap])
    saves = reached * save_rate
    churn_now, churn_new = base / len(p), (base - saves) / len(p)
    hit = churn_new <= 0.016
    return dbc.Alert([
        html.Div(f"Working the top {cap:,} of {len(p):,} customers reaches ≈{reached:,.0f} of ≈{base:,.0f} expected "
                 f"churners ({reached / base:.0%}). At a {save_rate:.0%} save rate that is ≈{saves:,.0f} saves/month."),
        html.Div([html.Span(f"Projected monthly churn: {churn_now:.2%} → ", className="fw-semibold"),
                  html.Span(f"{churn_new:.2%}", className="fw-bold fs-5"),
                  html.Span("  meets the 1.6% target" if hit else "  still above the 1.6% target")]),
    ], color="success" if hit else "warning", className="mb-2")


server = app.server
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("DATABRICKS_APP_PORT", "8000")), debug=False)
