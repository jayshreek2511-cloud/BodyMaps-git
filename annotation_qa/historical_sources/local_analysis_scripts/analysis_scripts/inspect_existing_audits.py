import os
import pandas as pd

files = [
    r"D:\PanTS_data\dart_abc_grid_audit\dart_abc_grid_audit.csv",
    r"D:\PanTS_data\dart_abc_grid_audit\dart_abc_grid_audit_all_pairs.csv",
    r"D:\PanTS_data\dart_candidate_full_2068_v1\analysis\rejected_geometry_audit.csv",
    r"D:\PanTS_data\dart_candidate_full_2068_v1\analysis\metrics_merged.csv",
]

for p in files:
    print("\n" + "=" * 80)
    print("FILE:", p)

    if not os.path.exists(p):
        print("NOT FOUND")
        continue

    d = pd.read_csv(p)
    print("ROWS:", len(d))
    print("COLUMNS:", d.columns.tolist())

    for c in ["status", "geometry_status", "pattern", "organ", "reason"]:
        if c in d.columns:
            print(f"\n{c} counts:")
            print(d[c].value_counts(dropna=False).head(15).to_string())

    print("\nSAMPLE:")
    print(d.head(3).to_string(index=False))
