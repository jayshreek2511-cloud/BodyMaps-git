import sys
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from p1_candidate_engine import PUBLISHED_PANTS_LABELS,resolve_organ_id,validate_grid,merge_candidate_preserving_neighbors,validate_candidate
from p1_resume_state import validate_pairs,is_resumable_complete,transition

EXPECTED={1:'adrenal_gland_left',2:'adrenal_gland_right',3:'aorta',4:'bladder',5:'celiac_artery',6:'colon',7:'common_bile_duct',8:'duodenum',9:'femur_left',10:'femur_right',11:'gall_bladder',12:'kidney_left',13:'kidney_right',14:'liver',15:'lung_left',16:'lung_right',17:'pancreas',18:'pancreas_body',19:'pancreas_head',20:'pancreas_tail',21:'pancreatic_duct',22:'postcava',23:'prostate',24:'spleen',25:'stomach',26:'superior_mesenteric_artery',27:'veins',28:'pancreatic_lesion'}

def test_every_published_organ_id_is_exact_and_background_is_not_an_organ():
    assert PUBLISHED_PANTS_LABELS==EXPECTED
    assert 0 not in PUBLISHED_PANTS_LABELS
    assert resolve_organ_id('colon',label_space='published_pants_v1')==6
    assert resolve_organ_id('lung_left',label_space='published_pants_v1')==15
    assert resolve_organ_id('lung_right',label_space='published_pants_v1')==16
    assert resolve_organ_id('stomach',label_space='published_pants_v1')==25
    for name in EXPECTED.values():
        assert resolve_organ_id(name,label_space='published_pants_v1') in EXPECTED
    with pytest.raises(ValueError): resolve_organ_id('stomach',label_space='legacy_viewer_unspecified')
    with pytest.raises(ValueError): resolve_organ_id('not_an_organ',label_space='published_pants_v1')

def test_grid_and_binary_candidate_checks():
    a=np.eye(4); m=np.ones((2,2,2),dtype=np.uint8)
    assert validate_grid(m.shape,a,m.shape,a)
    assert validate_candidate(m,m.shape,a,m.shape,a)==(True,'')
    assert validate_candidate(np.full_like(m,25),m.shape,a,m.shape,a)==(False,'candidate_not_binary')
    assert validate_candidate(np.zeros_like(m),m.shape,a,m.shape,a)==(False,'empty_candidate')
    assert validate_candidate(m,m.shape,a,(3,2,2),a)==(False,'grid_mismatch')

def test_merge_preserves_neighbors_and_refuses_conflicts():
    ref=np.array([[[6,14],[0,0]]],dtype=np.uint8); mask=np.array([[[1,0],[1,0]]],dtype=np.uint8)
    out=merge_candidate_preserving_neighbors(ref,mask,6)
    assert ref[0,0,0]==6 and ref[0,0,1]==14
    assert out[0,0,1]==14 and out[0,1,0]==6 and out[0,0,0]==6
    bad=np.array([[[0,1],[0,0]]],dtype=np.uint8)
    with pytest.raises(ValueError,match='non-target'): merge_candidate_preserving_neighbors(ref,bad,6)
    with pytest.raises(ValueError,match='published'): merge_candidate_preserving_neighbors(ref,mask,0)

def test_resume_is_pair_scoped_and_requires_validated_hash():
    rows=validate_pairs([{'case_id':'PanTS_1','organ':'colon'},{'case_id':'PanTS_1','organ':'stomach'}])
    assert len({x['pair_key'] for x in rows})==2
    with pytest.raises(ValueError,match='duplicate'): validate_pairs([{'case_id':'x','organ':'colon'},{'case_id':'x','organ':'colon'}])
    with pytest.raises(ValueError,match='invalid'): validate_pairs([{'case_id':'x','organ':'lung_left'}])
    done=transition(rows[0],'completed',output_sha256='abc')
    assert is_resumable_complete(done,output_hash_valid=True)
    assert not is_resumable_complete(done,output_hash_valid=False)
    assert not is_resumable_complete(transition(rows[1],'failed',error='x'),output_hash_valid=True)
    with pytest.raises(ValueError,match='output hash'): transition(rows[0],'completed')
