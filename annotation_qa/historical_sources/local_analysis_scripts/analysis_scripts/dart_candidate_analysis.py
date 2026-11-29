import os, sys, numpy as np, pandas as pd
from scipy import stats
O = r"D:\PanTS_data\dart_candidate_full_2068_v1"
OUT = O + r"\analysis"
os.makedirs(OUT, exist_ok=True)
m = pd.read_csv(O + r"\metrics.csv")
print("metrics columns:", list(m.columns))
def col(df, *names):
    low = {x.lower(): x for x in df.columns}
    for n in names:
        if n.lower() in low: return low[n.lower()]
    return None
K = dict(case=col(m,"case_id","case"), organ=col(m,"organ"), status=col(m,"status"),
         dr=col(m,"dice_raw","dice_a"), dc=col(m,"dice_clean","dice_b","dice_post"),
         vr=col(m,"volume_ratio_raw"), ncr=col(m,"n_components_raw"), ncc=col(m,"n_components_clean"),
         vox=col(m,"voxels_removed"), vvm=col(m,"voxel_volume_ml"), rml=col(m,"raw_ml"), cml=col(m,"clean_ml"),
         lml=col(m,"label_ml"))
miss = [k for k in ("case","organ","status","dr","dc") if K[k] is None]
if miss: sys.exit("MISSING REQUIRED COLUMNS: %s -- paste the column list above" % miss)
m = m.rename(columns={K["case"]:"case_id", K["organ"]:"organ", K["status"]:"status", K["dr"]:"dice_raw", K["dc"]:"dice_clean"})
for k,n in [("vr","vol_ratio"),("ncr","ncomp_raw"),("ncc","ncomp_clean"),("vox","vox_removed"),("vvm","vox_ml"),("rml","raw_ml"),("cml","clean_ml"),("lml","label_ml")]:
    if K[k]: m = m.rename(columns={K[k]:n})
f = pd.read_csv(r"D:\PanTS_data\features_all.csv", usecols=["case_id","organ","spacing_z","technical_error"])
s = pd.read_csv(r"D:\PanTS_data\scored_all.csv", usecols=["case_id","organ","stage0_status"])
m = m.merge(f, on=["case_id","organ"], how="left").merge(s, on=["case_id","organ"], how="left")
print("rows", len(m), "| rows without features match:", int(m.spacing_z.isna().sum()))
def reason(r):
    if r.stage0_status == "suspicious": return "suspicious"
    t = str(r.technical_error)
    for k in ("too_many_components","volume_below","volume_above"):
        if k in t: return "range:" + k
    return "other"
m["reason"] = m.apply(reason, axis=1)
m["thick"] = pd.cut(m.spacing_z.astype(float), [0,1,3,1e9], labels=["<=1mm","1-3mm",">3mm"])
lines = []
def P(*a):
    t = " ".join(str(x) for x in a); print(t); lines.append(t)
P("== 1. status counts (expect total 2068)")
P(pd.crosstab(m.organ, m.status, margins=True).to_string())
ok = m[m.status == "ok"].copy()
for c in ("dice_raw","dice_clean"): ok[c] = pd.to_numeric(ok[c], errors="coerce")
P("\n== 2. DART-Seg vs label agreement, status ok (Dice is agreement with the label, not correctness)")
def q(x): return pd.Series({"n":len(x),"median":x.median(),"q25":x.quantile(.25),"q75":x.quantile(.75),"share<0.5":(x<0.5).mean()})
P(ok.groupby(["organ","reason"]).dice_raw.apply(q).unstack().round(3).to_string())
P(ok.groupby(["organ","thick"], observed=True).dice_raw.apply(q).unstack().round(3).to_string())
if "vol_ratio" in ok: P("median volume ratio (pred/label) by organ x reason:\n" + ok.groupby(["organ","reason"]).vol_ratio.median().round(2).to_string())
P("\n== 3. A (raw) vs B (cleaned): tolerance 0.001")
def holm(p):
    p = np.asarray(p, float); o = np.argsort(p); a = np.empty(len(p)); run = 0
    for r,i in enumerate(o): run = max(run, (len(p)-r)*p[i]); a[i] = min(1, run)
    return a
rng = np.random.default_rng(42); rows = []
for org, g in ok.groupby("organ"):
    d = (g.dice_clean - g.dice_raw).dropna().values
    boots = [np.median(rng.choice(d, len(d))) for _ in range(1000)]
    nz = d[d != 0]
    try: p = stats.wilcoxon(nz).pvalue
    except Exception: p = np.nan
    rows.append(dict(organ=org, n=len(d), improved=int((d>0.001).sum()), unchanged=int((abs(d)<=0.001).sum()), worsened=int((d<-0.001).sum()),
                     median=np.median(d), ci_lo=np.percentile(boots,2.5), ci_hi=np.percentile(boots,97.5), wilcoxon_p=p))
r = pd.DataFrame(rows); r["holm_p"] = holm(r.wilcoxon_p.fillna(1)); P(r.round(5).to_string(index=False))
if "vox_ml" in ok and "vox_removed" in ok:
    ok["removed_ml"] = ok.vox_removed.astype(float) * ok.vox_ml.astype(float)
    P("\nlargest single removal (mL):\n" + ok.nlargest(5, "removed_ml")[["case_id","organ","removed_ml","dice_raw","dice_clean"]].to_string(index=False))
    ok["vbin"] = pd.qcut(ok.vox_ml.astype(float), 3, duplicates="drop")
    ok["dd"] = ok.dice_clean - ok.dice_raw
    P("\nchange by voxel volume (mL) tertile:\n" + ok.groupby(["organ","vbin"], observed=True).dd.agg(["count","median","mean"]).round(5).to_string())
P("\n== 4. lowest 30 agreement per organ (to inspect by eye, blind to reason if possible)")
cols = [c for c in ["case_id","organ","reason","spacing_z","dice_raw","vol_ratio","label_ml","raw_ml"] if c in ok]
low = ok.sort_values("dice_raw").groupby("organ").head(30)[cols]
low.to_csv(OUT + r"\lowest30_per_organ.csv", index=False); P(low.to_string(index=False))
P("\n== 5. non-ok rows by organ and reason")
P(pd.crosstab([m.organ, m.status], m.reason).to_string())
m.to_csv(OUT + r"\metrics_merged.csv", index=False)
open(OUT + r"\analysis_report.txt", "w", encoding="utf-8").write("\n".join(lines))
print("\nsaved to", OUT)
