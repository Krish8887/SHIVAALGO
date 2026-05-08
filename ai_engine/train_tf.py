#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


def train_tf_from_df(
    df: pd.DataFrame,
    model_out: Path,
    metrics_out: Path | None = None,
    min_rows: int = 300,
    epochs: int = 20,
    batch_size: int = 32,
) -> tuple[bool, dict]:
    try:
        import tensorflow as tf
    except Exception as e:  # noqa: BLE001
        return False, {"error": f"Install tensorflow first: {e}"}

    if len(df) < int(min_rows):
        return False, {"error": f"Not enough rows: {len(df)} < {int(min_rows)}"}
    if "target" not in df.columns:
        return False, {"error": "Missing target column in features CSV"}

    drop_cols = {"snapshot_utc", "target", "spot_fwd", "ret_fwd"}
    feat_cols = [c for c in df.columns if c not in drop_cols]
    X = df[feat_cols].replace([np.inf, -np.inf], np.nan).fillna(0.0).astype(np.float32).to_numpy()
    y_map = {"SELL": 0, "HOLD": 1, "BUY": 2}
    y = df["target"].astype(str).str.upper().map(y_map).fillna(1).astype(int).to_numpy()

    split = int(len(df) * 0.8)
    X_tr, X_te = X[:split], X[split:]
    y_tr, y_te = y[:split], y[split:]
    if len(X_te) == 0:
        return False, {"error": "Need more rows for test split."}

    tf.random.set_seed(42)
    model = tf.keras.Sequential(
        [
            tf.keras.layers.Input(shape=(X_tr.shape[1],)),
            tf.keras.layers.Dense(64, activation="relu"),
            tf.keras.layers.Dropout(0.2),
            tf.keras.layers.Dense(32, activation="relu"),
            tf.keras.layers.Dense(3, activation="softmax"),
        ]
    )
    model.compile(optimizer="adam", loss="sparse_categorical_crossentropy", metrics=["accuracy"])
    model.fit(
        X_tr,
        y_tr,
        validation_data=(X_te, y_te),
        epochs=int(epochs),
        batch_size=int(batch_size),
        verbose=0,
    )
    loss, acc = model.evaluate(X_te, y_te, verbose=0)
    model_out.parent.mkdir(parents=True, exist_ok=True)
    model.save(str(model_out))

    probs = model.predict(X_te, verbose=0)
    pred = np.argmax(probs, axis=1)
    per_class = {}
    inv = {0: "SELL", 1: "HOLD", 2: "BUY"}
    for idx, name in inv.items():
        mask = y_te == idx
        if not np.any(mask):
            per_class[name] = {"support": 0, "accuracy": None}
            continue
        per_class[name] = {"support": int(mask.sum()), "accuracy": float((pred[mask] == idx).mean())}

    metrics = {
        "rows_total": int(len(df)),
        "rows_train": int(len(X_tr)),
        "rows_test": int(len(X_te)),
        "accuracy": float(acc),
        "loss": float(loss),
        "class_distribution": df["target"].astype(str).value_counts(dropna=False).to_dict(),
        "feature_count": int(len(feat_cols)),
        "per_class": per_class,
        "feature_columns": feat_cols,
        "label_map_inv": {0: "SELL", 1: "HOLD", 2: "BUY"},
    }
    mpath = metrics_out if metrics_out is not None else model_out.with_suffix(".metrics.json")
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return True, metrics


def main() -> int:
    p = argparse.ArgumentParser(description="Train TensorFlow BUY/SELL/HOLD model.")
    p.add_argument("--features-csv", type=Path, required=True)
    p.add_argument("--model-out", type=Path, required=True, help="Output folder or .keras path")
    p.add_argument("--metrics-out", type=Path, help="Optional metrics JSON")
    p.add_argument("--min-rows", type=int, default=300)
    p.add_argument("--epochs", type=int, default=20)
    p.add_argument("--batch-size", type=int, default=32)
    args = p.parse_args()

    df = pd.read_csv(args.features_csv)
    model_out = args.model_out
    if model_out.suffix.lower() not in (".keras", ".h5"):
        model_out = model_out / "model.keras"
    ok, info = train_tf_from_df(
        df,
        model_out=model_out,
        metrics_out=args.metrics_out,
        min_rows=int(args.min_rows),
        epochs=int(args.epochs),
        batch_size=int(args.batch_size),
    )
    if not ok:
        print(str(info.get("error", "TF training failed")))
        return 1
    print(f"Saved TensorFlow model -> {model_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

