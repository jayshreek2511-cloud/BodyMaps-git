import hashlib
import io
import json
from pathlib import Path
from urllib.request import urlopen
from urllib.error import HTTPError

import nibabel as nib
import numpy as np
import trimesh

root = Path('D:/PanTS_P1_AutoCorrections_v18_ControlValidation')
base = 'http://127.0.0.1:5018'
cases = {
    'P1': [('05444','stomach'),('02532','colon'),('03091','colon'),('00950','stomach')],
    'P2': [('01826','stomach'),('08534','colon')],
    'P3': [('03360','stomach'),('07350','colon')],
    'P4': [('02628','stomach'),('04170','colon')],
}
def get(url):
    with urlopen(base + url, timeout=120) as response:
        return response.read()

for phase, pairs in cases.items():
    for short, organ in pairs:
        case = 'PanTS_000' + short
        prefix = f'/api/codex-agent/{case}/{organ}'
        info = json.loads(get(prefix + '/info'))
        folder = root / (phase + '_REVIEW_REQUIRED') / f'{case}_{organ}_REVIEW_REQUIRED'
        final = folder / ('final_v18_REVIEW_REQUIRED.nii.gz' if phase == 'P1' else 'final_REVIEW_REQUIRED.nii.gz')
        combined_url = f'/api/get-segmentations/{int(short)}.nii.gz'
        combined_before = hashlib.sha256(get(combined_url)).digest()
        assert info['provenance_sha256'] == hashlib.file_digest(final.open('rb'),'sha256').hexdigest()
        expected = nib.as_closest_canonical(nib.load(final))
        displayed = nib.Nifti1Image.from_bytes(get(info['codex_display_url']))
        assert displayed.shape == expected.shape
        assert np.allclose(displayed.affine, expected.affine,atol=1e-4,rtol=0)
        pixels = np.asarray(displayed.dataobj)
        assert np.array_equal(pixels,np.asarray(expected.dataobj)>0)
        assert info['metrics']['codex']['voxels'] == int(pixels.sum())
        ct = nib.as_closest_canonical(nib.Nifti1Image.from_bytes(
            __import__('gzip').decompress(get(f'/api/get-main-nifti/{int(short)}.nii.gz'))))
        assert displayed.shape == ct.shape
        assert np.allclose(displayed.affine, ct.affine, atol=1e-4, rtol=0)
        if phase == 'P1':
            assert info['nninteractive_display_url']
            for method, key in [('original','reference_mesh_url'),('candidate','candidate_mesh_url'),
                                ('nninteractive','nninteractive_mesh_url'),('codex','codex_mesh_url')]:
                model = trimesh.load(io.BytesIO(get(info[key])), file_type='glb', force='mesh')
                assert model.faces.shape[0] > 0 and np.isfinite(model.vertices).all()
                assert (model.extents > 0).all()
        else:
            assert info['nninteractive_display_url'] is None
            model = trimesh.load(io.BytesIO(get(info['codex_mesh_url'])), file_type='glb', force='mesh')
            assert model.faces.shape[0] > 0 and np.isfinite(model.vertices).all()
        assert hashlib.sha256(get(combined_url)).digest() == combined_before
        print(case, organ, int(pixels.sum()), 'exact exported mask and affine', flush=True)
for path in ['/api/codex-agent/PanTS_00005444/colon/info','/api/codex-agent/PanTS_00005444/stomach/trial01.nii']:
    try:
        get(path)
        raise AssertionError(path)
    except HTTPError as error:
        assert error.code == 404
print('10 exact final exports, 10 viewer CT grids, 10 unchanged combined labelmaps, 22 GLBs, 2 rejected out-of-scope URLs.',flush=True)
