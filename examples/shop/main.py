"""A missing two-table dataset. Run from this folder with FrameSprout."""

import pandas as pd

users = pd.read_csv("users.csv")
orders = pd.read_csv("orders.csv")

orders = orders[orders["amount"] > 100]
result = users.merge(orders, on="user_id")
print(result.groupby("city")["amount"].sum())
