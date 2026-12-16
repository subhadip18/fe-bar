"""Churn model as an MLflow pyfunc: probability + top-3 human-readable reasons per subscriber.

Reasons come from LightGBM's native SHAP values (booster.predict(pred_contrib=True)), so the
real-time endpoint explains every score with no extra `shap` dependency. One-hot columns are
summed back to their source feature, so "contract_type" is one reason, not three.
"""
import numpy as np
import pandas as pd
import mlflow

NUMERIC = ["data_gb", "voice_minutes", "dropped_calls", "roaming_days", "plan_fee", "overage_charge",
           "amount_due", "days_late", "tickets", "network_tickets", "billing_tickets", "negative_tickets",
           "cancel_intent", "tenure_months", "months_to_contract_end", "dropped_calls_3m",
           "network_tickets_3m", "negative_tickets_3m", "late_payments_3m", "overage_months_3m", "autopay"]
CATEGORICAL = ["region", "plan", "contract_type", "device_tier"]
FEATURES = NUMERIC + CATEGORICAL

# Agent-facing wording for the strongest churn drivers (fallback: the feature name).
REASON_TEXT = {
    "months_to_contract_end": "Contract ends soon",
    "contract_type": "Month-to-month contract",
    "network_tickets_3m": "Network complaints (last 3 months)",
    "network_tickets": "Network complaint this month",
    "dropped_calls_3m": "Frequent dropped calls",
    "dropped_calls": "Dropped calls this month",
    "negative_tickets_3m": "Negative support experiences",
    "negative_tickets": "Unhappy support contact this month",
    "cancel_intent": "Mentioned leaving / cancelling",
    "late_payments_3m": "Recent late payments",
    "days_late": "Paid late this month",
    "overage_charge": "Overage charges this month",
    "overage_months_3m": "Repeated overage bills",
    "autopay": "Not on autopay",
    "tenure_months": "New customer (short tenure)",
    "region": "Region with network issues",
    "billing_tickets": "Billing complaint",
}


def feature_columns():
    """Model input contract, applied at the SOURCE (Spark): every numeric feature is a double and
    categoricals are strings. The signature, batch scoring and the app's real-time calls all use it."""
    from pyspark.sql import functions as F
    return [F.col(c).cast("double").alias(c) for c in NUMERIC] + CATEGORICAL


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """Same cleaning at training, batch and real-time time (no train/serve skew)."""
    X = df.reindex(columns=FEATURES).copy()
    for c in NUMERIC:
        X[c] = pd.to_numeric(X[c], errors="coerce").astype("float64")
    X["months_to_contract_end"] = X["months_to_contract_end"].fillna(-1.0)  # -1 = no fixed term
    X[NUMERIC] = X[NUMERIC].fillna(0.0)
    for c in CATEGORICAL:
        X[c] = X[c].where(X[c].notna(), "Unknown").astype(str)
    return X


class ChurnModel(mlflow.pyfunc.PythonModel):
    def __init__(self, pipeline, top_k: int = 3):
        self.pipeline = pipeline  # sklearn Pipeline: ColumnTransformer(one-hot) -> LGBMClassifier
        self.top_k = top_k

    def _source_index(self):
        pre = self.pipeline.named_steps["pre"]
        out = []
        for name in pre.get_feature_names_out():   # "num__dropped_calls_3m", "cat__region_Coastal"
            kind, col = name.split("__", 1)
            # Numeric: exact name (dropped_calls_3m must not map to dropped_calls). One-hot: source prefix.
            out.append(col if kind == "num" else next(f for f in CATEGORICAL if col.startswith(f + "_")))
        return out

    def predict(self, context, model_input, params=None):
        X = prepare(pd.DataFrame(model_input))
        pre, clf = self.pipeline.named_steps["pre"], self.pipeline.named_steps["clf"]
        Xt = pre.transform(X)
        proba = clf.predict_proba(Xt)[:, 1]
        contrib = clf.booster_.predict(Xt, pred_contrib=True)[:, :-1]  # drop bias column
        src = np.array(self._source_index())
        by_feat = pd.DataFrame(contrib, columns=src).T.groupby(level=0).sum().T  # rows x FEATURES
        reasons = []
        for _, row in by_feat.iterrows():
            top = row[row > 0].sort_values(ascending=False).head(self.top_k)
            reasons.append("; ".join(REASON_TEXT.get(f, f) for f in top.index))
        return pd.DataFrame({"churn_probability": np.round(proba, 4), "top_reasons": reasons})
