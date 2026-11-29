"""Safe PanTS candidate helpers. Never writes source files or infers."""
from __future__ import annotations
import numpy as np

PUBLISHED_PANTS_LABELS = {
 1:'adrenal_gland_left',2:'adrenal_gland_right',3:'aorta',4:'bladder',5:'celiac_artery',6:'colon',7:'common_bile_duct',8:'duodenum',9:'femur_left',10:'femur_right',11:'gall_bladder',12:'kidney_left',13:'kidney_right',14:'liver',15:'lung_left',16:'lung_right',17:'pancreas',18:'pancreas_body',19:'pancreas_head',20:'pancreas_tail',21:'pancreatic_duct',22:'postcava',23:'prostate',24:'spleen',25:'stomach',26:'superior_mesenteric_artery',27:'veins',28:'pancreatic_lesion'
}
BACKGROUND_ID=0

def resolve_organ_id(organ: str, *, label_space: str) -> int:
    """Resolve only explicitly declared label spaces; legacy is not inferred."""
    if label_space != 'published_pants_v1':
        raise ValueError(f'unsupported or ambiguous label space: {label_space!r}')
    matches=[i for i,n in PUBLISHED_PANTS_LABELS.items() if n==organ]
    if len(matches)!=1: raise ValueError(f'unknown/ambiguous organ: {organ!r}')
    return matches[0]

def validate_grid(ref_shape, ref_affine, candidate_shape, candidate_affine, atol=1e-4):
    return tuple(ref_shape[:3])==tuple(candidate_shape[:3]) and np.allclose(np.asarray(ref_affine),np.asarray(candidate_affine),atol=atol,rtol=0)

def merge_candidate_preserving_neighbors(combined, candidate_mask, organ_id: int):
    """Return a new array; reject conflicts rather than deleting neighboring labels."""
    src=np.asarray(combined); mask=np.asarray(candidate_mask,dtype=bool)
    if src.shape!=mask.shape: raise ValueError('shape mismatch')
    if organ_id not in PUBLISHED_PANTS_LABELS: raise ValueError('organ_id must be a published non-background ID')
    conflicting=mask & (src!=0) & (src!=organ_id)
    if np.any(conflicting): raise ValueError(f'candidate overlaps {int(conflicting.sum())} non-target labeled voxels')
    out=src.copy()
    out[(src==organ_id)&~mask]=BACKGROUND_ID
    out[mask]=organ_id
    changed_non_target=(src!=0)&(src!=organ_id)&(out!=src)
    if np.any(changed_non_target): raise AssertionError('non-target labels changed')
    return out

def validate_candidate(mask, ref_shape, ref_affine, candidate_shape, candidate_affine, *, require_binary=True):
    if not validate_grid(ref_shape,ref_affine,candidate_shape,candidate_affine): return False,'grid_mismatch'
    a=np.asarray(mask)
    if require_binary and not set(np.unique(a).tolist()).issubset({0,1}): return False,'candidate_not_binary'
    if not np.any(a): return False,'empty_candidate'
    return True,''
