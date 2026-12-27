"""Zippto Night Owl — reproducible cleaning, unit economics, and experiment analysis.

Reads the raw competition files and writes verified JSON for the dashboard,
plus SQL that recomputes the 12 business questions independently in DuckDB.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.proportion import proportions_ztest

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT
EXPORT = ROOT / "data" / "exports"
PUBLIC = ROOT / "frontend" / "data"
SQL_DIR = ROOT / "sql"
PROCESSED = ROOT / "data" / "processed"

LAUNCH = pd.Timestamp("2026-09-28 00:00:00")
WEEK_ORIGIN = pd.Timestamp("2026-08-03")
MARGIN = 0.22
PACKAGING = 7.0
NIGHT_STORE_COST = 2300.0

CITY_MAP = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "gurugram": "Gurugram",
    "gurgaon": "Gurugram",
    "hyderabad": "Hyderabad",
    "hyd": "Hyderabad",
}
CANON_CITIES = ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]


def canon_city(value: str) -> str:
    key = str(value).strip().lower()
    if key not in CITY_MAP:
        raise ValueError(f"Unmapped city spelling: {value!r}")
    return CITY_MAP[key]


def money(value) -> float:
    return round(float(value), 2)


def pct(value) -> float:
    return round(float(value), 2)


def rate(numer, denom) -> float:
    if denom == 0:
        return float("nan")
    return float(numer) / float(denom)


def write_json(name: str, payload) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=True)
    for folder in (EXPORT, PUBLIC):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")


def load_raw():
    orders = pd.read_csv(
        RAW / "orders.csv",
        dtype=str,
        keep_default_na=False,
    )
    customers = pd.read_csv(RAW / "customers.csv", dtype=str)
    stores = pd.read_csv(RAW / "stores.csv", dtype=str)
    riders = pd.read_csv(RAW / "riders.csv", dtype=str)
    experiment = pd.read_csv(RAW / "experiment_assignment.csv", dtype=str)
    rider_cost = pd.read_csv(RAW / "cost_rider_by_hour.csv")
    cost_sheet = json.loads((RAW / "cost_sheet.json").read_text(encoding="utf-8"))
    return orders, customers, stores, riders, experiment, rider_cost, cost_sheet


def parse_timestamps(created_at: pd.Series) -> pd.Series:
    is_utc = created_at.str.endswith("Z")
    parsed = pd.Series(pd.NaT, index=created_at.index, dtype="datetime64[ns]")
    if is_utc.any():
        parsed.loc[is_utc] = (
            pd.to_datetime(created_at.loc[is_utc], utc=True, format="%Y-%m-%dT%H:%M:%SZ")
            .dt.tz_convert("Asia/Kolkata")
            .dt.tz_localize(None)
        )
    if (~is_utc).any():
        parsed.loc[~is_utc] = pd.to_datetime(
            created_at.loc[~is_utc], format="%Y-%m-%d %H:%M:%S"
        )
    if parsed.isna().any():
        raise ValueError("Unparseable timestamps remain")
    return parsed


def prepare_orders(orders: pd.DataFrame, rider_cost: pd.DataFrame, stores: pd.DataFrame):
    raw_rows = len(orders)
    utc_mask = orders["created_at"].str.endswith("Z")
    legacy_mask = orders["source_system"].eq("legacy_pos")
    if int(utc_mask.sum()) != int(legacy_mask.sum()) or not bool((utc_mask == legacy_mask).all()):
        raise AssertionError("UTC Z suffix and legacy_pos source_system do not match")

    raw_city_counts = (
        orders["city"].value_counts().rename_axis("raw_city").reset_index(name="rows")
    )
    raw_city_counts["canonical_city"] = raw_city_counts["raw_city"].map(canon_city)
    raw_city_counts["needs_correction"] = raw_city_counts["raw_city"] != raw_city_counts["canonical_city"]

    work = orders.copy()
    work["file_row"] = np.arange(len(work))
    work["is_utc"] = utc_mask.to_numpy()
    work["created_at_ist"] = parse_timestamps(work["created_at"])
    work["city_raw"] = work["city"]
    work["city_needs_correction"] = ~work["city"].isin(CANON_CITIES)
    work["city"] = work["city"].map(canon_city)
    work["gmv"] = work["gmv"].astype(float)
    work["discount"] = work["discount"].astype(float)
    work["delivery_fee"] = work["delivery_fee"].astype(float)
    work["promised_minutes"] = work["promised_minutes"].astype(float)
    work["delivered_minutes"] = pd.to_numeric(work["delivered_minutes"], errors="coerce")
    work["is_test"] = work["is_test"].eq("True")

    duplicate_ids = int(work["order_id"].duplicated().sum())
    duplicated = work["order_id"].duplicated(keep=False)
    if duplicated.any():
        economic = [
            "gmv",
            "discount",
            "delivery_fee",
            "status",
            "customer_id",
            "store_id",
            "promised_minutes",
            "delivered_minutes",
            "is_test",
            "promo_code",
        ]
        mismatch = (
            work.loc[duplicated]
            .groupby("order_id")[economic + ["created_at_ist"]]
            .nunique(dropna=False)
        )
        bad_economic = mismatch[economic].gt(1).any().loc[lambda s: s].index.tolist()
        if bad_economic:
            raise AssertionError(f"Duplicate order_ids differ on {bad_economic}")
        time_mismatch = int((mismatch["created_at_ist"] > 1).sum())
        if time_mismatch:
            raise AssertionError(f"{time_mismatch} duplicate ids disagree after IST conversion")

    work["_city_pref"] = np.where(work["city_raw"].isin(CANON_CITIES), 0, 1)
    work["_src_pref"] = np.where(work["source_system"].eq("app"), 0, 1)
    work = work.sort_values(
        ["order_id", "_city_pref", "_src_pref", "file_row"], kind="mergesort"
    )
    deduped = work.drop_duplicates("order_id", keep="first").copy()
    removed_dup_rows = raw_rows - len(deduped)

    test_rows_removed = int(deduped["is_test"].sum())
    clean = deduped.loc[~deduped["is_test"]].copy()

    stores = stores.copy()
    stores["night_enabled"] = stores["night_enabled"].eq("True")
    stores["city"] = stores["city"].map(canon_city)
    clean = clean.merge(
        stores[["store_id", "city", "night_enabled"]].rename(columns={"city": "store_city"}),
        on="store_id",
        how="left",
        validate="many_to_one",
    )
    if clean["store_city"].isna().any():
        raise AssertionError("Orders reference unknown stores")
    city_store_conflict = int((clean["city"] != clean["store_city"]).sum())
    if city_store_conflict:
        clean["city"] = clean["store_city"]

    clean["hour"] = clean["created_at_ist"].dt.hour
    clean["order_date"] = clean["created_at_ist"].dt.normalize()
    clean["is_night"] = clean["hour"] < 4
    clean["since_launch"] = clean["created_at_ist"] >= LAUNCH
    clean["week_index"] = ((clean["order_date"] - WEEK_ORIGIN).dt.days // 7).astype(int)
    clean["on_time"] = clean["delivered_minutes"] <= clean["promised_minutes"]

    cost_map = dict(zip(rider_cost["hour"].astype(int), rider_cost["rider_cost_per_order"].astype(float)))
    if set(cost_map) != set(range(24)):
        raise AssertionError("Rider cost table does not cover 24 hours")
    clean["rider_cost"] = clean["hour"].map(cost_map).astype(float)

    refunds = clean.loc[clean["status"].eq("REFUNDED")].copy()
    parents = clean.loc[clean["status"].ne("REFUNDED")].copy()
    if not refunds["order_id"].str.endswith("-R").all():
        raise AssertionError("Refund ids are not suffixed with -R")
    refunds["parent_order_id"] = refunds["order_id"].str[:-2]
    if refunds["parent_order_id"].duplicated().any():
        raise AssertionError("Multiple refund rows for one parent order")
    if set(refunds["parent_order_id"]) - set(parents["order_id"]):
        raise AssertionError("Refund without a parent order")

    refund_amounts = refunds[["parent_order_id", "gmv", "created_at_ist"]].rename(
        columns={"gmv": "refund_gmv", "created_at_ist": "refunded_at", "parent_order_id": "order_id"}
    )
    delivered = parents.loc[parents["status"].eq("DELIVERED")].merge(
        refund_amounts, on="order_id", how="left"
    )
    delivered["refund_gmv"] = delivered["refund_gmv"].fillna(0.0)
    delivered["has_refund"] = delivered["refund_gmv"] < 0
    cancelled = parents.loc[parents["status"].eq("CANCELLED")].copy()

    # Margin base uses GMV minus the recorded discount, then the linked refund
    # (already negative). Delivery fees stay on the delivered order: refund rows
    # carry a zero fee, so the fee was not given back.
    delivered["goods_base"] = delivered["gmv"] - delivered["discount"] + delivered["refund_gmv"]
    delivered["net_revenue"] = MARGIN * delivered["goods_base"] + delivered["delivery_fee"]
    delivered["variable_cost"] = delivered["rider_cost"] + PACKAGING
    delivered["variable_cm"] = delivered["net_revenue"] - delivered["variable_cost"]
    delivered["net_gmv"] = delivered["gmv"] + delivered["refund_gmv"]

    quality = {
        "raw_rows": raw_rows,
        "raw_status": orders["status"].value_counts().to_dict(),
        "utc_rows": int(utc_mask.sum()),
        "legacy_pos_rows": int(legacy_mask.sum()),
        "duplicate_rows_removed": int(removed_dup_rows),
        "unique_order_ids": int(deduped["order_id"].nunique()),
        "test_rows_raw": int(orders["is_test"].eq("True").sum()),
        "test_orders_removed": test_rows_removed,
        "rows_after_dedup_and_test_removal": int(len(clean)),
        "delivered_orders": int(len(delivered)),
        "cancelled_orders": int(len(cancelled)),
        "refund_rows": int(len(refunds)),
        "city_rows_needing_correction": int(work["city_needs_correction"].sum()),
        "city_store_conflicts_after_map": city_store_conflict,
        "raw_city_counts": raw_city_counts.to_dict(orient="records"),
        "utc_rows_retained_as_kept_copy": int(deduped.loc[~deduped["is_test"], "is_utc"].sum()),
        "duplicate_pairs_with_utc_and_ist_copies": int(
            work.loc[duplicated].groupby("order_id")["is_utc"].nunique().gt(1).sum()
        ),
        "min_timestamp_ist": str(clean["created_at_ist"].min()),
        "max_timestamp_ist": str(clean["created_at_ist"].max()),
        "launch_ist": str(LAUNCH),
        "night_definition": "[00:00, 04:00) IST — hours 0, 1, 2 and 3",
        "margin": MARGIN,
        "packaging": PACKAGING,
        "night_store_cost": NIGHT_STORE_COST,
    }
    return delivered, cancelled, refunds, clean, quality, stores


def night_store_grid(delivered: pd.DataFrame, clean: pd.DataFrame, stores: pd.DataFrame):
    max_date = clean["order_date"].max()
    nights = pd.date_range(LAUNCH.normalize(), max_date, freq="D")
    night_stores = stores.loc[stores["night_enabled"], ["store_id", "city"]].copy()
    grid = night_stores.assign(_k=1).merge(pd.DataFrame({"order_date": nights, "_k": 1}), on="_k").drop(columns="_k")
    night_orders = delivered.loc[delivered["since_launch"] & delivered["is_night"]]
    observed = (
        night_orders.groupby(["store_id", "order_date"], as_index=False)
        .size()
        .rename(columns={"size": "orders"})
    )
    grid = grid.merge(observed, on=["store_id", "order_date"], how="left")
    grid["orders"] = grid["orders"].fillna(0).astype(int)
    grid["store_cost"] = NIGHT_STORE_COST
    empty = int((grid["orders"] == 0).sum())
    non_enabled_night_orders = int((night_orders["night_enabled"] == False).sum())  # noqa: E712
    return {
        "nights": int(len(nights)),
        "first_night": str(nights.min().date()),
        "last_night": str(nights.max().date()),
        "night_enabled_stores": int(len(night_stores)),
        "store_nights": int(len(grid)),
        "empty_store_nights": empty,
        "night_store_cost_total": money(len(grid) * NIGHT_STORE_COST),
        "non_enabled_store_night_orders": non_enabled_night_orders,
        "grid": grid,
        "night_stores": night_stores,
    }


def slice_metrics(df: pd.DataFrame, store_cost: float) -> dict:
    orders = int(len(df))
    gmv = float(df["gmv"].sum()) if orders else 0.0
    refund_gmv = float(df["refund_gmv"].sum()) if orders else 0.0
    variable_cm = float(df["variable_cm"].sum()) if orders else 0.0
    net_revenue = float(df["net_revenue"].sum()) if orders else 0.0
    rider = float(df["rider_cost"].sum()) if orders else 0.0
    packaging = float(orders * PACKAGING)
    fees = float(df["delivery_fee"].sum()) if orders else 0.0
    discount = float(df["discount"].sum()) if orders else 0.0
    on_time = int(df["on_time"].sum()) if orders else 0
    total_cm = variable_cm - store_cost
    return {
        "orders": orders,
        "gmv": gmv,
        "refund_gmv": refund_gmv,
        "refunded_gmv": abs(refund_gmv),
        "net_gmv": gmv + refund_gmv,
        "discount": discount,
        "delivery_fee": fees,
        "net_revenue": net_revenue,
        "rider_cost": rider,
        "packaging_cost": packaging,
        "night_store_cost": store_cost,
        "variable_cm": variable_cm,
        "contribution_margin": total_cm,
        "aov": rate(gmv, orders),
        "on_time_pct": 100 * rate(on_time, orders),
        "refund_rate_pct": 100 * rate(abs(refund_gmv), gmv) if gmv else float("nan"),
        "cm_per_order": rate(total_cm, orders),
        "variable_cm_per_order": rate(variable_cm, orders),
        "on_time_orders": on_time,
    }


def publish_slice(metrics: dict) -> dict:
    out = dict(metrics)
    for key in [
        "gmv",
        "refund_gmv",
        "refunded_gmv",
        "net_gmv",
        "discount",
        "delivery_fee",
        "net_revenue",
        "rider_cost",
        "packaging_cost",
        "night_store_cost",
        "variable_cm",
        "contribution_margin",
        "aov",
        "cm_per_order",
        "variable_cm_per_order",
    ]:
        out[key] = money(metrics[key])
    out["on_time_pct"] = pct(metrics["on_time_pct"])
    out["refund_rate_pct"] = pct(metrics["refund_rate_pct"])
    return out


def welch_ci(treatment: np.ndarray, control: np.ndarray):
    nt, nc = len(treatment), len(control)
    mt, mc = float(treatment.mean()), float(control.mean())
    vt, vc = float(treatment.var(ddof=1)), float(control.var(ddof=1))
    se = np.sqrt(vt / nt + vc / nc)
    df = (vt / nt + vc / nc) ** 2 / ((vt / nt) ** 2 / (nt - 1) + (vc / nc) ** 2 / (nc - 1))
    tcrit = float(stats.t.ppf(0.975, df))
    diff = mt - mc
    t_stat, p_value = stats.ttest_ind(treatment, control, equal_var=False)
    return {
        "diff": diff,
        "ci95": [diff - tcrit * se, diff + tcrit * se],
        "df": float(df),
        "t": float(t_stat),
        "p": float(p_value),
        "se": float(se),
        "mean_t": mt,
        "mean_c": mc,
    }


def bootstrap_lift(treatment: np.ndarray, control: np.ndarray, draws: int = 2000):
    rng = np.random.default_rng(20260928)
    nt, nc = len(treatment), len(control)
    lifts = np.empty(draws)
    diffs = np.empty(draws)
    for i in range(draws):
        mt = rng.choice(treatment, size=nt, replace=True).mean()
        mc = rng.choice(control, size=nc, replace=True).mean()
        diffs[i] = mt - mc
        lifts[i] = mt / mc - 1 if mc else np.nan
    return {
        "lift_ci95": [float(np.nanpercentile(lifts, 2.5)), float(np.nanpercentile(lifts, 97.5))],
        "diff_ci95": [float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))],
        "draws": draws,
    }


def group_experiment_stats(users: pd.DataFrame, orders: pd.DataFrame, label: str) -> dict:
    counts = orders.groupby("customer_id").size()
    per_user = users["customer_id"].map(counts).fillna(0).to_numpy(dtype=float)
    buyers = int((per_user > 0).sum())
    linked = orders
    return {
        "group": label,
        "assigned_users": int(len(users)),
        "orders": int(per_user.sum()),
        "orders_per_user": float(per_user.mean()) if len(per_user) else float("nan"),
        "median_orders": float(np.median(per_user)) if len(per_user) else float("nan"),
        "conversion_pct": 100 * rate(buyers, len(users)),
        "buyers": buyers,
        "frequency_among_buyers": rate(per_user.sum(), buyers) if buyers else float("nan"),
        "aov": rate(linked["gmv"].sum(), len(linked)) if len(linked) else float("nan"),
        "mean_delivery_fee": float(linked["delivery_fee"].mean()) if len(linked) else float("nan"),
        "zero_fee_share_pct": 100 * rate((linked["delivery_fee"] == 0).sum(), len(linked)) if len(linked) else float("nan"),
        "variable_cm_per_order": rate(linked["variable_cm"].sum(), len(linked)) if len(linked) else float("nan"),
        "total_variable_cm": float(linked["variable_cm"].sum()) if len(linked) else 0.0,
        "net_gmv": float(linked["net_gmv"].sum()) if len(linked) else 0.0,
        "per_user": per_user,
    }


def build_metrics(delivered, clean, stores, customers, experiment, quality):
    grid_info = night_store_grid(delivered, clean, stores)
    grid = grid_info["grid"]
    post = delivered.loc[delivered["since_launch"]].copy()
    night = post.loc[post["is_night"]].copy()
    day = post.loc[~post["is_night"]].copy()
    store_cost = float(grid_info["night_store_cost_total"])

    all_time = slice_metrics(delivered, 0.0)
    post_all = slice_metrics(post, store_cost)
    night_m = slice_metrics(night, store_cost)
    day_m = slice_metrics(day, 0.0)

    city_rows = []
    for city in CANON_CITIES:
        city_night_orders = night.loc[night["city"].eq(city)]
        city_day = day.loc[day["city"].eq(city)]
        city_post = post.loc[post["city"].eq(city)]
        city_cost = float(grid.loc[grid["city"].eq(city), "store_cost"].sum())
        night_metrics = slice_metrics(city_night_orders, city_cost)
        day_metrics = slice_metrics(city_day, 0.0)
        post_metrics = slice_metrics(city_post, city_cost)
        empty_nights = int(((grid["city"] == city) & (grid["orders"] == 0)).sum())
        store_nights = int((grid["city"] == city).sum())
        night_orders_n = night_metrics["orders"]
        cover = (
            NIGHT_STORE_COST / night_metrics["variable_cm_per_order"]
            if night_metrics["variable_cm_per_order"] and night_metrics["variable_cm_per_order"] > 0
            else None
        )
        city_rows.append(
            {
                "city": city,
                "post": publish_slice(post_metrics),
                "night": publish_slice(night_metrics),
                "day": publish_slice(day_metrics),
                "night_store_cost": money(city_cost),
                "empty_store_nights": empty_nights,
                "store_nights": store_nights,
                "orders_per_store_night": round(night_orders_n / store_nights, 2) if store_nights else None,
                "breakeven_orders_per_store_night": round(cover, 2) if cover else None,
            }
        )
    city_rows_sorted = sorted(city_rows, key=lambda r: r["post"]["net_gmv"], reverse=True)
    worst = min(city_rows, key=lambda r: r["night"]["cm_per_order"])

    hourly = []
    for hour in range(24):
        part = post.loc[post["hour"].eq(hour)]
        metrics = slice_metrics(part, 0.0)
        hourly.append(
            {
                "hour": hour,
                "is_night": hour < 4,
                "orders": metrics["orders"],
                "aov": money(metrics["aov"]) if metrics["orders"] else None,
                "on_time_pct": pct(metrics["on_time_pct"]) if metrics["orders"] else None,
                "refund_rate_pct": pct(metrics["refund_rate_pct"]) if metrics["orders"] else None,
                "variable_cm_per_order": money(metrics["variable_cm_per_order"]) if metrics["orders"] else None,
                "rider_cost": money(part["rider_cost"].iloc[0]) if metrics["orders"] else money(
                    {0: 58, 1: 58, 2: 58, 3: 58, 4: 42, 5: 42, 22: 42, 23: 42}.get(hour, 34)
                ),
            }
        )
    # Spread the fixed night-store bill across night orders so the hourly
    # fully loaded margin reconciles to the official night margin.
    if night_m["orders"]:
        fixed_each = store_cost / night_m["orders"]
    else:
        fixed_each = 0.0
    for row in hourly:
        if row["is_night"] and row["variable_cm_per_order"] is not None:
            row["fully_loaded_cm_per_order"] = money(row["variable_cm_per_order"] - fixed_each)
        else:
            row["fully_loaded_cm_per_order"] = row["variable_cm_per_order"]

    weekly = []
    max_week = int(delivered["week_index"].max())
    for week in range(0, max_week + 1):
        start = WEEK_ORIGIN + pd.Timedelta(days=7 * week)
        part = delivered.loc[delivered["week_index"].eq(week)]
        night_part = part.loc[part["is_night"]]
        day_part = part.loc[~part["is_night"]]
        weekly.append(
            {
                "week_index": week + 1,
                "week_start": str(start.date()),
                "since_launch": bool(start >= LAUNCH),
                "partial": bool(start + pd.Timedelta(days=6) > clean["created_at_ist"].max()),
                "orders": int(len(part)),
                "night_orders": int(len(night_part)),
                "day_orders": int(len(day_part)),
                "night_aov": money(night_part["gmv"].mean()) if len(night_part) else None,
                "day_aov": money(day_part["gmv"].mean()) if len(day_part) else None,
                "night_variable_cm": money(night_part["variable_cm"].mean()) if len(night_part) else None,
                "day_variable_cm": money(day_part["variable_cm"].mean()) if len(day_part) else None,
            }
        )

    # Customer habit and repeat behaviour.
    post_days = int((clean["order_date"].max() - LAUNCH.normalize()).days) + 1
    pre_days = int((LAUNCH.normalize() - WEEK_ORIGIN).days)
    night_counts = night.groupby("customer_id").size()
    night_customers = night_counts.index
    repeat_customers = int((night_counts >= 2).sum())
    night_repeat_rate = 100 * rate(repeat_customers, len(night_counts))

    freq_hist = (
        night_counts.clip(upper=8).value_counts().sort_index().rename_axis("night_orders").reset_index(name="customers")
    )
    freq_hist["label"] = freq_hist["night_orders"].map(lambda n: "8+" if n == 8 else str(int(n)))

    def repeat_by_city(frame_orders):
        rows = []
        for city in CANON_CITIES:
            counts = frame_orders.loc[frame_orders["city"].eq(city)].groupby("customer_id").size()
            rows.append(
                {
                    "city": city,
                    "night_customers": int(len(counts)),
                    "repeat_customers": int((counts >= 2).sum()),
                    "repeat_rate_pct": pct(100 * rate(int((counts >= 2).sum()), len(counts))) if len(counts) else float("nan"),
                    "mean_night_orders": round(float(counts.mean()), 3) if len(counts) else None,
                }
            )
        return rows

    pre = delivered.loc[~delivered["since_launch"]]
    pre_customers = set(pre["customer_id"])
    adopted = set(night_customers)
    habit_rows = []
    for name, members in (
        ("Tried night after launch", pre_customers & adopted),
        ("Pre-launch customers with no night order", pre_customers - adopted),
    ):
        pre_counts = pre.loc[pre["customer_id"].isin(members)].groupby("customer_id").size()
        post_counts = post.loc[post["customer_id"].isin(members)].groupby("customer_id").size()
        pre_rate = pre_counts.reindex(list(members)).fillna(0) / (pre_days / 7)
        post_rate = post_counts.reindex(list(members)).fillna(0) / (post_days / 7)
        habit_rows.append(
            {
                "segment": name,
                "customers": int(len(members)),
                "pre_orders_per_week": round(float(pre_rate.mean()), 3),
                "post_orders_per_week": round(float(post_rate.mean()), 3),
            }
        )

    one_time = set(night_counts[night_counts == 1].index)
    repeaters = set(night_counts[night_counts >= 2].index)
    behaviour = []
    for name, members in (("One night order", one_time), ("Two or more night orders", repeaters)):
        subset = post.loc[post["customer_id"].isin(members)]
        behaviour.append(
            {
                "segment": name,
                "customers": int(len(members)),
                "post_launch_orders": int(len(subset)),
                "orders_per_customer": round(rate(len(subset), len(members)), 3),
                "aov": money(subset["gmv"].mean()) if len(subset) else None,
                "night_order_share_pct": pct(100 * rate(subset["is_night"].sum(), len(subset))) if len(subset) else None,
            }
        )

    # All-customer frequency since launch.
    post_counts = post.groupby("customer_id").size()
    overall_freq = (
        post_counts.clip(upper=10).value_counts().sort_index().rename_axis("orders").reset_index(name="customers")
    )
    overall_freq["label"] = overall_freq["orders"].map(lambda n: "10+" if n == 10 else str(int(n)))

    customers = customers.copy()
    customers["city"] = customers["city"].map(canon_city)
    experiment = experiment.copy()
    if experiment["customer_id"].duplicated().any():
        raise AssertionError("Duplicate experiment assignments")
    experiment = experiment.merge(customers[["customer_id", "city"]], on="customer_id", how="left", validate="one_to_one")

    orphan_orders = int((~post["customer_id"].isin(set(experiment["customer_id"]))).sum())

    night_exp = night.merge(
        experiment[["customer_id", "experiment_group", "city"]].rename(columns={"city": "home_city"}),
        on="customer_id",
        how="left",
    )
    if night_exp["experiment_group"].isna().any():
        raise AssertionError("Night orders from customers outside the assignment file")

    arrays = {}
    published_groups = {}
    for label in ("free_delivery", "control"):
        users = experiment.loc[experiment["experiment_group"].eq(label)]
        stats_g = group_experiment_stats(users, night_exp.loc[night_exp["experiment_group"].eq(label)], label)
        arrays[label] = stats_g.pop("per_user")
        published_groups[label] = stats_g

    welch = welch_ci(arrays["free_delivery"], arrays["control"])
    boot = bootstrap_lift(arrays["free_delivery"], arrays["control"])
    free_rate = published_groups["free_delivery"]["orders_per_user"]
    control_rate = published_groups["control"]["orders_per_user"]
    lift = free_rate / control_rate - 1

    conv_counts = np.array([
        published_groups["free_delivery"]["buyers"],
        published_groups["control"]["buyers"],
    ])
    conv_nobs = np.array([
        published_groups["free_delivery"]["assigned_users"],
        published_groups["control"]["assigned_users"],
    ])
    z_stat, z_p = proportions_ztest(conv_counts, conv_nobs, alternative="two-sided")
    mw = stats.mannwhitneyu(arrays["free_delivery"], arrays["control"], alternative="two-sided")

    # Weekly novelty on the post-launch week index.
    weekly_exp = []
    post_dates = pd.date_range(LAUNCH.normalize(), clean["order_date"].max(), freq="D")
    n_launch_weeks = int(((post_dates.max() - LAUNCH.normalize()).days) // 7) + 1
    for w in range(n_launch_weeks):
        start = LAUNCH.normalize() + pd.Timedelta(days=7 * w)
        end = start + pd.Timedelta(days=7)
        part = night_exp.loc[(night_exp["created_at_ist"] >= start) & (night_exp["created_at_ist"] < end)]
        row = {"week_index": w + 1, "week_start": str(start.date()), "partial": bool(end > clean["created_at_ist"].max() + pd.Timedelta(seconds=1))}
        for label, key in (("free_delivery", "free"), ("control", "control")):
            n_users = published_groups[label]["assigned_users"]
            n_orders = int((part["experiment_group"] == label).sum())
            row[f"{key}_orders"] = n_orders
            row[f"{key}_per_user"] = round(n_orders / n_users, 5)
        if row["control_per_user"]:
            row["lift_pct"] = pct(100 * (row["free_per_user"] / row["control_per_user"] - 1))
        else:
            row["lift_pct"] = None
        weekly_exp.append(row)

    # City balance and exploratory city lift.
    balance = []
    city_lift = []
    for city in CANON_CITIES:
        sub = experiment.loc[experiment["city"].eq(city)]
        balance.append(
            {
                "city": city,
                "free_delivery": int((sub["experiment_group"] == "free_delivery").sum()),
                "control": int((sub["experiment_group"] == "control").sum()),
            }
        )
        city_arrays = {}
        city_pub = {}
        for label in ("free_delivery", "control"):
            users = sub.loc[sub["experiment_group"].eq(label)]
            stats_g = group_experiment_stats(
                users,
                night_exp.loc[night_exp["experiment_group"].eq(label) & night_exp["home_city"].eq(city)],
                label,
            )
            city_arrays[label] = stats_g.pop("per_user")
            city_pub[label] = stats_g
        city_welch = welch_ci(city_arrays["free_delivery"], city_arrays["control"])
        city_lift.append(
            {
                "city": city,
                "free_per_user": round(city_pub["free_delivery"]["orders_per_user"], 4),
                "control_per_user": round(city_pub["control"]["orders_per_user"], 4),
                "lift_pct": pct(100 * (city_pub["free_delivery"]["orders_per_user"] / city_pub["control"]["orders_per_user"] - 1)),
                "p_value": city_welch["p"],
                "buyers_free": city_pub["free_delivery"]["buyers"],
                "buyers_control": city_pub["control"]["buyers"],
            }
        )

    contingency = pd.crosstab(experiment["city"], experiment["experiment_group"])
    chi2, chi_p, chi_df, _ = stats.chi2_contingency(contingency)

    # Daypart order rates as a check that the waiver is a night effect.
    all_post = post.merge(experiment[["customer_id", "experiment_group"]], on="customer_id", how="left")
    day_exp_rows = []
    for daypart, frame in (("night", all_post.loc[all_post["is_night"]]), ("day", all_post.loc[~all_post["is_night"]])):
        for label in ("free_delivery", "control"):
            users = experiment.loc[experiment["experiment_group"].eq(label)]
            stats_g = group_experiment_stats(users, frame.loc[frame["experiment_group"].eq(label)], label)
            stats_g.pop("per_user")
            stats_g["daypart"] = daypart
            day_exp_rows.append(stats_g)

    for label in published_groups:
        published_groups[label] = {
            **published_groups[label],
            "orders_per_user": round(published_groups[label]["orders_per_user"], 4),
            "conversion_pct": pct(published_groups[label]["conversion_pct"]),
            "frequency_among_buyers": round(published_groups[label]["frequency_among_buyers"], 3),
            "aov": money(published_groups[label]["aov"]),
            "mean_delivery_fee": money(published_groups[label]["mean_delivery_fee"]),
            "zero_fee_share_pct": pct(published_groups[label]["zero_fee_share_pct"]),
            "variable_cm_per_order": money(published_groups[label]["variable_cm_per_order"]),
            "total_variable_cm": money(published_groups[label]["total_variable_cm"]),
            "net_gmv": money(published_groups[label]["net_gmv"]),
        }

    experiment_payload = {
        "primary_metric": "Delivered night orders since launch per assigned customer",
        "groups": published_groups,
        "absolute_difference": round(welch["diff"], 4),
        "difference_ci95": [round(welch["ci95"][0], 4), round(welch["ci95"][1], 4)],
        "bootstrap_difference_ci95": [round(boot["diff_ci95"][0], 4), round(boot["diff_ci95"][1], 4)],
        "lift_pct": pct(100 * lift),
        "lift_ci95_pct": [pct(100 * boot["lift_ci95"][0]), pct(100 * boot["lift_ci95"][1])],
        "welch_t": round(welch["t"], 3),
        "welch_df": round(welch["df"], 1),
        "welch_p": welch["p"],
        "conversion_z": round(float(z_stat), 3),
        "conversion_p": float(z_p),
        "mannwhitney_u": float(mw.statistic),
        "mannwhitney_p": float(mw.pvalue),
        "bootstrap_draws": boot["draws"],
        "weekly": weekly_exp,
        "by_city": city_lift,
        "balance_by_city": balance,
        "city_balance_chi2": round(float(chi2), 3),
        "city_balance_df": int(chi_df),
        "city_balance_p": float(chi_p),
        "daypart_check": [
            {
                "daypart": row["daypart"],
                "group": row["group"],
                "orders_per_user": round(row["orders_per_user"], 4),
                "conversion_pct": pct(row["conversion_pct"]),
                "aov": money(row["aov"]),
                "mean_delivery_fee": money(row["mean_delivery_fee"]),
                "zero_fee_share_pct": pct(row["zero_fee_share_pct"]),
                "variable_cm_per_order": money(row["variable_cm_per_order"]),
                "total_variable_cm": money(row["total_variable_cm"]),
            }
            for row in day_exp_rows
        ],
        "orphan_post_launch_orders": orphan_orders,
        "incremental_night_orders": round(welch["diff"] * published_groups["free_delivery"]["assigned_users"], 1),
        "incremental_variable_cm": money(
            published_groups["free_delivery"]["total_variable_cm"] - (
                published_groups["control"]["total_variable_cm"]
                * published_groups["free_delivery"]["assigned_users"]
                / published_groups["control"]["assigned_users"]
            )
        ),
    }

    # Fix incremental CM using full precision before rounding. Recompute here.
    free_users = experiment.loc[experiment["experiment_group"].eq("free_delivery")]
    control_users = experiment.loc[experiment["experiment_group"].eq("control")]
    free_cm = float(night_exp.loc[night_exp["experiment_group"].eq("free_delivery"), "variable_cm"].sum())
    control_cm = float(night_exp.loc[night_exp["experiment_group"].eq("control"), "variable_cm"].sum())
    scaled_control_cm = control_cm * (len(free_users) / len(control_users))
    experiment_payload["incremental_variable_cm"] = money(free_cm - scaled_control_cm)
    experiment_payload["incremental_night_orders"] = round(
        (free_rate - control_rate) * len(free_users), 1
    )

    payload = {
        "window": {
            "min_timestamp_ist": quality["min_timestamp_ist"],
            "max_timestamp_ist": quality["max_timestamp_ist"],
            "launch": "2026-09-28 00:00:00 IST",
            "pre_days": pre_days,
            "post_days": post_days,
            "nights": grid_info["nights"],
            "first_night": grid_info["first_night"],
            "last_night": grid_info["last_night"],
        },
        "all_time": publish_slice(all_time),
        "post": publish_slice(post_all),
        "night": publish_slice(night_m),
        "day": publish_slice(day_m),
        "cities": city_rows_sorted,
        "worst_night_city": worst["city"],
        "hourly": hourly,
        "weekly": weekly,
        "customers": {
            "night_customers": int(len(night_counts)),
            "night_repeat_customers": repeat_customers,
            "night_repeat_rate_pct": pct(night_repeat_rate),
            "frequency": freq_hist.to_dict(orient="records"),
            "post_frequency": overall_freq.to_dict(orient="records"),
            "by_city": repeat_by_city(night),
            "behaviour": behaviour,
            "habit": habit_rows,
            "habit_note": (
                "Restricted to customers with at least one delivered order before launch. "
                "Night adoption is chosen by the customer, so the gap is descriptive rather than a causal estimate of the night launch."
            ),
        },
        "store_cost": {
            "night_enabled_stores": grid_info["night_enabled_stores"],
            "nights": grid_info["nights"],
            "store_nights": grid_info["store_nights"],
            "empty_store_nights": grid_info["empty_store_nights"],
            "night_store_cost_total": grid_info["night_store_cost_total"],
            "non_enabled_store_night_orders": grid_info["non_enabled_store_night_orders"],
            "fixed_cost_per_night_order": money(fixed_each),
        },
        "experiment": experiment_payload,
        "dimensions": {
            "customers": int(len(customers)),
            "stores": int(len(stores)),
            "night_enabled_stores": int(stores["night_enabled"].sum()),
            "riders": None,
        },
    }
    return payload, {
        "delivered": delivered,
        "post": post,
        "night": night,
        "day": day,
        "grid": grid,
        "experiment": experiment,
        "night_exp": night_exp,
    }


def sql_script(orders_csv: str, stores_csv: str, experiment_csv: str) -> str:
    return f"""
PRAGMA threads=1;

CREATE OR REPLACE TABLE raw_orders AS
SELECT row_number() OVER () AS file_row, *
FROM read_csv('{orders_csv}', header=true, all_varchar=true);

CREATE OR REPLACE TABLE stores AS
SELECT store_id, city, night_enabled = 'True' AS night_enabled
FROM read_csv('{stores_csv}', header=true, all_varchar=true);

CREATE OR REPLACE TABLE experiment AS
SELECT * FROM read_csv('{experiment_csv}', header=true, all_varchar=true);

CREATE OR REPLACE TABLE orders_typed AS
SELECT
    file_row,
    order_id,
    customer_id,
    store_id,
    rider_id,
    city AS city_raw,
    CASE lower(trim(city))
        WHEN 'bengaluru' THEN 'Bengaluru'
        WHEN 'bangalore' THEN 'Bengaluru'
        WHEN 'blr' THEN 'Bengaluru'
        WHEN 'mumbai' THEN 'Mumbai'
        WHEN 'bombay' THEN 'Mumbai'
        WHEN 'gurugram' THEN 'Gurugram'
        WHEN 'gurgaon' THEN 'Gurugram'
        WHEN 'hyderabad' THEN 'Hyderabad'
        WHEN 'hyd' THEN 'Hyderabad'
        ELSE city
    END AS city,
    created_at,
    CASE
        WHEN right(created_at, 1) = 'Z'
            THEN timezone('Asia/Kolkata', strptime(created_at, '%Y-%m-%dT%H:%M:%SZ') AT TIME ZONE 'UTC')
        ELSE strptime(created_at, '%Y-%m-%d %H:%M:%S')
    END AS created_at_ist,
    source_system,
    status,
    CAST(gmv AS DOUBLE) AS gmv,
    CAST(discount AS DOUBLE) AS discount,
    CAST(delivery_fee AS DOUBLE) AS delivery_fee,
    promo_code,
    CAST(promised_minutes AS DOUBLE) AS promised_minutes,
    CAST(NULLIF(delivered_minutes, '') AS DOUBLE) AS delivered_minutes,
    is_test = 'True' AS is_test,
    right(created_at, 1) = 'Z' AS is_utc
FROM raw_orders;

CREATE OR REPLACE TABLE deduped AS
SELECT * EXCLUDE (rn)
FROM (
    SELECT *,
        row_number() OVER (
            PARTITION BY order_id
            ORDER BY
                CASE WHEN city_raw IN ('Bengaluru', 'Mumbai', 'Gurugram', 'Hyderabad') THEN 0 ELSE 1 END,
                CASE WHEN source_system = 'app' THEN 0 ELSE 1 END,
                file_row
        ) AS rn
    FROM orders_typed
)
WHERE rn = 1;

CREATE OR REPLACE TABLE clean AS
SELECT d.* REPLACE (s.city AS city), s.night_enabled
FROM deduped d
JOIN stores s USING (store_id)
WHERE NOT d.is_test;

CREATE OR REPLACE TABLE delivered AS
SELECT
    p.*,
    COALESCE(r.refund_gmv, 0) AS refund_gmv,
    (p.gmv - p.discount + COALESCE(r.refund_gmv, 0)) AS goods_base,
    0.22 * (p.gmv - p.discount + COALESCE(r.refund_gmv, 0)) + p.delivery_fee AS net_revenue,
    CASE
        WHEN hour(p.created_at_ist) IN (0, 1, 2, 3) THEN 58
        WHEN hour(p.created_at_ist) IN (4, 5, 22, 23) THEN 42
        ELSE 34
    END AS rider_cost
FROM clean p
LEFT JOIN (
    SELECT regexp_replace(order_id, '-R$', '') AS order_id, gmv AS refund_gmv
    FROM clean
    WHERE status = 'REFUNDED'
) r USING (order_id)
WHERE p.status = 'DELIVERED';

CREATE OR REPLACE TABLE delivered_econ AS
SELECT
    *,
    net_revenue - rider_cost - 7 AS variable_cm,
    gmv + refund_gmv AS net_gmv,
    hour(created_at_ist) < 4 AS is_night,
    created_at_ist >= TIMESTAMP '2026-09-28 00:00:00' AS since_launch,
    delivered_minutes <= promised_minutes AS on_time
FROM delivered;

CREATE OR REPLACE TABLE night_dates AS
SELECT unnest(generate_series(
    DATE '2026-09-28',
    (SELECT max(CAST(created_at_ist AS DATE)) FROM clean),
    INTERVAL 1 DAY
)) AS order_date;

CREATE OR REPLACE TABLE store_nights AS
SELECT s.store_id, s.city, d.order_date, 2300.0 AS store_cost
FROM stores s
CROSS JOIN night_dates d
WHERE s.night_enabled;
"""


QUESTIONS = [
    (
        "q01",
        "How many delivered orders are there after cleaning (all 16 weeks)?",
        """
        SELECT count(*) AS delivered_orders
        FROM delivered_econ;
        """,
    ),
    (
        "q02",
        "What is the net GMV (GMV minus refunds) by city since launch? Rank the cities.",
        """
        SELECT city, round(sum(net_gmv), 2) AS net_gmv
        FROM delivered_econ
        WHERE since_launch
        GROUP BY city
        ORDER BY net_gmv DESC;
        """,
    ),
    (
        "q03",
        "What share of orders since launch are night orders (%)?",
        """
        SELECT round(100.0 * avg(CASE WHEN is_night THEN 1 ELSE 0 END), 2) AS night_share_pct
        FROM delivered_econ
        WHERE since_launch;
        """,
    ),
    (
        "q04",
        "What is the average order value (GMV) of night orders and of day orders since launch?",
        """
        SELECT
            round(avg(CASE WHEN is_night THEN gmv END), 2) AS night_aov,
            round(avg(CASE WHEN NOT is_night THEN gmv END), 2) AS day_aov
        FROM delivered_econ
        WHERE since_launch;
        """,
    ),
    (
        "q05",
        "What is the on-time % for night and for day orders since launch?",
        """
        SELECT
            round(100.0 * avg(CASE WHEN is_night THEN CAST(on_time AS INTEGER) END), 2) AS night_ontime_pct,
            round(100.0 * avg(CASE WHEN NOT is_night THEN CAST(on_time AS INTEGER) END), 2) AS day_ontime_pct
        FROM delivered_econ
        WHERE since_launch;
        """,
    ),
    (
        "q06",
        "What is the contribution margin per order for night and for day orders since launch?",
        """
        WITH costs AS (
            SELECT
                (SELECT sum(store_cost) FROM store_nights) AS night_store_cost,
                sum(CASE WHEN is_night THEN variable_cm END) AS night_variable_cm,
                sum(CASE WHEN NOT is_night THEN variable_cm END) AS day_variable_cm,
                sum(CASE WHEN is_night THEN 1 ELSE 0 END) AS night_orders,
                sum(CASE WHEN NOT is_night THEN 1 ELSE 0 END) AS day_orders
            FROM delivered_econ
            WHERE since_launch
        )
        SELECT
            round((night_variable_cm - night_store_cost) / night_orders, 2) AS night_cm_per_order,
            round(day_variable_cm / day_orders, 2) AS day_cm_per_order
        FROM costs;
        """,
    ),
    (
        "q07",
        "Which city has the most negative contribution margin per night order?",
        """
        WITH city_cost AS (
            SELECT city, sum(store_cost) AS night_store_cost
            FROM store_nights
            GROUP BY city
        ),
        city_orders AS (
            SELECT city,
                   sum(variable_cm) AS variable_cm,
                   count(*) AS orders
            FROM delivered_econ
            WHERE since_launch AND is_night
            GROUP BY city
        )
        SELECT o.city,
               round((o.variable_cm - c.night_store_cost) / o.orders, 2) AS night_cm_per_order
        FROM city_orders o
        JOIN city_cost c USING (city)
        ORDER BY night_cm_per_order ASC
        LIMIT 1;
        """,
    ),
    (
        "q08",
        "What is the night repeat rate?",
        """
        WITH counts AS (
            SELECT customer_id, count(*) AS night_orders
            FROM delivered_econ
            WHERE since_launch AND is_night
            GROUP BY customer_id
        )
        SELECT round(100.0 * avg(CASE WHEN night_orders >= 2 THEN 1 ELSE 0 END), 2) AS night_repeat_rate_pct
        FROM counts;
        """,
    ),
    (
        "q09",
        "What is the refund rate for night and for day orders since launch?",
        """
        SELECT
            round(100.0 * abs(sum(CASE WHEN is_night THEN refund_gmv END))
                / sum(CASE WHEN is_night THEN gmv END), 2) AS night_refund_rate_pct,
            round(100.0 * abs(sum(CASE WHEN NOT is_night THEN refund_gmv END))
                / sum(CASE WHEN NOT is_night THEN gmv END), 2) AS day_refund_rate_pct
        FROM delivered_econ
        WHERE since_launch;
        """,
    ),
    (
        "q10",
        "How many duplicate order rows did you remove?",
        """
        SELECT count(*) - count(DISTINCT order_id) AS duplicate_rows_removed
        FROM raw_orders;
        """,
    ),
    (
        "q11",
        "How many raw rows have timestamps stamped in UTC?",
        """
        SELECT count(*) AS utc_rows
        FROM raw_orders
        WHERE right(created_at, 1) = 'Z';
        """,
    ),
    (
        "q12",
        "Night orders per assigned user in the free-delivery and control groups, and the % lift.",
        """
        WITH night AS (
            SELECT customer_id, count(*) AS night_orders
            FROM delivered_econ
            WHERE since_launch AND is_night
            GROUP BY customer_id
        ),
        rates AS (
            SELECT e.experiment_group,
                   count(*) AS assigned_users,
                   coalesce(sum(n.night_orders), 0) AS night_orders,
                   coalesce(sum(n.night_orders), 0) * 1.0 / count(*) AS per_user
            FROM experiment e
            LEFT JOIN night n USING (customer_id)
            GROUP BY e.experiment_group
        )
        SELECT
            max(CASE WHEN experiment_group = 'free_delivery' THEN round(per_user, 4) END) AS free_per_user,
            max(CASE WHEN experiment_group = 'control' THEN round(per_user, 4) END) AS control_per_user,
            round(100.0 * (
                max(CASE WHEN experiment_group = 'free_delivery' THEN per_user END)
                / max(CASE WHEN experiment_group = 'control' THEN per_user END) - 1
            ), 2) AS lift_pct
        FROM rates;
        """,
    ),
]


def run_sql():
    orders_csv = (RAW / "orders.csv").as_posix()
    stores_csv = (RAW / "stores.csv").as_posix()
    experiment_csv = (RAW / "experiment_assignment.csv").as_posix()
    SQL_DIR.mkdir(parents=True, exist_ok=True)
    setup = sql_script(orders_csv, stores_csv, experiment_csv)
    (SQL_DIR / "00_setup.sql").write_text(setup.strip() + "\n", encoding="utf-8")
    con = duckdb.connect()
    con.execute(setup)
    results = {}
    for qid, _title, query in QUESTIONS:
        (SQL_DIR / f"{qid}.sql").write_text(query.strip() + "\n", encoding="utf-8")
        frame = con.execute(query).fetchdf()
        results[qid] = frame
    extra = con.execute(
        """
        SELECT
            (SELECT count(*) FROM raw_orders) AS raw_rows,
            (SELECT count(*) FROM deduped) AS deduped_rows,
            (SELECT count(*) FROM deduped WHERE is_test) AS test_orders_removed,
            (SELECT count(*) FROM clean) AS clean_rows,
            (SELECT count(*) FROM clean WHERE status = 'CANCELLED') AS cancelled,
            (SELECT count(*) FROM clean WHERE status = 'REFUNDED') AS refunds,
            (SELECT count(*) FROM store_nights) AS store_nights,
            (SELECT count(*) FROM night_dates) AS nights
        """
    ).fetchdf()
    con.close()
    return results, extra


def assert_close(name, python_value, sql_value, tol=0.02):
    if abs(float(python_value) - float(sql_value)) > tol:
        raise AssertionError(f"{name} mismatch: python={python_value} sql={sql_value}")


def crosscheck(payload, sql_results, sql_extra):
    q01 = sql_results["q01"].iloc[0]
    assert_close("q01", payload["all_time"]["orders"], q01["delivered_orders"], tol=0)
    ranking = {row["city"]: row["post"]["net_gmv"] for row in payload["cities"]}
    for _, row in sql_results["q02"].iterrows():
        assert_close(f"q02 {row['city']}", ranking[row["city"]], row["net_gmv"], tol=0.05)
    q03 = sql_results["q03"].iloc[0]
    night_share = 100 * payload["night"]["orders"] / payload["post"]["orders"]
    assert_close("q03", round(night_share, 2), q03["night_share_pct"], tol=0.02)
    q04 = sql_results["q04"].iloc[0]
    assert_close("q04 night", payload["night"]["aov"], q04["night_aov"])
    assert_close("q04 day", payload["day"]["aov"], q04["day_aov"])
    q05 = sql_results["q05"].iloc[0]
    assert_close("q05 night", payload["night"]["on_time_pct"], q05["night_ontime_pct"])
    assert_close("q05 day", payload["day"]["on_time_pct"], q05["day_ontime_pct"])
    q06 = sql_results["q06"].iloc[0]
    assert_close("q06 night", payload["night"]["cm_per_order"], q06["night_cm_per_order"])
    assert_close("q06 day", payload["day"]["cm_per_order"], q06["day_cm_per_order"])
    q07 = sql_results["q07"].iloc[0]
    if q07["city"] != payload["worst_night_city"]:
        raise AssertionError(f"q07 city mismatch {q07['city']} vs {payload['worst_night_city']}")
    q08 = sql_results["q08"].iloc[0]
    assert_close("q08", payload["customers"]["night_repeat_rate_pct"], q08["night_repeat_rate_pct"])
    q09 = sql_results["q09"].iloc[0]
    assert_close("q09 night", payload["night"]["refund_rate_pct"], q09["night_refund_rate_pct"])
    assert_close("q09 day", payload["day"]["refund_rate_pct"], q09["day_refund_rate_pct"])
    q10 = sql_results["q10"].iloc[0]
    assert_close("q10", payload["quality_duplicate_rows"], q10["duplicate_rows_removed"], tol=0)
    q11 = sql_results["q11"].iloc[0]
    assert_close("q11", payload["quality_utc_rows"], q11["utc_rows"], tol=0)
    q12 = sql_results["q12"].iloc[0]
    assert_close("q12 free", payload["experiment"]["groups"]["free_delivery"]["orders_per_user"], q12["free_per_user"], tol=0.00015)
    assert_close("q12 control", payload["experiment"]["groups"]["control"]["orders_per_user"], q12["control_per_user"], tol=0.00015)
    assert_close("q12 lift", payload["experiment"]["lift_pct"], q12["lift_pct"], tol=0.02)
    assert int(sql_extra.iloc[0]["nights"]) == int(payload["window"]["nights"])
    assert int(sql_extra.iloc[0]["store_nights"]) == int(payload["store_cost"]["store_nights"])


def build_questions(payload, quality):
    night = payload["night"]
    day = payload["day"]
    exp = payload["experiment"]
    free = exp["groups"]["free_delivery"]
    control = exp["groups"]["control"]
    ranking = ", ".join(
        f"{row['city']} ₹{row['post']['net_gmv']:,.2f}" for row in payload["cities"]
    )
    p_display = exp["welch_p"]
    significant = p_display < 0.05
    queries = {qid: query.strip() for qid, _title, query in QUESTIONS}
    titles = {qid: title for qid, title, _query in QUESTIONS}

    def q(qid, answer, method, interpretation):
        return {
            "id": qid,
            "number": int(qid[1:]),
            "question": titles[qid],
            "answer": answer,
            "methodology": method,
            "sql": queries[qid],
            "interpretation": interpretation,
        }

    night_share = pct(100 * night["orders"] / payload["post"]["orders"])
    items = [
        q(
            "q01",
            f"{payload['all_time']['orders']:,}",
            "Raw orders are deduplicated on order_id, test orders are removed, timestamps are converted to IST, and only status = DELIVERED is counted. Refund rows stay out of the order count. The window is every delivered order in the file, from the first timestamp through the last.",
            "This is the cleaned base for every later rate. Cancelled orders and refund rows are real events, but they are not delivered orders.",
        ),
        q(
            "q02",
            ranking,
            "For delivered orders placed at or after 28 September 2026 00:00 IST, net GMV is the order GMV plus the linked refund GMV (refunds are stored as negative amounts). Refunds are attached by stripping the -R suffix, and the city is the corrected order city.",
            "Net GMV ranks the cities by goods sold after refunds. It is not profit: rider, packaging and night-store costs are still to come.",
        ),
        q(
            "q03",
            f"{night_share:.2f}%",
            "Night share is delivered orders with IST hour in {0, 1, 2, 3} divided by all delivered orders since launch. The 04:00 hour is day, consistent with the rider-cost table, where the ₹58 night rate applies only to hours 0–3.",
            "Night is a small slice of post-launch volume, so a fixed cost charged on every store-night has to be earned by relatively few orders.",
        ),
        q(
            "q04",
            f"Night ₹{night['aov']:,.2f}; day ₹{day['aov']:,.2f}",
            "Average order value is the arithmetic mean of GMV on delivered orders since launch, split by the night window. Refunds and discounts are not deducted here; the question asks for GMV.",
            "A higher night basket helps the goods margin, but it has to be read next to the ₹58 rider cost and the night-store fixed cost.",
        ),
        q(
            "q05",
            f"Night {night['on_time_pct']:.2f}%; day {day['on_time_pct']:.2f}%",
            "An order is on time when delivered_minutes is less than or equal to promised_minutes. The percentage is the share of delivered orders since launch in each daypart.",
            "Service reliability is part of whether the night operation is operationally under control, separate from whether it makes money.",
        ),
        q(
            "q06",
            f"Night ₹{night['cm_per_order']:,.2f}; day ₹{day['cm_per_order']:,.2f}",
            "Net revenue = 22% × (GMV − discount + refund GMV) + delivery fee. Refund GMV is negative and is linked to the parent order. Variable contribution subtracts the hour-specific rider cost and ₹7 packaging. Night contribution also subtracts ₹2,300 for every night-enabled store on every night since launch, including store-nights with zero orders. Day orders carry no night-store cost. The total is divided by delivered orders in that daypart.",
            "This is the number the CFO asked for. A positive variable margin can still become a negative fully loaded night margin once empty store-nights are included.",
        ),
        q(
            "q07",
            f"{payload['worst_night_city']} (₹{next(r['night']['cm_per_order'] for r in payload['cities'] if r['city']==payload['worst_night_city']):,.2f} per night order)",
            "The night contribution margin is rebuilt inside each city. Each city is charged ₹2,300 times its own night-enabled stores times the number of nights since launch, including nights those stores took no orders. The most negative per-order result is selected.",
            "The weakest city is the first place to consolidate night stores or raise the night basket. The ranking uses the fully loaded margin, so a city with thin night volume looks worse even if its variable margin is similar.",
        ),
        q(
            "q08",
            f"{payload['customers']['night_repeat_rate_pct']:.2f}%",
            "Among customers with at least one delivered night order since launch, the repeat rate is the share with two or more delivered night orders. Customers who never ordered at night are not in the denominator.",
            "This describes habit among people who have already tried the night service. It is not a causal estimate of the launch, because trying night is a choice.",
        ),
        q(
            "q09",
            f"Night {night['refund_rate_pct']:.2f}%; day {day['refund_rate_pct']:.2f}%",
            "Refunded GMV is the absolute value of refund amounts linked to delivered orders in that daypart since launch. The rate divides that by the GMV of those same orders. Daypart follows the original order time, not the refund timestamp.",
            "A higher night refund rate consumes goods margin as well as customer trust, and it is already inside the contribution-margin formula.",
        ),
        q(
            "q10",
            f"{quality['duplicate_rows_removed']:,}",
            "A duplicate row is an extra raw row with an order_id that already appears. Both exact copies and twins that differ only by a UTC/IST timestamp or a city alias are removed. One row is kept per order_id. The count is computed on the raw file, before test-order removal.",
            "Keeping both copies would double-count GMV, cost and the experiment numerator for those orders.",
        ),
        q(
            "q11",
            f"{quality['utc_rows']:,}",
            "A raw timestamp is stamped in UTC when it ends in Z. In this file that flag matches source_system = legacy_pos on every row. The count is taken before deduplication, so a UTC twin of an IST row is still counted.",
            "Those rows are converted to IST before night and launch are decided. Using them as naive clocks would move evening orders into the night window.",
        ),
        q(
            "q12",
            (
                f"Free delivery {free['orders_per_user']:.4f}; control {control['orders_per_user']:.4f}; "
                f"lift {exp['lift_pct']:.2f}% "
                f"(95% bootstrap CI {exp['lift_ci95_pct'][0]:.2f}% to {exp['lift_ci95_pct'][1]:.2f}%)."
            ),
            "The denominator is every assigned customer, including people who placed no night order. The numerator is delivered night orders since launch. Lift is the free-delivery mean divided by the control mean, minus one. The Welch test is on the difference in means. The interval on the lift is a 2,000-draw bootstrap percentile interval.",
            (
                "The assignment lift is statistically "
                + ("distinguishable from zero. " if significant else "not distinguishable from zero at 5%. ")
                + "A higher order count is not by itself a profit result: free delivery also removes fee revenue, and the night-store cost does not depend on which group a customer was assigned to."
            ),
        ),
    ]
    return items


def recommendation(payload):
    night = payload["night"]
    day = payload["day"]
    exp = payload["experiment"]
    worst = payload["worst_night_city"]
    variable = night["variable_cm_per_order"]
    loaded = night["cm_per_order"]
    if loaded < 0 and variable > 0:
        stance = "Fix night density before scaling free delivery"
        decision = (
            "Keep night delivery only where a store-night covers its ₹2,300 fixed cost, "
            "and do not treat the free-delivery lift as proof that night makes money."
        )
    elif loaded < 0 and variable <= 0:
        stance = "Night unit economics are negative before fixed cost"
        decision = (
            "The night shift loses money on the variable contribution itself. "
            "Repricing the rider cost, the fee, or the night basket comes before any expansion."
        )
    else:
        stance = "Night contribution is positive after fixed cost"
        decision = "Night delivery clears its fully loaded contribution margin. Growth experiments can be judged on incremental profit, not on order lift alone."
    return {
        "stance": stance,
        "decision": decision,
        "bullets": [
            f"Fully loaded night contribution is ₹{loaded:,.2f} per order, against ₹{day['cm_per_order']:,.2f} in the day.",
            f"Variable night contribution, before the store-night cost, is ₹{variable:,.2f} per order.",
            f"The weakest night city on the fully loaded margin is {worst}.",
            f"Free delivery changes night orders per assigned user by {exp['lift_pct']:.2f}% versus control.",
        ],
    }


def main():
    # Allow the public repository to keep the source dataset compressed.
    # If the raw CSVs are absent, extract the supplied competition ZIP once.
    if not (RAW / "orders.csv").exists() and (RAW / "source_data.zip").exists():
        with zipfile.ZipFile(RAW / "source_data.zip") as archive:
            raw_members = {"orders.csv", "customers.csv", "stores.csv", "riders.csv", "experiment_assignment.csv", "cost_sheet.json", "cost_rider_by_hour.csv"}
            for member in archive.namelist():
                if member in raw_members:
                    archive.extract(member, RAW)
    orders, customers, stores, riders, experiment, rider_cost, cost_sheet = load_raw()
    if abs(cost_sheet["gross_margin_on_goods"] - MARGIN) > 1e-9:
        raise AssertionError("Unexpected gross margin")
    if abs(cost_sheet["packaging_cost_per_order"] - PACKAGING) > 1e-9:
        raise AssertionError("Unexpected packaging cost")
    if abs(cost_sheet["night_store_cost_per_store_per_night_inr"] - NIGHT_STORE_COST) > 1e-9:
        raise AssertionError("Unexpected night store cost")

    delivered, cancelled, refunds, clean, quality, stores = prepare_orders(orders, rider_cost, stores)
    payload, frames = build_metrics(delivered, clean, stores, customers, experiment, quality)
    payload["dimensions"]["riders"] = int(len(riders))
    payload["dimensions"]["cancelled_orders"] = int(len(cancelled))
    payload["dimensions"]["refund_rows"] = int(len(refunds))
    payload["quality_duplicate_rows"] = quality["duplicate_rows_removed"]
    payload["quality_utc_rows"] = quality["utc_rows"]

    print("Running independent SQL cross-check...")
    sql_results, sql_extra = run_sql()
    crosscheck(payload, sql_results, sql_extra)
    print("SQL and Python agree.")

    questions = build_questions(payload, quality)
    rec = recommendation(payload)

    quality_out = {
        **quality,
        "status_after_cleaning": {
            "delivered": quality["delivered_orders"],
            "cancelled": quality["cancelled_orders"],
            "refunded": quality["refund_rows"],
        },
        "rules": [
            "One row is kept per order_id. Extra rows are duplicate records of the same order.",
            "City aliases are mapped to Bengaluru, Mumbai, Gurugram and Hyderabad, then checked against the store's city.",
            "Timestamps ending in Z are UTC and are converted to IST. Naive timestamps from the app are already IST.",
            "Orders with is_test = True are removed after deduplication.",
            "Delivered-order metrics use status = DELIVERED. Cancelled orders are excluded. Refund rows are linked by order_id and are not counted as orders.",
            "Night is 00:00–04:00 IST, implemented as hour < 4. Launch is 28 September 2026, 00:00 IST.",
        ],
    }
    # DataFrames and numpy types are already converted in quality raw_city via records.
    quality_out["raw_status"] = {k: int(v) for k, v in quality_out["raw_status"].items()}

    write_json("quality.json", quality_out)
    write_json("overview.json", {
        "window": payload["window"],
        "all_time": payload["all_time"],
        "post": payload["post"],
        "night": payload["night"],
        "day": payload["day"],
        "cities": payload["cities"],
        "worst_night_city": payload["worst_night_city"],
        "store_cost": payload["store_cost"],
        "recommendation": rec,
        "dimensions": payload["dimensions"],
        "night_share_pct": pct(100 * payload["night"]["orders"] / payload["post"]["orders"]),
        "experiment_lift_pct": payload["experiment"]["lift_pct"],
        "night_repeat_rate_pct": payload["customers"]["night_repeat_rate_pct"],
    })
    write_json("operations.json", {
        "night": payload["night"],
        "day": payload["day"],
        "hourly": payload["hourly"],
        "weekly": payload["weekly"],
        "cities": [
            {
                "city": row["city"],
                "night": row["night"],
                "day": row["day"],
            }
            for row in payload["cities"]
        ],
    })
    write_json("profitability.json", {
        "night": payload["night"],
        "day": payload["day"],
        "cities": payload["cities"],
        "worst_night_city": payload["worst_night_city"],
        "hourly": payload["hourly"],
        "store_cost": payload["store_cost"],
        "formula": "0.22 × (GMV − discount + refund GMV) + delivery fee − rider cost − ₹7 packaging − allocated night-store cost",
    })
    write_json("customers.json", payload["customers"])
    experiment_out = payload["experiment"]
    write_json("experiment.json", experiment_out)
    write_json("questions.json", {"questions": questions})
    write_json("meta.json", {
        "project": "ZIPPTO NIGHT OWL",
        "generated_from": "orders.csv, customers.csv, stores.csv, riders.csv, experiment_assignment.csv, cost_sheet.json, cost_rider_by_hour.csv",
        "sql_crosscheck": "passed",
        "launch": "2026-09-28T00:00:00+05:30",
        "night": "[00:00, 04:00) IST",
    })

    PROCESSED.mkdir(parents=True, exist_ok=True)
    sample_cols = [
        "order_id", "customer_id", "store_id", "city", "city_raw", "created_at", "created_at_ist",
        "status", "gmv", "discount", "delivery_fee", "refund_gmv", "hour", "is_night", "variable_cm",
    ]
    frames["delivered"][sample_cols].head(25).to_csv(PROCESSED / "sample_cleaned_orders.csv", index=False)

    print("--- 12 ANSWERS ---")
    for item in questions:
        print(f"{item['number']}. {item['answer']}")
    print("Worst city:", payload["worst_night_city"])
    print("Recommendation:", rec["stance"])
    print("Nights:", payload["window"]["nights"], "empty store-nights:", payload["store_cost"]["empty_store_nights"])


if __name__ == "__main__":
    main()
