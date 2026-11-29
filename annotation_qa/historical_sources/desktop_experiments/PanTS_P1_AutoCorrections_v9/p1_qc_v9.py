"""Conservative, standalone P1 candidate QC gates for Phase 5.
No thresholds beyond geometry tolerance and binary representation checks.
PASS means ready for expert review, never clinical approval.
"""
from __future__ import annotations
import numpy as np

PUBLISHED_PANTS_LABELS = {
 1:'adrenal_gland_left',2:'adrenal_gland_right',3:'aorta',4:'bladder',5:'celiac_artery',6:'colon',7:'common_bile_duct',8:'duodenum',9:'femur_left',10:'femur_right',11:'gall_bladder',12:'kidney_left',13:'kidney_right',14:'liver',15:'lung_left',16:'lung_right',17:'pancreas',18:'pancreas_body',19:'pancreas_head',20:'pancreas_tail',21:'pancreatic_duct',22:'postcava',23:'prostate',24:'spleen',25:'stomach',26:'superior_mesenteric_artery',27:'veins',28:'pancreatic_lesion'
}

def mapping_differences(expected: dict[int,str], observed: dict[int,str]) -> list[dict]:
    out=[]
    for key in sorted(set(expected)|set(observed)):
        if expected.get(key)!=observed.get(key):
            out.append({'id':key,'expected':expected.get(key),'observed':observed.get(key)})
    return out

def grid_match(reference_shape, reference_affine, candidate_shape, candidate_affine, atol=1e-4):
    return tuple(reference_shape[:3])==tuple(candidate_shape[:3]) and np.allclose(np.asarray(reference_affine),np.asarray(candidate_affine),atol=atol,rtol=0)

def assess_candidate(*, read_error='', grid_ok=True, binary=True, reference_nonempty=True, candidate_nonempty=True, provenance_complete=False, qc_evidence_complete=False, unresolved_concern=True):
    """Return status/reason; anatomical evidence must be independently supplied."""
    if read_error: return 'FAIL', f'read_error: {read_error}'
    if not grid_ok: return 'FAIL', 'geometry_mismatch'
    if not binary: return 'FAIL', 'candidate_not_binary'
    if reference_nonempty and not candidate_nonempty: return 'FAIL', 'empty_candidate_for_nonempty_reference'
    if not provenance_complete: return 'REVIEW', 'model_or_input_provenance_incomplete'
    if not qc_evidence_complete or unresolved_concern: return 'REVIEW', 'anatomical_QC_incomplete_or_unresolved'
    return 'PASS', 'technically_valid_and_ready_for_expert_review; not clinically approved'
