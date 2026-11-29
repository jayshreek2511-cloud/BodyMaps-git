"""Explicit, dataset-scoped integer label mappings for PanTS and legacy BodyMaps."""
from __future__ import annotations
import numpy as np

PUBLISHED_PANTS={1:'adrenal_gland_left',2:'adrenal_gland_right',3:'aorta',4:'bladder',5:'celiac_artery',6:'colon',7:'common_bile_duct',8:'duodenum',9:'femur_left',10:'femur_right',11:'gall_bladder',12:'kidney_left',13:'kidney_right',14:'liver',15:'lung_left',16:'lung_right',17:'pancreas',18:'pancreas_body',19:'pancreas_head',20:'pancreas_tail',21:'pancreatic_duct',22:'postcava',23:'prostate',24:'spleen',25:'stomach',26:'superior_mesenteric_artery',27:'veins',28:'pancreatic_lesion'}
# This is the observed BodyMaps-git VIEWER_LABELS (PREDEFINED_LABELS keys + 1), not PanTS.
LEGACY_BODYMAPS={1:'adrenal_gland_left',2:'adrenal_gland_right',3:'aorta',4:'bladder',5:'celiac_artery',6:'colon',7:'common_bile_duct',8:'duodenum',9:'femur_left',10:'femur_right',11:'gall_bladder',12:'kidney_left',13:'kidney_right',14:'liver',15:'lung_left',16:'lung_right',17:'pancreas',18:'pancreas_body',19:'pancreas_head',20:'pancreas_tail',21:'pancreatic_duct',22:'pancreatic_lesion',23:'postcava',24:'prostate',25:'spleen',26:'stomach',27:'superior_mesenteric_artery',28:'veins',29:'intestine',30:'renal_vein_left',31:'renal_vein_right',32:'cbd_stent',33:'liver_lesion',34:'kidney_lesion',35:'colon_lesion'}
MAPS={'published_pants_v1':PUBLISHED_PANTS,'legacy_bodymaps_git':LEGACY_BODYMAPS}
BACKGROUND=0

def organ_id(organ,*,profile):
    if profile not in MAPS: raise ValueError(f'unknown/ambiguous label profile {profile!r}')
    found=[i for i,name in MAPS[profile].items() if name==organ]
    if len(found)!=1: raise ValueError(f'organ {organ!r} is not uniquely mapped in {profile}')
    return found[0]

def convert_label_volume(volume,*,source_profile,target_profile):
    if source_profile not in MAPS or target_profile not in MAPS: raise ValueError('source and target profiles must be explicit')
    src=MAPS[source_profile]; dst={name:i for i,name in MAPS[target_profile].items()}
    arr=np.asarray(volume); values=set(int(v) for v in np.unique(arr)); out=np.zeros(arr.shape,dtype=np.asarray(arr).dtype)
    if BACKGROUND in values: out[arr==BACKGROUND]=BACKGROUND
    for value in values-{BACKGROUND}:
        if value not in src: raise ValueError(f'label {value} is undefined in source profile {source_profile}')
        name=src[value]
        if name not in dst: raise ValueError(f'label {value} ({name}) has no target ID in {target_profile}')
        out[arr==value]=dst[name]
    return out
