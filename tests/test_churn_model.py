"""Unit tests for the churn pyfunc: output contract, feature mapping, and train/serve cleaning."""
import inspect
import os
import sys

import numpy as np
import pandas as pd
import pytest
from lightgbm import LGBMClassifier
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

HERE = os.path.dirname(os.path.abspath(globals().get("__file__") or inspect.currentframe().f_code.co_filename))  # no __file__ on serverless tasks
sys.path.insert(0, os.path.join(HERE, "..", "src", "ml"))
from churn_model import CATEGORICAL, FEATURES, NUMERIC, ChurnModel, prepare  # noqa: E402


def synthetic(n=3000, seed=0):
    r = np.random.default_rng(seed)
    df = pd.DataFrame({c: r.poisson(1.0, n).astype(float) for c in NUMERIC})
    df["months_to_contract_end"] = np.where(r.random(n) < 0.4, np.nan, r.integers(0, 24, n))
    df["region"] = r.choice(["Coastal", "Inland", None], n)
    df["plan"] = r.choice(["Basic", "Plus"], n)
    df["contract_type"] = r.choice(["month-to-month", "24-month"], n)
    df["device_tier"] = r.choice(["Mid", "Budget"], n)
    # Churn driven only by dropped_calls_3m: the reasons must name it, not dropped_calls.
    y = (df["dropped_calls_3m"] + r.normal(0, 0.3, n) > 2.5).astype(int)
    return df, y


@pytest.fixture(scope="module")
def model():
    df, y = synthetic()
    pre = ColumnTransformer([("num", "passthrough", NUMERIC),
                             ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL)])
    X = prepare(df)
    pre.fit(X)
    clf = LGBMClassifier(n_estimators=50, verbose=-1).fit(pre.transform(X), y)
    return ChurnModel(Pipeline([("pre", pre), ("clf", clf)]))


def test_output_contract(model):
    df, _ = synthetic(50, seed=1)
    out = model.predict(None, df)
    assert list(out.columns) == ["churn_probability", "top_reasons"]
    assert len(out) == 50
    assert out.churn_probability.between(0, 1).all()


def test_reason_names_exact_numeric_feature(model):
    df, _ = synthetic(200, seed=2)
    high = df.assign(dropped_calls_3m=6.0)
    reasons = model.predict(None, high).top_reasons
    assert reasons.str.startswith("Frequent dropped calls").mean() > 0.9  # dropped_calls_3m, not dropped_calls


def test_source_index_maps_every_column(model):
    src = model._source_index()
    assert set(src) <= set(FEATURES)
    assert src.count("region") == 3  # Coastal, Inland, Unknown one-hot columns fold back to one feature


def test_prepare_handles_missing_and_unknown():
    raw = pd.DataFrame([{"region": None, "plan": "Plus", "months_to_contract_end": None, "autopay": True}])
    X = prepare(raw)
    assert list(X.columns) == FEATURES
    assert X.loc[0, "region"] == "Unknown"
    assert X.loc[0, "months_to_contract_end"] == -1.0
    assert X.loc[0, "autopay"] == 1.0 and X.loc[0, "tickets"] == 0.0


if __name__ == "__main__":  # runs as the first task of the training job (same serverless env as training)
    sys.dont_write_bytecode = True  # Workspace files cannot hold __pycache__ dirs (pytest assertion rewrite)
    rc = pytest.main([os.path.join(HERE, "test_churn_model.py"), "-v", "-p", "no:cacheprovider"])
    if rc != 0:  # serverless treats ANY SystemExit (even 0) as failure, so only raise on failing tests
        raise RuntimeError(f"unit tests failed (pytest exit code {rc})")
