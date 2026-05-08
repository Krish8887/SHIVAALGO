#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from ai_engine.feature_builder import build_training_frame
from ai_engine.train_tf import train_tf_from_df
from ai_engine.train_xgb import train_xgb_from_df


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_retrain_pipeline(
    *,
    chain_glob: str,
    out_dir: Path,
    horizon_steps: int,
    move_threshold: float,
    min_rows: int,
    enable_tf: bool,
    tf_epochs: int,
    tf_batch_size: int,
) -> tuple[bool, dict]:
    files = sorted(Path().glob(chain_glob))
    if not files:
        return False, {"error": f"No files matched: {chain_glob}"}

    frames: list[pd.DataFrame] = []
    source_counts: dict[str, int] = {}
    for f in files:
        try:
            df = build_training_frame(f, horizon_steps=int(horizon_steps), move_threshold=float(move_threshold))
        except Exception:
            continue
        if df is None or df.empty:
            continue
        frames.append(df)
        source_counts[str(f)] = int(len(df))
    if not frames:
        return False, {"error": "No usable training rows from matched files"}

    full = pd.concat(frames, ignore_index=True)
    if len(full) < int(min_rows):
        return False, {"error": f"Not enough rows after merge: {len(full)} < {int(min_rows)}"}

    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    feat_csv = out_dir / f"features_{stamp}.csv"
    full.to_csv(feat_csv, index=False)

    xgb_model = out_dir / f"xgb_{stamp}.joblib"
    xgb_metrics = out_dir / f"xgb_{stamp}.metrics.json"
    xgb_ok, xgb_info = train_xgb_from_df(full, xgb_model, xgb_metrics, min_rows=int(min_rows))
    if not xgb_ok:
        return False, {"error": f"XGBoost failed: {xgb_info.get('error', 'unknown')}"}

    tf_status: dict = {"enabled": bool(enable_tf), "ok": False, "reason": "disabled"}
    if enable_tf:
        tf_model = out_dir / f"tf_{stamp}.keras"
        tf_metrics = out_dir / f"tf_{stamp}.metrics.json"
        tf_ok, tf_info = train_tf_from_df(
            full,
            model_out=tf_model,
            metrics_out=tf_metrics,
            min_rows=int(min_rows),
            epochs=int(tf_epochs),
            batch_size=int(tf_batch_size),
        )
        if tf_ok:
            tf_status = {"enabled": True, "ok": True, "model_path": str(tf_model), "metrics_path": str(tf_metrics)}
        else:
            tf_status = {"enabled": True, "ok": False, "reason": str(tf_info.get("error", "tf failed"))}

    manifest = {
        "created_at_utc": _iso_now(),
        "chain_glob": chain_glob,
        "rows_total": int(len(full)),
        "source_file_count": int(len(source_counts)),
        "source_rows": source_counts,
        "features_csv": str(feat_csv),
        "xgb": {"ok": True, "model_path": str(xgb_model), "metrics_path": str(xgb_metrics)},
        "tensorflow": tf_status,
        "label_distribution": full["target"].astype(str).value_counts(dropna=False).to_dict(),
    }
    manifest_path = out_dir / f"retrain_manifest_{stamp}.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    latest = out_dir / "retrain_manifest_latest.json"
    latest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return True, manifest


def main() -> int:
    p = argparse.ArgumentParser(description="Retrain AI pipeline (XGBoost + optional TensorFlow).")
    p.add_argument("--chain-glob", default="chain_logs/*_chain_rows.csv")
    p.add_argument("--out-dir", type=Path, default=Path("ai_engine") / "models")
    p.add_argument("--horizon-steps", type=int, default=3)
    p.add_argument("--move-threshold", type=float, default=0.0008)
    p.add_argument("--min-rows", type=int, default=300)
    p.add_argument("--enable-tf", action="store_true")
    p.add_argument("--tf-epochs", type=int, default=20)
    p.add_argument("--tf-batch-size", type=int, default=32)
    args = p.parse_args()

    ok, info = run_retrain_pipeline(
        chain_glob=str(args.chain_glob),
        out_dir=args.out_dir,
        horizon_steps=int(args.horizon_steps),
        move_threshold=float(args.move_threshold),
        min_rows=int(args.min_rows),
        enable_tf=bool(args.enable_tf),
        tf_epochs=int(args.tf_epochs),
        tf_batch_size=int(args.tf_batch_size),
    )
    if not ok:
        print(str(info.get("error", "pipeline failed")))
        return 1
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

