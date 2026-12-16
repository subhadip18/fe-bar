"""Genie space "NorthWave Retention Analyst": build, validate, create/update, benchmark. Idempotent.

Usage:  python src/04_genie.py --profile fevm [--eval]
Governed metric views + incidents view only (no raw facts). All SQL runs before the space is touched;
IDs hash the text, so re-runs update in place. --eval = native benchmark run (Beta).
"""
import argparse, hashlib, json, os, subprocess, sys, time
from databricks.sdk import WorkspaceClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # works under python -I too
from genie_content import BENCHMARKS, DESCRIPTION, ENTITY, EXAMPLES, G, INSTRUCTIONS, SAMPLES, TITLE

def hid(*parts):
    return hashlib.md5("|".join(parts).encode()).hexdigest()


def build():
    mvs = [{"identifier": f"{G}.{mv}", "column_configs": [
        {"column_name": c, "enable_entity_matching": True, "enable_format_assistance": True} for c in sorted(cols)]}
        for mv, cols in sorted(ENTITY.items())]
    return {
        "version": 2,
        "config": {"sample_questions": sorted([{"id": hid("s", q), "question": [q]} for q in SAMPLES], key=lambda x: x["id"])},
        "data_sources": {"tables": [{"identifier": f"{G}.network_incidents"}], "metric_views": mvs},
        "instructions": {
            "text_instructions": [{"id": hid("t"), "content": INSTRUCTIONS}],
            "example_question_sqls": sorted([{"id": hid("e", q), "question": [q], "sql": [s]} for q, s in EXAMPLES],
                                            key=lambda x: x["id"])},
        "benchmarks": {"questions": sorted([{"id": hid("b", q), "question": [q], "answer": [{"format": "SQL", "content": [s]}]}
                                            for q, s in BENCHMARKS], key=lambda x: x["id"])},
    }


ap = argparse.ArgumentParser()
ap.add_argument("--profile", required=True)
ap.add_argument("--warehouse", default="e5cfeb2d4af90330")
ap.add_argument("--eval", action="store_true")
a = ap.parse_args()
w = WorkspaceClient(profile=a.profile)

for q, sql in EXAMPLES + BENCHMARKS:  # validate all SQL first
    r = w.statement_execution.execute_statement(statement=sql, warehouse_id=a.warehouse, wait_timeout="50s")
    rows = (r.result.data_array or []) if r.result else []
    if r.status.state.value != "SUCCEEDED" or not rows:
        raise SystemExit(f"INVALID SQL for '{q}': {r.status.state} {r.status.error}")
print(f"VALIDATED {len(EXAMPLES)} example + {len(BENCHMARKS)} benchmark SQL statements (all returned rows)")

me = w.current_user.me().user_name
parent = f"/Workspace/Users/{me}/northwave"
w.workspace.mkdirs(parent)
space = json.dumps(build())
existing = [s for s in (w.genie.list_spaces().spaces or []) if s.title == TITLE]
if existing:
    sid = existing[0].space_id
    w.genie.update_space(sid, serialized_space=space, description=DESCRIPTION, warehouse_id=a.warehouse)
    print("UPDATED space", sid)
else:
    sid = w.genie.create_space(warehouse_id=a.warehouse, serialized_space=space, title=TITLE,
                               description=DESCRIPTION, parent_path=parent).space_id
    print("CREATED space", sid)

if a.eval:
    cli = lambda *args: json.loads(subprocess.run(["databricks", "genie", *args, "--profile", a.profile, "-o", "json"],
                                                  check=True, capture_output=True, text=True).stdout)
    run = cli("genie-create-eval-run", sid, "--json", "{}")  # {} = all benchmarks
    rid = run.get("eval_run_id") or run.get("id")
    while (st := cli("genie-get-eval-run", sid, rid)).get("eval_run_status") not in ("DONE", "FAILED", "CANCELLED"):
        time.sleep(15)
    print("EVAL", rid, st.get("eval_run_status"), {k: st.get(k) for k in st if "num" in k})
    for r in cli("genie-list-eval-results", sid, rid).get("eval_results", []):
        d = cli("genie-get-eval-result-details", sid, rid, r["result_id"])
        print("EVAL", d.get("assessment"), "|", r["question"], "|", d.get("assessment_reasons") or "")
