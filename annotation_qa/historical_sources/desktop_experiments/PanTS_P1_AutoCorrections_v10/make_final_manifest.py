import csv,hashlib,pathlib
root=pathlib.Path(r'D:\PanTS_P1_AutoCorrections_v10'); out=root/'v10_output_manifest_final.csv'
files=sorted(p for p in root.rglob('*') if p.is_file() and p not in {out,root/'v10_output_manifest.csv'})
with out.open('x',encoding='utf-8',newline='') as f:
 w=csv.DictWriter(f,fieldnames=['relative_path','bytes','sha256']);w.writeheader()
 for p in files:
  h=hashlib.sha256()
  with p.open('rb') as src:
   for b in iter(lambda:src.read(1024*1024),b''):h.update(b)
  w.writerow({'relative_path':str(p.relative_to(root)),'bytes':p.stat().st_size,'sha256':h.hexdigest()})
print('manifest rows',len(files))
