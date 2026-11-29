from __future__ import annotations
import csv, io, sys, tarfile
from pathlib import Path
import nibabel as nib
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ct_stream_all import (SHARDS,_handle,load_candidate_case_ids,shard_for_case,iter_tar_files,
                           load_inventory,local_candidates,member_case_id,publish_exclusive,
                           ras_grids_match,validate_ct_grid)

def save(path,data,affine):
    path.parent.mkdir(parents=True,exist_ok=True)
    nib.save(nib.Nifti1Image(data,affine),str(path))

def test_archive_boundary_table():
    assert shard_for_case("PanTS_00000001").name=="PanTSMini_ImageTr_00000001_00001000.tar.gz"
    assert shard_for_case("PanTS_00001000").last==1000
    assert shard_for_case("PanTS_00001001").first==1001
    assert shard_for_case("PanTS_00009000").last==9000
    assert shard_for_case("PanTS_00009001").name=="PanTSMini_ImageTe_00009001_00009901.tar.gz"
    assert shard_for_case("PanTS_00009901").last==9901
    with pytest.raises(ValueError):shard_for_case("PanTS_00009902")

def test_archive_member_layout():
    assert member_case_id("PanTS_00000001/ct.nii.gz")=="PanTS_00000001"
    assert member_case_id("./PanTS_00000001/ct.nii.gz")=="PanTS_00000001"
    assert member_case_id("nested/PanTS_00000001/ct.nii.gz") is None
    assert member_case_id("PanTS_00000001/segmentations/colon.nii.gz") is None
    assert member_case_id("PanTS_00000001/other.nii.gz") is None

def test_ras_grid_comparison_is_axis_only(tmp_path):
    data=np.arange(60,dtype=np.int16).reshape(3,4,5)
    affine=np.array([[-1.,0,0,2],[0,2.,0,-3],[0,0,3.,1],[0,0,0,1]])
    raw=tmp_path/"raw.nii.gz";canonical=tmp_path/"canonical.nii.gz";shifted=tmp_path/"shifted.nii.gz"
    nib.save(nib.Nifti1Image(data,affine),str(raw))
    can=nib.as_closest_canonical(nib.load(str(raw)));nib.save(can,str(canonical))
    assert ras_grids_match(raw,canonical)
    moved=can.affine.copy();moved[0,3]+=0.01
    nib.save(nib.Nifti1Image(np.asanyarray(can.dataobj),moved),str(shifted))
    assert not ras_grids_match(raw,shifted)

def test_validate_nifti_payload_and_both_labels(tmp_path):
    affine=np.diag([1.,1.5,2.,1.]);data=np.arange(120,dtype=np.int16).reshape(4,5,6)
    ct=tmp_path/"ct.nii.gz";st=tmp_path/"stomach.nii.gz";co=tmp_path/"colon.nii.gz"
    for p in (ct,st,co):save(p,data,affine)
    out=validate_ct_grid(ct,{"stomach":st,"colon":co})
    assert out["geometry_status"]=="ras_grid_matches_stomach_and_colon"
    bad=tmp_path/"truncated.nii.gz";bad.write_bytes(ct.read_bytes()[:-8])
    with pytest.raises(Exception):validate_ct_grid(bad,{"stomach":st,"colon":co})

def test_inventory_mapping_checks_paths_and_uniqueness(tmp_path):
    labels=tmp_path/"labels";rows=[]
    for n in (1,2):
        cid=f"PanTS_{n:08d}";seg=labels/cid/"segmentations";seg.mkdir(parents=True)
        st,co=seg/"stomach.nii.gz",seg/"colon.nii.gz";st.write_bytes(b"x");co.write_bytes(b"x")
        rows.append({"case_id":cid,"stomach_annotation_available":"True","colon_annotation_available":"True","stomach_path":str(st),"colon_path":str(co)})
    path=tmp_path/"inventory.csv"
    with path.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    assert len(load_inventory(path,labels,expected_count=2))==2
    with path.open("a",newline="",encoding="utf-8") as f:f.write("PanTS_00000002,True,True,,\n")
    with pytest.raises(ValueError,match="duplicate inventory"):load_inventory(path,labels,expected_count=2)

def test_candidate_stream_manifest_limits_unique_cases_and_excludes_statuses(tmp_path):
    p=tmp_path/"candidates.csv"
    with p.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=["case_id","organ","status_v2"]);w.writeheader()
        w.writerows([
            {"case_id":"PanTS_00000001","organ":"colon","status_v2":"suspicious"},
            {"case_id":"PanTS_00000001","organ":"stomach","status_v2":"range_warning"},
            {"case_id":"PanTS_00000002","organ":"stomach","status_v2":"provisional_ok"},
            {"case_id":"PanTS_00000003","organ":"colon","status_v2":"not_assessable"},
        ])
    selected,n_pairs=load_candidate_case_ids(p,{f"PanTS_{n:08d}":{} for n in range(1,4)})
    assert selected=={"PanTS_00000001"}
    assert n_pairs==4

def test_candidate_stream_manifest_rejects_duplicate_pair(tmp_path):
    p=tmp_path/"duplicates.csv"
    with p.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=["case_id","organ"]);w.writeheader()
        w.writerows([{"case_id":"PanTS_00000001","organ":"colon"}]*2)
    with pytest.raises(ValueError,match="duplicate candidate"):
        load_candidate_case_ids(p,{"PanTS_00000001":{}})

def test_mismapped_local_ct_is_logged_and_not_reused(tmp_path):
    local=tmp_path/"B001"/"ct.nii.gz";local.parent.mkdir();local.write_bytes(b"wrong case")
    key=tmp_path/"key.csv"
    with key.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=["blind_id","case_id"]);w.writeheader()
        w.writerow({"blind_id":"B001","case_id":"PanTS_00000002"})
    errors=[]
    found=local_candidates({"PanTS_00000001":{"raw":{"ct_path":str(local)}}},key,errors)
    assert found=={}
    assert len(errors)==1 and "does not map" in errors[0]

def test_handle_creates_case_folder_before_staging_ct_member(tmp_path):
    cid="PanTS_00000001";labels=tmp_path/"labels"/cid/"segmentations"
    stomach,colon=labels/"stomach.nii.gz",labels/"colon.nii.gz"
    data=np.ones((3,4,5),dtype=np.int16);affine=np.diag([1.,1.5,2.,1.])
    save(stomach,data,affine);save(colon,data,affine)
    source=tmp_path/"source.nii.gz";save(source,data,affine)
    payload=source.read_bytes();member=tarfile.TarInfo(f"{cid}/ct.nii.gz");member.size=len(payload)
    destination=tmp_path.parents[2]/"stream-output"
    class Store:
        revision="test-revision"
        def __init__(self): self.row={}
        def target(self,case_id): return destination/case_id/"ct.nii.gz"
        def update(self,case_id,**kwargs): self.row.update(kwargs)
    store=Store()
    _handle(cid,member,io.BytesIO(payload),SHARDS[0],
            {cid:{"refs":{"stomach":stomach,"colon":colon}}},store,{},1)
    assert store.target(cid).is_file()
    assert store.row["status"]=="downloaded_valid"

def test_tar_stream_does_not_save_archive(tmp_path):
    ct=tmp_path/"ct.nii.gz";save(ct,np.ones((2,3,4),np.int16),np.eye(4))
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode="w:gz") as tar:
        info=tarfile.TarInfo("PanTS_00000001/ct.nii.gz");info.size=ct.stat().st_size
        with ct.open("rb") as f:tar.addfile(info,f)
    buf.seek(0);names=[];size=0
    for member,stream in iter_tar_files(buf):
        names.append(member.name);size+=len(stream.read());stream.close()
    assert names==["PanTS_00000001/ct.nii.gz"] and size==ct.stat().st_size

def test_publish_refuses_to_overwrite(tmp_path):
    target=tmp_path/"case"/"ct.nii.gz";target.parent.mkdir();target.write_bytes(b"original")
    staged=tmp_path/"staged.nii.gz";staged.write_bytes(b"new")
    with pytest.raises(FileExistsError):publish_exclusive(staged,target)
    assert target.read_bytes()==b"original" and staged.read_bytes()==b"new"
