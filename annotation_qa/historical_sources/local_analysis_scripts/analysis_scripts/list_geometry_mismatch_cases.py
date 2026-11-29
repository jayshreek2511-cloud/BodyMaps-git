import pandas as pd

p = r"D:\PanTS_data\dart_candidate_full_2068_v1\analysis\rejected_geometry_audit.csv"
d = pd.read_csv(p)

cols = [
    "case_id",
    "colon_affine_diff_from_combined",
    "colon_affine_matches_combined",
    "stomach_affine_diff_from_combined",
    "stomach_affine_matches_combined",
    "lung_left_affine_diff_from_combined",
    "lung_left_affine_matches_combined",
]

for c in ["colon", "stomach", "lung_left"]:
    d[c + "_mismatch"] = d[c + "_affine_matches_combined"] == False

print("Mismatch combinations:")
print(d.groupby(["colon_mismatch", "stomach_mismatch", "lung_left_mismatch"]).size().to_string())

print("\nCases with any affine mismatch:")
print(d.loc[
    d[["colon_mismatch", "stomach_mismatch", "lung_left_mismatch"]].any(axis=1),
    cols
].to_string(index=False))
