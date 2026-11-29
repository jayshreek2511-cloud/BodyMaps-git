import pandas as pd

for p in [
    r"D:\PanTS_data\features_all.csv",
    r"D:\PanTS_data\scored_all.csv",
    r"D:\PanTS_data\dart_candidate_full_2068_v1\analysis\metrics_merged.csv",
    r"D:\PanTS_data\dart_candidate_full_2068_v1\ct\ct_stream_all.csv"
]:
    d = pd.read_csv(p, nrows=2)
    print("\nFILE:", p)
    print("COLUMNS:", d.columns.tolist())
