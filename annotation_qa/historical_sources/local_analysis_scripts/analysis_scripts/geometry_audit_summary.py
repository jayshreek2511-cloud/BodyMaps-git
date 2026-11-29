import pandas as pd

base = r"D:\PanTS_data"

files = {
    "ABC grid audit": base + r"\dart_abc_grid_audit\dart_abc_grid_audit_all_pairs.csv",
    "Rejected geometry audit": base + r"\dart_candidate_full_2068_v1\analysis\rejected_geometry_audit.csv",
}

for name, path in files.items():
    d = pd.read_csv(path)
    print("\n" + "=" * 70)
    print(name, "- rows:", len(d))

    if "audit_status" in d.columns:
        print("\nAudit status:")
        print(d["audit_status"].value_counts(dropna=False).to_string())

    if "mismatch_type" in d.columns:
        print("\nMismatch type:")
        print(d["mismatch_type"].value_counts(dropna=False).to_string())

    for organ in ["colon", "stomach", "lung_left", "combined"]:
        status = organ + "_status"
        affine = organ + "_affine_matches_combined"
        shape = organ + "_shape_matches_combined"

        if status in d.columns:
            print(f"\n{organ} status:")
            print(d[status].value_counts(dropna=False).to_string())

        if affine in d.columns:
            print(f"\n{organ} affine matches combined:")
            print(d[affine].value_counts(dropna=False).to_string())

        if shape in d.columns:
            print(f"\n{organ} shape matches combined:")
            print(d[shape].value_counts(dropna=False).to_string())
