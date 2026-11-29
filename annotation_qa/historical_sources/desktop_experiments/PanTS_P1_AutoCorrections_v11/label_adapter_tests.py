from pants_label_adapter import PUBLISHED_PANTS, LEGACY_BODYMAPS, organ_id, convert_label_volume
import numpy as np

def test_published_map_all_ids_and_background():
    expected={1:'adrenal_gland_left',2:'adrenal_gland_right',3:'aorta',4:'bladder',5:'celiac_artery',6:'colon',7:'common_bile_duct',8:'duodenum',9:'femur_left',10:'femur_right',11:'gall_bladder',12:'kidney_left',13:'kidney_right',14:'liver',15:'lung_left',16:'lung_right',17:'pancreas',18:'pancreas_body',19:'pancreas_head',20:'pancreas_tail',21:'pancreatic_duct',22:'postcava',23:'prostate',24:'spleen',25:'stomach',26:'superior_mesenteric_artery',27:'veins',28:'pancreatic_lesion'}
    assert PUBLISHED_PANTS==expected and 0 not in PUBLISHED_PANTS
    assert organ_id('colon',profile='published_pants_v1')==6
    assert organ_id('lung_left',profile='published_pants_v1')==15
    assert organ_id('lung_right',profile='published_pants_v1')==16
    assert organ_id('stomach',profile='published_pants_v1')==25
    assert organ_id('stomach',profile='legacy_bodymaps_git')==26

def test_legacy_profile_is_separate_and_conversion_explicit():
    assert [PUBLISHED_PANTS[i] for i in range(22,29)]==['postcava','prostate','spleen','stomach','superior_mesenteric_artery','veins','pancreatic_lesion']
    assert LEGACY_BODYMAPS[22]=='pancreatic_lesion' and LEGACY_BODYMAPS[26]=='stomach'
    src=np.array([0,6,15,16,22,25,28],dtype=np.uint8)
    converted=convert_label_volume(src,source_profile='published_pants_v1',target_profile='legacy_bodymaps_git')
    assert converted.tolist()==[0,6,15,16,23,26,22]

if __name__=='__main__':
    test_published_map_all_ids_and_background()
    test_legacy_profile_is_separate_and_conversion_explicit()
    print('2 label adapter checks passed')
