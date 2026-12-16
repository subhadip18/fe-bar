"""Shared config, Column helpers and support-ticket text templates for the generator.

Support-ticket text templates, keyed "<category>|<neg|neu>".

The category and sentiment are hidden from the raw ticket feed. The pipeline has to recover
them from free text with AI Functions, and the true labels (written separately) measure
how accurate that step is. Placeholders: {plan}, {amount}, {region}.
"""

import argparse
from pyspark.sql import functions as F

START, MONTHS = "2025-12-01", 12                   # Dec 2025 .. Nov 2026
INC_REGION, INC_MONTHS = "Coastal", (6, 7)         # Jun, Jul 2026: backhaul degradation


def args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalog", required=True)
    ap.add_argument("--subscribers", type=int, default=50000)
    ap.add_argument("--b0", type=float, default=-5.0)  # hazard intercept, tuned for ~2%/month
    a = ap.parse_args()
    return a, f"/Volumes/{a.catalog}/raw/landing", f"{a.catalog}.raw"


def pick(u, pairs):
    """Weighted category from a uniform column (never flat distributions)."""
    acc, e = 0.0, None
    for v, w in pairs:
        acc += w
        e = F.when(F.col(u) < acc, v) if e is None else e.when(F.col(u) < acc, v)
    return e.otherwise(pairs[-1][0])


def lmap(d):
    return F.create_map(*[F.lit(x) for kv in d.items() for x in kv])


def lognorm(median, sigma, seed):
    return F.exp(F.log(median) + sigma * F.randn(seed))


def bad(p, seed):
    """Injected data-quality defect flag (exercises pipeline expectations)."""
    return F.rand(seed) < p


TEMPLATES = {
    "network|neg": [
        "Calls keep dropping in {region}, three times today alone. This is unacceptable for what I pay.",
        "No signal at home in {region} for two weeks now. I work from home and cannot take calls.",
        "Data is crawling, pages won't load. Every time I call you say it is being fixed.",
        "My calls cut out mid-sentence constantly since last month. Thinking about switching carriers.",
        "Coverage in {region} has gotten terrible. My neighbours on other networks are fine.",
    ],
    "network|neu": [
        "Noticed a few dropped calls near the train station in {region}, can you check the tower?",
        "Is there maintenance planned in {region}? Signal was weak this morning.",
        "How do I enable wifi calling? Indoor reception is a bit weak.",
    ],
    "billing|neg": [
        "My bill is ${amount} higher than usual. Nobody warned me I was over my data on {plan}.",
        "I was charged a late fee even though I paid. Fix this or I am leaving.",
        "Overage charges again! ${amount} extra this month, this plan is a rip-off.",
        "Why does my invoice never match what the store promised for the {plan} plan?",
        "Double charged this month. Third billing problem this year.",
    ],
    "billing|neu": [
        "Can you explain the ${amount} line item on my latest invoice?",
        "I would like to switch to autopay, how do I set it up?",
        "Please send me a copy of last month's bill for my expense report.",
    ],
    "device|neg": [
        "The phone I bought from you overheats and restarts. Store refused to help.",
        "Replacement device still has not arrived after ten days.",
    ],
    "device|neu": [
        "How do I transfer contacts to my new phone?",
        "Is my device eligible for an upgrade yet?",
        "My eSIM activation is pending, can you help?",
    ],
    "plan|neg": [
        "I am paying for {plan} and getting nothing extra. Competitors offer double the data.",
        "The promo price on {plan} ended and my bill jumped. Nobody told me.",
    ],
    "plan|neu": [
        "What would it cost to move from {plan} to a bigger data plan?",
        "Can I add a family line to my {plan} plan?",
        "Do you have an international add-on for {plan}?",
    ],
    "general|neg": [
        "Waited 45 minutes on hold and got disconnected. Terrible service.",
        "Your app logs me out every day and support never answers chat.",
    ],
    "general|neu": [
        "How do I update the email address on my account?",
        "Please update my mailing address.",
        "What are your store opening hours on weekends?",
    ],
    "cancellation|neg": [
        "I want to cancel my contract. Coverage and billing have both been awful.",
        "Please give me my port-out code, I am moving to another carrier.",
        "Cancel my line. I have complained for months and nothing changes.",
        "What is the early termination fee? I am done with this network.",
    ],
    "cancellation|neu": [
        "I am moving abroad next month, how do I close my account?",
        "Please cancel the second line on my account, my son has his own plan now.",
    ],
}
