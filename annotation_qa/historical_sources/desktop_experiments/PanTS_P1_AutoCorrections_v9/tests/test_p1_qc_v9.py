import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from p1_qc_v9 import PUBLISHED_PANTS_LABELS, assess_candidate, grid_match, mapping_differences

def test_published_map_is_1_to_28_and_background_absent():
    assert list(PUBLISHED_PANTS_LABELS)==list(range(1,29))
    assert 0 not in PUBLISHED_PANTS_LABELS
    assert PUBLISHED_PANTS_LABELS[6]=='colon'
    assert PUBLISHED_PANTS_LABELS[15]=='lung_left'
    assert PUBLISHED_PANTS_LABELS[16]=='lung_right'
    assert PUBLISHED_PANTS_LABELS[25]=='stomach'

def test_mapping_audit_detects_future_change():
    assert mapping_differences({6:'colon',25:'stomach'},{6:'colon',25:'stomach'})==[]
    assert mapping_differences({6:'colon',25:'stomach'},{6:'colon',26:'stomach'})==[{'id':25,'expected':'stomach','observed':None},{'id':26,'expected':None,'observed':'stomach'}]

def test_grid_match_requires_shape_and_affine():
    import numpy as np
    a=np.eye(4)
    assert grid_match((4,5,6),a,(4,5,6),a)
    b=a.copy();b[0,3]=.01
    assert not grid_match((4,5,6),a,(4,5,6),b)
    assert not grid_match((4,5,6),a,(4,5,7),a)

def test_candidate_outcomes_are_conservative():
    assert assess_candidate(grid_ok=False,provenance_complete=True,qc_evidence_complete=True,unresolved_concern=False)[0]=='FAIL'
    assert assess_candidate(candidate_nonempty=False,provenance_complete=True,qc_evidence_complete=True,unresolved_concern=False)[0]=='FAIL'
    assert assess_candidate(provenance_complete=True)[0]=='REVIEW'
    assert assess_candidate(provenance_complete=True,qc_evidence_complete=True,unresolved_concern=False)[0]=='PASS'
    assert 'not clinically approved' in assess_candidate(provenance_complete=True,qc_evidence_complete=True,unresolved_concern=False)[1]
