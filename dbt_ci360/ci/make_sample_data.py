"""
Generate a small synthetic dataset with the same files and columns as the H&M CSVs,
so CI can run `dbt build` without the 3.5 GB source data (which is not in the repo).

The values are random but deterministic (fixed seed), and include the edge cases the
models handle: customers who never buy, blank / "NULL" / decimal ages, blank and
"NULL" postal codes, products with no description, exact duplicate transactions and
customers at each segment boundary.

    python ci/make_sample_data.py          # writes ci/sample_data/*.csv
"""
import csv
import hashlib
import os
import random
from datetime import date, timedelta

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample_data")
START, END = date(2018, 9, 20), date(2020, 9, 22)
rng = random.Random(360)


def hexid(prefix, i):
    return hashlib.sha256(f"{prefix}-{i}".encode()).hexdigest()


def write(name, header, rows):
    with open(os.path.join(OUT, name), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


os.makedirs(OUT, exist_ok=True)

# ---- articles (same 25 columns as articles.csv) ----
ART_HEADER = ["article_id", "product_code", "prod_name", "product_type_no", "product_type_name",
              "product_group_name", "graphical_appearance_no", "graphical_appearance_name",
              "colour_group_code", "colour_group_name", "perceived_colour_value_id",
              "perceived_colour_value_name", "perceived_colour_master_id",
              "perceived_colour_master_name", "department_no", "department_name", "index_code",
              "index_name", "index_group_no", "index_group_name", "section_no", "section_name",
              "garment_group_no", "garment_group_name", "detail_desc"]
TYPES = [("Vest top", "Garment Upper body"), ("Trousers", "Garment Lower body"),
         ("Dress", "Garment Full body"), ("Socks", "Socks & Tights"), ("Bag", "Accessories")]
articles = []
for i in range(60):
    code = 100000 + i * 37
    aid = f"0{code:06d}{i % 3 + 1:03d}"
    ptype, group = TYPES[i % len(TYPES)]
    desc = "" if i % 15 == 0 else f"Sample {ptype.lower()} number {i}."
    articles.append([aid, f"0{code:06d}", f"Sample item {i}", 250 + i % 5, ptype, group,
                     1010016, "Solid", "09", "Black", 4, "Dark", 5, "Black", 1676, "Basics",
                     "A", "Ladieswear", 1, "Ladieswear", 16, "Everyday", 1002, "Jersey", desc])
write("articles.csv", ART_HEADER, articles)
article_ids = [a[0] for a in articles]

# ---- customers (same 7 columns as customers.csv) ----
customers = []
for i in range(300):
    age = rng.choice(["", "NULL", "abc", "23.0"]) if i % 25 == 0 else str(rng.randint(16, 99))
    postal = rng.choice(["", "NULL"]) if i % 40 == 0 else hexid("postal", i % 50)
    customers.append([hexid("customer", i), "", "", "ACTIVE", "NONE", age, postal])
write("customers.csv", ["customer_id", "FN", "Active", "club_member_status",
                        "fashion_news_frequency", "age", "postal_code"], customers)

# ---- transactions (same 5 columns as transactions.csv), sorted by date ----
tx = []
buyers = [c[0] for c in customers[:285]]          # customers 285-291: boundary cases; 292-299 never buy
span = (END - START).days
for cid in buyers:
    for _ in range(rng.randint(1, 12)):
        d = START + timedelta(days=rng.randint(0, span))
        tx.append([d, cid, rng.choice(article_ids), round(rng.uniform(0.005, 0.12), 6), rng.choice([1, 2])])
# Customers whose only purchases fall exactly on a segment boundary (days before END),
# each with enough spend (20 x 0.1 = 2.0) to qualify for the value-based segments.
for i, days in enumerate([29, 30, 31, 90, 91, 180, 181]):
    cid = customers[285 + i][0]
    for _ in range(20):
        tx.append([END - timedelta(days=days), cid, rng.choice(article_ids), 0.1, 2])
tx.append([END, buyers[-1], article_ids[0], 0.05, 1])   # makes END the dataset's last date
tx += tx[:10]                                          # exact duplicates (units sold), kept
tx.sort(key=lambda r: r[0])
write("transactions.csv", ["t_dat", "customer_id", "article_id", "price", "sales_channel_id"],
      [[r[0].isoformat(), *r[1:]] for r in tx])

print(f"wrote {len(articles)} articles, {len(customers)} customers, {len(tx)} transactions to {OUT}")
