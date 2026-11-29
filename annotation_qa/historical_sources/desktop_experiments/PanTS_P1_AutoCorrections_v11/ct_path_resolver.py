"""Case-ID-based CT resolution with strict ambiguity checks; no file copying."""
from __future__ import annotations
import csv
from pathlib import Path
class CTResolutionError(FileNotFoundError): pass
class AmbiguousCTError(CTResolutionError): pass

def read_manifest(path: str | Path) -> dict[str, dict[str,str]]:
    rows={}
    with Path(path).open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        if not {'case_id','ct_path'} <= set(reader.fieldnames or ()):
            raise ValueError('manifest requires case_id and ct_path columns')
        for row in reader:
            cid=(row.get('case_id') or '').strip()
            if not cid: raise ValueError('blank case_id')
            if cid in rows:
                if (rows[cid].get('ct_path') or '').strip() != (row.get('ct_path') or '').strip():
                    raise ValueError(f'conflicting CT paths for case {cid}')
                continue
            rows[cid]=row
    return rows

def resolve_ct(case_id: str, *, manifest: dict[str,dict[str,str]]|None=None, roots=()) -> Path:
    """Use a manifest path only if its parent/file convention matches the requested case.
    Otherwise search only caller-supplied verified roots. Never glob globally.
    """
    if not case_id.startswith('PanTS_') or not case_id[6:].isdigit():
        raise ValueError(f'invalid PanTS case ID: {case_id!r}')
    matches=[]
    if manifest is not None:
        row=manifest.get(case_id)
        if row is not None:
            raw=(row.get('ct_path') or '').strip()
            if raw:
                p=Path(raw)
                if p.name!='ct.nii.gz' or p.parent.name!=case_id:
                    raise CTResolutionError(f'manifest CT path does not identify requested case {case_id}: {p}')
                if p.is_file(): matches.append(p.resolve())
    for root in roots:
        p=Path(root)/case_id/'ct.nii.gz'
        if p.is_file():matches.append(p.resolve())
    uniq=list(dict.fromkeys(matches))
    if len(uniq)>1:raise AmbiguousCTError(f'{case_id}: {len(uniq)} distinct CT matches: {uniq}')
    if not uniq:raise CTResolutionError(f'{case_id}: no validated CT path found')
    return uniq[0]
