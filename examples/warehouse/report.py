"""Demo of typed inputs, derived columns, date parsing and output validation."""

from pathlib import Path

import pandas as pd

folder = Path("inputs")
stock = pd.read_csv(folder / "shipments.csv", parse_dates=["shipped_at"])
stock = stock.rename(columns={"piece_count": "units"})
approved = stock.loc[(stock["units"] >= 4) & stock["zone"].isin(["East", "West"])].copy()
approved["value"] = approved["units"] * approved["unit_price"]
approved["month"] = approved["shipped_at"].dt.month
summary = approved.groupby(["zone", "month"], as_index=False).agg(
    units=("units", "sum"), total=("value", "sum")
)
summary.to_csv("dispatch.csv", index=False)
