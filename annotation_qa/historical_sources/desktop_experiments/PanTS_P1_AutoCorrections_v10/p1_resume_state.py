"""Deterministic case-organ resume-state helpers; no model execution."""
from __future__ import annotations
VALID={'pending','running','completed','failed','review'}

def validate_pairs(rows):
    seen=set(); out=[]
    for row in rows:
        case=str(row.get('case_id','')).strip(); organ=str(row.get('organ','')).strip()
        if not case or organ not in {'stomach','colon'}: raise ValueError('invalid case_id/organ')
        key=(case,organ)
        if key in seen: raise ValueError(f'duplicate case-organ pair: {case}|{organ}')
        seen.add(key); out.append(dict(row,case_id=case,organ=organ,pair_key=f'{case}|{organ}'))
    return out

def is_resumable_complete(row, *, output_hash_valid: bool):
    """Skip only a completed pair whose output has been revalidated."""
    if row.get('status')!='completed': return False
    return bool(output_hash_valid and row.get('output_sha256'))

def transition(row, status, *, error='', output_sha256=''):
    if status not in VALID: raise ValueError(f'invalid status: {status}')
    if status=='completed' and not output_sha256: raise ValueError('completed requires validated output hash')
    if status=='failed' and not error: raise ValueError('failed requires error text')
    return dict(row,status=status,error=error,output_sha256=output_sha256)
