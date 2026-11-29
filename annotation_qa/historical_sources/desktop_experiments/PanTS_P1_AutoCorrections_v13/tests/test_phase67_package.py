import csv
import hashlib
from pathlib import Path
import nibabel as nib
import numpy as np

ROOT=Path(r'D:\PanTS_P1_AutoCorrections_v13')

def rows(name):
    with (ROOT/name).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()

def test_exact_selection_and_runner_pair_counts():
    selected=rows('case_selection_manifest.csv'); metrics=rows('dart_fresh/metrics.csv')
    keys={(r['case_id'],r['organ']) for r in selected}
    assert len(selected)==10 and len(keys)==10
    assert sum(r['organ']=='stomach' for r in selected)==5
    assert sum(r['organ']=='colon' for r in selected)==5
    assert {(r['case_id'],r['organ']) for r in metrics}==keys
    assert len(metrics)==10 and all(r['status']=='ok' for r in metrics)

def test_all_packages_and_image_hash_mappings():
    selected=rows('case_selection_manifest.csv'); images=rows('image_manifest.csv')
    assert len(images)==40
    assert len({(r['case_id'],r['organ'],r['image_path']) for r in images})==40
    for s in selected:
        cid,org=s['case_id'],s['organ']; case=ROOT/'cases'/f'{cid}_{org}'
        assert (case/'masks'/'original_reference.nii.gz').is_file()
        assert (case/'masks'/'dart_raw.nii.gz').is_file()
        assert (case/'masks'/'dart_cleaned.nii.gz').is_file()
        own=[r for r in images if r['case_id']==cid and r['organ']==org]
        assert {r['plane'] for r in own}=={'axial','coronal','sagittal','3d'}
        for r in own:
            p=ROOT/r['image_path']
            assert p.is_file() and p.stat().st_size>0
            assert sha(p)==r['image_sha256']
        for name in ('original_reference.nii.gz','dart_raw.nii.gz','dart_cleaned.nii.gz'):
            img=nib.load(str(case/'masks'/name)); a=np.asanyarray(img.dataobj)
            assert np.isfinite(a).all()
            assert set(np.unique(a).tolist()).issubset({0,1})

def test_qc_is_unreviewed_and_review_template_is_blank():
    qc=rows('ten_case_qc.csv'); template=rows('review_decisions_template.csv')
    assert len(qc)==10 and len(template)==10
    assert all(r['anatomical_review_status']=='UNREVIEWED' for r in qc)
    assert all(r['expert_decision']=='' and r['comments']=='' for r in template)
    assert sum(r['technical_status']=='TECHNICAL_PASS' for r in qc)==9
    assert sum(r['technical_status']=='TECHNICAL_REVIEW' for r in qc)==1

def test_source_hash_check_passed():
    txt=(ROOT/'source_hash_check.txt').read_text(encoding='utf-8')
    lines=[x for x in txt.splitlines() if 'unchanged=' in x]
    assert len(lines)==50
    assert all('unchanged=True' in x for x in lines)
    assert 'All checked original CT/reference and historical prediction files unchanged.' in txt

def test_dashboard_is_self_contained_and_review_export_available():
    html=(ROOT/'review_dashboard'/'index.html').read_text(encoding='utf-8')
    assert 'Export review CSV' in html
    assert 'localStorage' in html
    assert 'https://' not in html and 'http://' not in html
    assert 'UNREVIEWED' in html

def test_ras_plane_coordinate_letters_and_units():
    import sys
    sys.path.insert(0,str(ROOT))
    import build_review_packages as b
    affine=np.diag([1.0,2.0,3.0,1.0]); affine[:3,3]=[-100.0,-50.0,10.0]
    shape=(20,30,40)
    assert b.plane_coordinate(affine,'axial',2,'mm',shape).startswith('S=16.00 mm')
    assert b.plane_coordinate(affine,'coronal',5,'mm',shape).startswith('A=-40.00 mm')
    assert b.plane_coordinate(affine,'sagittal',4,'mm',shape).startswith('R=-96.00 mm')
    assert b.plane_coordinate(affine,'axial',2,'unknown',shape)=='S voxel=2'
