import csv,json,hashlib,pathlib
root=pathlib.Path(r'D:\PanTS_P1_AutoCorrections_v10'); prov=root/'model_provenance.json'; data=json.loads(prov.read_text(encoding='utf-8'))

def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
cfg=pathlib.Path(r'D:\PanTS_data\dart_seg\config.json')
data['dart']['config_exists']=cfg.is_file(); data['dart']['config_sha256']=sha(cfg) if cfg.is_file() else None; data['dart']['config_json']=json.loads(cfg.read_text(encoding='utf-8')) if cfg.is_file() else None
prov.write_text(json.dumps(data,indent=2),encoding='utf-8')
# Phase-4 source snapshot covers the three-pair CT/annotation/combined/reference/raw/clean inputs.
out=root/'pilot_source_hashes.json'
if out.exists():raise SystemExit('Refuse overwrite '+str(out))
src=pathlib.Path(r'D:\PanTS_P1_AutoCorrections_v8\source_hashes_before.json'); out.write_bytes(src.read_bytes())
# V10 inventory excludes itself by design and lists exact relative paths, sizes and hashes of every other deliverable.
manifest=root/'v10_output_manifest.csv'
if manifest.exists():raise SystemExit('Refuse overwrite '+str(manifest))
files=sorted(p for p in root.rglob('*') if p.is_file() and p!=manifest)
with manifest.open('x',encoding='utf-8',newline='') as f:
 w=csv.DictWriter(f,fieldnames=['relative_path','bytes','sha256']);w.writeheader()
 for p in files:w.writerow({'relative_path':str(p.relative_to(root)),'bytes':p.stat().st_size,'sha256':sha(p)})
print('DART model sha256',data['dart'].get('sha256'),'config sha256',data['dart'].get('config_sha256'))
print('v10 inventory rows',len(files),'root',root)
