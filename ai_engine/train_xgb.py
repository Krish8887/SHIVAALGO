#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd


def train_xgb_from_df(df: pd.DataFrame, model_out: Path, metrics_out: Path | None = None, min_rows: int = 300) -> tuple[bool, dict]:
    try:
        from xgboost import XGBClassifier
    except Exception as e:  # noqa: BLE001
        return False, {"error": f"Install xgboost first: {e}"}

    try:
        from sklearn.metrics import accuracy_score, classification_report
    except Exception as e:  # noqa: BLE001
        return False, {"error": f"Install scikit-learn first: {e}"}

    if len(df) < int(min_rows):
        return False, {"error": f"Not enough rows: {len(df)} < {int(min_rows)}"}
    if "target" not in df.columns:
        return False, {"error": "Missing target column in features CSV"}

    drop_cols = {"snapshot_utc", "target", "spot_fwd", "ret_fwd"}
    feat_cols = [c for c in df.columns if c not in drop_cols]
    X = df[feat_cols].replace([np.inf, -np.inf], np.nan).fillna(0.0).astype(float)
    y_map = {"SELL": 0, "HOLD": 1, "BUY": 2}
    y = df["target"].astype(str).str.upper().map(y_map).fillna(1).astype(int)

    split = int(len(df) * 0.8)
    X_tr, X_te = X.iloc[:split], X.iloc[split:]
    y_tr, y_te = y.iloc[:split], y.iloc[split:]
    if X_te.empty:
        return False, {"error": "Need more rows for test split."}

    model = XGBClassifier(
        n_estimators=300,
        max_depth=5,
        learning_rate=0.05,
        subsample=0.9,
        colsample_bytree=0.9,
        objective="multi:softprob",
        num_class=3,
        eval_metric="mlogloss",
        random_state=42,
    )
    model.fit(X_tr, y_tr)
    pred = model.predict(X_te)
    rep_txt = classification_report(y_te, pred, target_names=["SELL", "HOLD", "BUY"], digits=4)
    print(rep_txt)
    rep_obj = classification_report(y_te, pred, target_names=["SELL", "HOLD", "BUY"], output_dict=True)
    acc = float(accuracy_score(y_te, pred))

    bundle = {
        "model": model,
        "feature_columns": feat_cols,
        "label_map_inv": {0: "SELL", 1: "HOLD", 2: "BUY"},
    }
    model_out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, model_out)
    print(f"Saved model bundle -> {model_out}")
    metrics_path = metrics_out if metrics_out is not None else model_out.with_suffix(model_out.suffix + ".metrics.json")
    metrics = {
        "rows_total": int(len(df)),
        "rows_train": int(len(X_tr)),
        "rows_test": int(len(X_te)),
        "accuracy": acc,
        "class_distribution": df["target"].astype(str).value_counts(dropna=False).to_dict(),
        "report": rep_obj,
        "feature_count": int(len(feat_cols)),
    }
    metrics_path.parent.mkdir(parents=True, exist_ok=True)
    metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved metrics -> {metrics_path}")
    return True, metrics


def main() -> int:
    p = argparse.ArgumentParser(description="Train XGBoost BUY/SELL/HOLD model.")
    p.add_argument("--features-csv", type=Path, required=True, help="Output of feature_builder.py")
    p.add_argument("--model-out", type=Path, required=True, help="Output .joblib model bundle")
    p.add_argument("--metrics-out", type=Path, help="Optional output JSON metrics path")
    p.add_argument("--min-rows", type=int, default=300, help="Minimum rows required to train")
    args = p.parse_args()

    df = pd.read_csv(args.features_csv)
    ok, info = train_xgb_from_df(df, args.model_out, args.metrics_out, min_rows=int(args.min_rows))
    if not ok:
        print(str(info.get("error", "XGB training failed")))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

