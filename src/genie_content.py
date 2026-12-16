"""Content of the Genie space "NorthWave Retention Analyst": instructions, examples, benchmarks (built by 04_genie.py).
Benchmarks are checked SQL ground truth (2 phrasings x 6 business questions); examples cover query shapes and are
deliberately different questions, so Genie learns patterns instead of memorising benchmark answers."""
G = "northwave_telco.gold"
TITLE = "NorthWave Retention Analyst"
DESCRIPTION = ("Churn, churn risk, revenue at risk and retention-offer performance for NorthWave Mobile postpaid. "
               "For retention managers and analysts. No customer PII.")
INSTRUCTIONS = [
    "'This month' = the latest Month in the data (currently Nov 2026); 'last month' = the month before. Never use current_date().",
    "'High-risk' = Risk Tier 'High' (top 10% of active subscribers by churn probability, the agents' monthly capacity).",
    "Churn RISK (probability) exists only for the current snapshot in risk_metrics. For trends over time use Churn Rate in churn_metrics.",
    "MRR = monthly plan fees only (no overage or device instalments). Acceptance Rate = accepted / (accepted + declined).",
    "Region 'Unknown' is 240 CRM records with a missing region. Exclude it from regional rankings unless the user asks for it.",
    "'Last 90 days' for complaints = the 3-month complaint measures in risk_metrics.",
    "'Which regions/plans had the largest change...' (plural): return ALL of them ranked, so managers can compare.",
    "Ratio measures (rates, shares) are fractions with percentage formatting: never multiply them by 100.",
    "Offer Type 'no_offer' = no incentive was made: exclude it from offer rankings and acceptance comparisons.",
    "An incident affects every month it OVERLAPS (start_ts < month end AND end_ts >= month start), not only its start month.",
    "Churn reacts to network problems with ~1 month lag: explain a churn spike by comparing with months BEFORE the incident and checking incidents in the prior month.",
]
SAMPLES = [
    "How many high-risk subscribers have a contract ending in the next 60 days, by plan?",
    "What share of high-risk subscribers raised a network complaint in the last 90 days?",
    "Which retention offer has the highest acceptance rate for high-risk subscribers?",
    "What is the monthly recurring revenue of high-risk subscribers?",
    "How does churn rate differ between month-to-month and 24-month contracts?",
    "Why did Coastal churn spike in July 2026?",
]
EXAMPLES = [  # one per query shape, distinct from benchmarks
    ("Which plan had the highest churn rate in the latest month?",
     f"SELECT cm.`Plan`, MEASURE(cm.`Churn Rate`) AS churn_rate FROM {G}.churn_metrics AS cm "
     f"WHERE cm.`Month` = (SELECT max(m.`Month`) FROM {G}.churn_metrics AS m) GROUP BY ALL ORDER BY churn_rate DESC"),
    ("Show MRR lost per month in 2026",
     f"SELECT cm.`Month`, MEASURE(cm.`MRR Lost`) AS mrr_lost FROM {G}.churn_metrics AS cm "
     f"WHERE year(cm.`Month`) = 2026 GROUP BY ALL ORDER BY cm.`Month`"),
    ("Acceptance rate for matched vs unmatched offers",
     f"SELECT om.`Matched To Primary Reason`, MEASURE(om.`Acceptance Rate`) AS acceptance_rate, MEASURE(om.`Offers`) AS offers "
     f"FROM {G}.offer_metrics AS om WHERE om.`Offer Type` <> 'no_offer' GROUP BY ALL"),
    ("For Rural East, show monthly churn rate and dropped calls with any network incidents overlapping each month",
     f"WITH m AS (SELECT cm.`Month`, MEASURE(cm.`Churn Rate`) AS churn_rate, MEASURE(cm.`Avg Dropped Calls`) AS dropped_calls "
     f"FROM {G}.churn_metrics AS cm WHERE cm.`Region` = 'Rural East' GROUP BY ALL) SELECT m.`Month`, m.churn_rate, "
     f"m.dropped_calls, concat_ws(', ', collect_list(ni.incident_id)) AS overlapping_incidents FROM m LEFT JOIN "
     f"{G}.network_incidents AS ni ON ni.region = 'Rural East' AND ni.start_ts < add_months(m.`Month`, 1) "
     f"AND ni.end_ts >= m.`Month` GROUP BY m.`Month`, m.churn_rate, m.dropped_calls ORDER BY m.`Month`"),
]
Q1 = (f"SELECT `Region`, MEASURE(`Churn Rate`) FILTER (WHERE `Month` = '2026-11-01') - MEASURE(`Churn Rate`) FILTER "
      f"(WHERE `Month` = '2026-10-01') AS churn_rate_change FROM {G}.churn_metrics WHERE `Region` <> 'Unknown' "
      f"GROUP BY `Region` ORDER BY churn_rate_change DESC")
Q2 = (f"SELECT `Plan`, MEASURE(`Scored Subscribers`) AS subscribers FROM {G}.risk_metrics WHERE `Risk Tier` = 'High' "
      f"AND `Contract Ending In Next 60 Days` = 'Yes' GROUP BY `Plan` ORDER BY subscribers DESC")
Q3 = f"SELECT MEASURE(`Recent Network Complaint Share`) AS share FROM {G}.risk_metrics WHERE `Risk Tier` = 'High'"
Q4 = (f"SELECT `Offer Type`, MEASURE(`Acceptance Rate`) AS acceptance_rate FROM {G}.offer_metrics "
      f"WHERE `Risk Tier At Offer` = 'High' AND `Offer Type` <> 'no_offer' GROUP BY `Offer Type` ORDER BY acceptance_rate DESC")
Q4TOP = Q4 + " LIMIT 1"  # singular question: one row
Q5 = f"SELECT MEASURE(`MRR`) AS mrr FROM {G}.risk_metrics WHERE `Risk Tier` = 'High'"
Q6 = (f"SELECT `Contract Type`, MEASURE(`Churn Rate`) AS churn_rate FROM {G}.churn_metrics "
      f"WHERE `Contract Type` IN ('month-to-month', '24-month') GROUP BY `Contract Type` ORDER BY churn_rate DESC")
Q6B = f"SELECT `Contract Type`, MEASURE(`Churn Rate`) AS churn_rate FROM {G}.churn_metrics GROUP BY `Contract Type` ORDER BY churn_rate DESC"
BENCHMARKS = [
    ("Which regions had the largest increase in churn rate this month vs last month?", Q1),
    ("Compare churn rate by region between the latest month and the month before: where did it rise most?", Q1),
    ("How many high-risk subscribers have a contract ending in the next 60 days, by plan?", Q2),
    ("Break down High risk customers whose contract is up for renewal in the next two months by plan", Q2),
    ("What share of high-risk subscribers raised a network complaint in the last 90 days?", Q3),
    ("Percentage of high risk customers with a recent network complaint", Q3),
    ("Which retention offer has the highest acceptance rate for high-risk subscribers?", Q4TOP),
    ("Rank offer types by acceptance rate for offers made to high risk customers", Q4),
    ("What is the monthly recurring revenue of high-risk subscribers?", Q5),
    ("How much MRR sits in the High risk tier?", Q5),
    ("How does churn rate differ between month-to-month and 24-month contracts?", Q6),
    ("Churn rate by contract type", Q6B),
]
ENTITY = {"churn_metrics": ["Contract Type", "Plan", "Region"], "risk_metrics": ["Contract Type", "Plan", "Region", "Risk Tier"],
          "offer_metrics": ["Offer Type", "Outcome", "Region", "Risk Tier At Offer"]}
