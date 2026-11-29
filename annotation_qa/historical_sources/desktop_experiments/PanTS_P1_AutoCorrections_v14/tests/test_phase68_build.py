import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"validation"))
import phase68_build as p
import numpy as np

def test_dice_iou_and_empty_pair():
    a=np.zeros((8,8,8),bool);a[1:4,1:4,1:4]=1;z=np.zeros_like(a)
    assert p.dice(a,a)==1.0 and p.iou(a,a)==1.0
    assert p.dice(a,z)==0.0 and p.iou(a,z)==0.0
    assert p.dice(z,z)==""

def test_component_count_uses_26_connectivity():
    a=np.zeros((8,8,8),bool);a[1,1,1]=1;a[2,2,2]=1
    assert p.stats(a)[0]==1

def test_component_fraction():
    a=np.zeros((12,12,12),bool);a[1:5,1:5,1:5]=1;a[8:10,8:10,8:10]=1
    s=p.stats(a);assert s[0]==2 and s[1]==64 and s[2]==64/72

def test_grid_check_uses_shape_and_affine():
    a=(None,type("I",(),{"shape":(4,5,6),"affine":np.eye(4)})(),None)
    b=(None,type("I",(),{"shape":(4,5,6),"affine":np.eye(4)})(),None)
    c=(None,type("I",(),{"shape":(4,5,6),"affine":np.eye(4)})(),None);c[1].affine[0,3]=2
    d=(None,type("I",(),{"shape":(4,5,7),"affine":np.eye(4)})(),None)
    assert p.match(a,b) and not p.match(a,c) and not p.match(a,d)

def test_slice_profile_counts_internal_gaps():
    a=np.zeros((5,5,8),bool);a[1:3,1:3,1]=1;a[1:3,1:3,4]=1
    s=p.profile(a);assert s["z_slices"]==2 and s["z_internal_empty"]==2 and s["z_longest_gap"]==2

def test_downsampling_keeps_edge_block():
    a=np.zeros((7,8,9),bool);a[6,7,8]=1
    assert p.down(a,3).shape==(3,3,3) and p.down(a,3)[2,2,2]

