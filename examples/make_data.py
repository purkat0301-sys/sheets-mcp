"""Regenerate the synthetic example data (fixed seed)."""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

import openpyxl

here = Path(__file__).parent / "data"
here.mkdir(exist_ok=True)
rng = random.Random(3)
products = [("MUG-BLK", "Black mug", "Kitchen", 12.5, "S1"), ("MUG-WHT", "White mug", "Kitchen", 11.0, "S1"),
            ("TEE-M", "T-shirt M", "Apparel", 19.9, "S2"), ("CAP-01", "Cap", "Apparel", 15.0, "S2"),
            ("BAG-TOTE", "Tote bag", "Bags", 9.5, "S3")]
countries = ["DE", "FR", "KZ", "US", "PL"]
with open(here / "orders.csv", "w", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["Order ID", "Order Date", "SKU", "Qty", "Unit Price", "Country"])
    for i in range(1, 241):
        sku, _, _, price, _ = rng.choice(products)
        w.writerow([f"A{1000 + i}", (date(2026, 9, 1) + timedelta(days=rng.randrange(90))).isoformat(), sku,
                    rng.randint(1, 4), f"{price:.2f}", rng.choice(countries)])
wb = openpyxl.Workbook()
ws = wb.active
ws.title = "Products"
ws.append(["SKU", "Name", "Category", "List Price", "Supplier"])
for p in products:
    ws.append(list(p))
ws2 = wb.create_sheet("Suppliers")
ws2.append(["Supplier", "Company", "Lead time (days)"])
for row in [("S1", "Ceramics Co", 21), ("S2", "Textile Works", 14), ("S3", "Bag Factory", 10)]:
    ws2.append(list(row))
wb.save(here / "catalog.xlsx")
print("ok")
