import csv, hashlib, sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from p1_resume_runner_v11 import validate_manifest_rows, resumable_complete, PreflightError

def row(case='PanTS_00000001',organ='colon'):
    return {'case_id':case,'organ':organ,'ct_path':f'D:/root/{case}/ct.nii.gz','existing_annotation_path':f'D:/labels/{case}/segmentations/{organ}.nii.gz','raw_prediction_path':f'D:/raw/{case}/{organ}.nii.gz','postprocessed_prediction_path':f'D:/clean/{case}/{organ}.nii.gz'}

def test_unique_organ_pairs_and_duplicate_rejection():
    assert len(validate_manifest_rows([row(),row('PanTS_00000001','stomach')]))==2
    with pytest.raises(PreflightError): validate_manifest_rows([row(),row()])

def test_resume_requires_matching_output_hash(tmp_path):
    p=tmp_path/'mask.nii.gz'; p.write_bytes(b'validated')
    import hashlib
    digest=hashlib.sha256(p.read_bytes()).hexdigest()
    assert resumable_complete({'status':'completed','output_sha256':digest},p)
    assert not resumable_complete({'status':'completed','output_sha256':'wrong'},p)
    assert not resumable_complete({'status':'completed','output_sha256':digest},tmp_path/'missing.nii.gz')
    assert not resumable_complete({'status':'review','output_sha256':digest},p)

def test_existing_artifact_not_marked_complete_without_state(tmp_path):
    p=tmp_path/'old.nii.gz'; p.write_bytes(b'old output')
    assert not resumable_complete({},p)

def test_invalid_organ_rejected():
    with pytest.raises(PreflightError): validate_manifest_rows([row(organ='lung_left')])

def test_preflight_separates_valid_inputs_from_unknown_candidate_provenance(tmp_path):
    import numpy as np
    import nibabel as nib
    from p1_resume_runner_v11 import preflight_row
    case='PanTS_00000011'; aff=np.diag([1.,1.,1.,1.]); arr=np.zeros((8,8,8),np.uint8); arr[2:5,2:5,2:5]=1
    ct=tmp_path/'ctroot'/case/'ct.nii.gz'; ct.parent.mkdir(parents=True); ref=tmp_path/'labels'/case/'segmentations'/'colon.nii.gz'; ref.parent.mkdir(parents=True)
    combined=tmp_path/'labels'/case/'combined_labels.nii.gz'; raw=tmp_path/'raw.nii.gz'; clean=tmp_path/'clean.nii.gz'
    for p in [ct,ref,combined,raw,clean]:
        im=nib.Nifti1Image(arr,aff); im.header.set_xyzt_units('mm'); im.set_qform(aff,1); im.set_sform(aff,1); nib.save(im,p)
    r={'case_id':case,'organ':'colon','pair_key':case+'|colon','ct_path':str(ct),'existing_annotation_path':str(ref),'raw_prediction_path':str(raw),'postprocessed_prediction_path':str(clean)}
    result=preflight_row(r,tmp_path/'labels')
    assert result['status']=='ready'
    assert result['existing_candidate_status']=='provenance_unknown'
    assert 'provenance' in result['existing_candidate_reason']

def test_preflight_blocks_selected_reference_grid_mismatch(tmp_path):
    import numpy as np
    import nibabel as nib
    from p1_resume_runner_v11 import preflight_row
    case='PanTS_00000012'; arr=np.zeros((5,5,5),np.uint8); aff=np.eye(4); shifted=aff.copy(); shifted[0,3]=2
    ct=tmp_path/'root'/case/'ct.nii.gz'; ct.parent.mkdir(parents=True); ref=tmp_path/'labels'/case/'segmentations'/'stomach.nii.gz'; ref.parent.mkdir(parents=True)
    nib.save(nib.Nifti1Image(arr,aff),ct); nib.save(nib.Nifti1Image(arr,shifted),ref)
    r={'case_id':case,'organ':'stomach','pair_key':case+'|stomach','ct_path':str(ct),'existing_annotation_path':str(ref),'raw_prediction_path':str(tmp_path/'missing_raw'),'postprocessed_prediction_path':str(tmp_path/'missing_clean')}
    result=preflight_row(r,tmp_path/'labels')
    assert result['status']=='failed'
    assert 'grid mismatch' in result['reason']


def test_resume_selects_only_unrecorded_and_retry_only_failed_pairs():
    from p1_resume_runner_v11 import select_pairs_for_attempt
    rows=[row('PanTS_00000021','colon'),row('PanTS_00000022','stomach'),row('PanTS_00000023','colon')]
    statuses={(rows[0]['case_id'],rows[0]['organ']):'ok',(rows[1]['case_id'],rows[1]['organ']):'error'}
    assert select_pairs_for_attempt(rows,statuses)==[rows[2]]
    assert select_pairs_for_attempt(rows,statuses,retry_failed=True)==[rows[1]]
