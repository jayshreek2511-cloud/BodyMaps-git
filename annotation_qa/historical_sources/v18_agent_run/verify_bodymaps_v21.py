import csv,gzip,hashlib,io,json,sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
import nibabel as nib
import numpy as np
import trimesh
sys.path.insert(0,str(Path('flask-server').resolve()))
from api.utils import get_case_nifti_paths
from services.mesh_generation import _build_organ_mesh,compute_global_center,mesh_to_glb_bytes

base='http://127.0.0.1:5178'
root=Path('D:/PanTS_P1_AutoCorrections_v21_ExpandedFiveCasePilot')
stages={'original':'original','candidate':'initial','codex':'retained','nninteractive':'unrestricted','constrained':'constrained'}
def get(path,method='GET'):
    with urlopen(Request(base+path,method=method),timeout=150) as response: return response.read()
def data(path): return np.asarray(nib.as_closest_canonical(nib.load(str(path))).dataobj)>0
def check_status(path,expected,method='GET'):
    try: get(path,method);raise AssertionError(path)
    except HTTPError as err: assert err.code==expected,(path,err.code)
for row in csv.DictReader((root/'selected_case_manifest.csv').open(encoding='utf-8-sig')):
    cid,organ=row['case_id'],row['organ']
    short=int(cid[-5:])
    folder=root/f'{cid}_{organ}_REVIEW_REQUIRED'
    qc=json.loads((folder/'qc_metrics.json').read_text())
    endpoint=f'/api/codex-agent/{cid}/{organ}'
    get(f'/case/{short}')
    combined_url=f'/api/get-segmentations/{short}.nii.gz'
    baseline=hashlib.sha256(get(combined_url)).digest()
    info=json.loads(get(endpoint+'/info'))
    assert info['experiment_version']==21 and info['qc_status']=='REVIEW_REQUIRED'
    assert info['experiment_outcome']==qc['outcome']
    paths={kind:folder/qc['sources'][stage]['export'] for kind,stage in stages.items() if stage in qc['sources']}
    masks={kind:data(path) for kind,path in paths.items()}
    for kind,path in paths.items():
        assert hashlib.sha256(path.read_bytes()).hexdigest()==qc['sources'][stages[kind]]['sha256']
    if 'constrained' in masks:
        masks['roi']=data(folder/'editable_roi.nii.gz')
        assert np.array_equal(masks['constrained'][~masks['roi']],masks['candidate'][~masks['roi']])
        assert np.array_equal(masks['constrained'][masks['roi']],masks['nninteractive'][masks['roi']])
        parts={'added':masks['constrained']&~masks['candidate'],'removed':masks['candidate']&~masks['constrained']}
        masks.update({k:m for k,m in parts.items() if m.any()})
        if 'added' not in masks: check_status(endpoint+'/added.nii',404)
    else:
        assert info['extra_layers']=={} and info['nninteractive_display_url'] is None
        check_status(endpoint+'/nninteractive.nii',404)
    assert set(info['metrics'])==set(masks)
    ct=nib.as_closest_canonical(nib.Nifti1Image.from_bytes(gzip.decompress(get(f'/api/get-main-nifti/{short}.nii.gz'))))
    view=get_case_nifti_paths(cid)
    combined=nib.load(view['mask'])
    center=compute_global_center(np.asarray(combined.dataobj),combined.affine)
    for kind,m in masks.items():
        response=nib.Nifti1Image.from_bytes(get(endpoint+'/'+kind+'.nii'))
        assert response.shape==ct.shape and np.allclose(response.affine,ct.affine,atol=1e-4,rtol=0)
        assert np.array_equal(np.asarray(response.dataobj),m),(cid,kind,'mask')
        assert info['metrics'][kind]['voxels']==int(m.sum()),(cid,kind,'info')
        glb=get(endpoint+'/mesh/'+kind+'.glb')
        expected=mesh_to_glb_bytes(_build_organ_mesh(m.astype(np.uint8),ct.affine,1,center))
        actual=trimesh.load(io.BytesIO(glb),file_type='glb',force='mesh',process=False)
        reference=trimesh.load(io.BytesIO(expected),file_type='glb',force='mesh',process=False)
        assert np.array_equal(actual.faces,reference.faces)
        assert np.allclose(actual.vertices,reference.vertices,atol=1e-4,rtol=0)
        if kind in stages:
            saved=qc['stages'][stages[kind]]
            assert info['metrics'][kind]['components_6']==saved['components_6']
            assert info['metrics'][kind]['components_26']==saved['components_26']
            assert info['metrics'][kind]['outside_roi']==saved['outside_roi']
    assert hashlib.sha256(get(combined_url)).digest()==baseline
    check_status(endpoint+'/codex.nii',405,'POST')
    print(cid,len(masks),'exact masks and matching GLB geometry; original combined labelmap unchanged',flush=True)
print('All v21 routes and read-only checks passed.',flush=True)
