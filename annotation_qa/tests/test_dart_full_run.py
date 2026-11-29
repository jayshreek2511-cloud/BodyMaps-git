from __future__ import annotations
import csv, sys
from pathlib import Path
import nibabel as nib
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dart_full_run import (
    GridMismatchError, _empty_row, _persist_case_rows, cases_from_archive,
    _one_case, _ready_ct_inventory, _ready_ct_stream, all_organs_for_cases,
    load_cases_file, metrics_for_masks,
    build_parser, candidate_organs_in_archive, pending_organs, read_done_pairs, require_same_grid,
    select_inventory_ct_cases,
)
from dart_abc_ras_pilot import clean_mask

def test_resume_reads_existing_case_organ_keys(tmp_path):
    p=tmp_path/"metrics.csv"
    with p.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=["case_id","organ","status"])
        w.writeheader()
        w.writerow({"case_id":"PanTS_00000001","organ":"stomach","status":"ok"})
        w.writerow({"case_id":"PanTS_00000001","organ":"colon","status":"ok"})
    assert read_done_pairs(p)=={("PanTS_00000001","stomach"),("PanTS_00000001","colon")}

def test_empty_reference_is_not_assessable_and_dice_is_blank():
    z=np.zeros((4,4,4),dtype=bool)
    row=metrics_for_masks("PanTS_00000001","colon",z,z,z,(1,1,1),z,0.1)
    assert row["status"]=="not_assessable"
    assert row["dice_raw"]=="" and row["dice_clean"]==""
    assert "no annotation judgment" in row["message"]

def test_nonempty_raw_prediction_emptied_by_cleanup_is_explicit():
    label=np.zeros((20,20,20),dtype=bool)
    raw=np.zeros_like(label);raw[1:11,1:11,1:30]=True # 2,900 voxels
    clean,_,_,_=clean_mask(raw)
    row=metrics_for_masks("PanTS_00000002","stomach",label,raw,clean,(1,1,1),np.zeros_like(label),0.2)
    assert row["status"]=="not_assessable"
    assert row["cleanup_emptied_prediction"] is True

def test_cleaning_removes_3000_and_keeps_3001():
    mask=np.zeros((20,40,40),dtype=np.uint8)
    mask[:10,:10,:30]=1
    mask[10:20,:10,:30]=1
    # Split into exact sizes without 26-neighbor contact.
    mask[:10,:10,:30]=1
    mask[10:20,:10,:30]=0
    mask[15:20,:20,:40]=1
    # Verify rule on independent, exactly sized volumes.
    exactly=np.zeros((32,32,32),dtype=np.uint8);exactly.flat[:3000]=1
    over=np.zeros((32,32,32),dtype=np.uint8);over.flat[:3001]=1
    c0,_,ret0,removed0=clean_mask(exactly)
    c1,_,ret1,removed1=clean_mask(over)
    assert int(c0.sum())==0 and removed0==3000 and ret0==0
    assert int(c1.sum())==3001 and removed1==0 and ret1==1

def test_grid_mismatch_is_detected_before_overlay_or_scoring():
    a=nib.Nifti1Image(np.zeros((3,4,5),dtype=np.uint8),np.eye(4))
    shifted=np.eye(4);shifted[0,3]=0.1
    b=nib.Nifti1Image(np.zeros((3,4,5),dtype=np.uint8),shifted)
    with pytest.raises(GridMismatchError,match="affine mismatch"):
        require_same_grid(a,{"colon":b})

def _write_case_inputs(tmp_path, *, lung_left=True, lung_affine=None, organ_affine=None):
    shape=(8,9,10)
    base=np.eye(4)
    ct=tmp_path/"ct.nii.gz"
    nib.save(nib.Nifti1Image(np.zeros(shape,dtype=np.int16),base),ct)
    refs={}
    for organ in ("colon","stomach"):
        path=tmp_path/f"{organ}.nii.gz"
        affine=organ_affine if organ_affine is not None else base
        nib.save(nib.Nifti1Image(np.ones(shape,dtype=np.uint8),affine),path)
        refs[organ]=path
    lungs={}
    for side in ("lung_left","lung_right"):
        path=tmp_path/f"{side}.nii.gz"
        lungs[side]=path
        if side == "lung_left" and not lung_left:
            continue
        affine=lung_affine if lung_affine is not None else base
        nib.save(nib.Nifti1Image(np.ones(shape,dtype=np.uint8),affine),path)
    return ct,{"refs":refs,"lungs":lungs}


def test_read_case_keeps_aligned_lung_overlap_available(tmp_path):
    from dart_full_run import _read_case
    ct,inv=_write_case_inputs(tmp_path)
    loaded=_read_case("PanTS_00000001",ct,inv,("colon",))
    assert loaded["lung_union"].all()
    assert loaded["lung_unavailable_reason"] == ""


def test_read_case_missing_lung_is_optional_and_explicit(tmp_path):
    from dart_full_run import _read_case
    ct,inv=_write_case_inputs(tmp_path,lung_left=False)
    loaded=_read_case("PanTS_00000001",ct,inv,("colon",))
    assert loaded["lung_union"] is None
    assert "lung_left missing" in loaded["lung_unavailable_reason"]


def test_read_case_lung_grid_mismatch_is_optional_and_explicit(tmp_path):
    from dart_full_run import _read_case
    shifted=np.eye(4);shifted[0,3]=2.0
    ct,inv=_write_case_inputs(tmp_path,lung_affine=shifted)
    loaded=_read_case("PanTS_00000001",ct,inv,("colon",))
    assert loaded["lung_union"] is None
    assert "lung_left grid mismatch" in loaded["lung_unavailable_reason"]


def test_read_case_unreadable_lung_is_optional_and_explicit(tmp_path):
    from dart_full_run import _read_case
    ct,inv=_write_case_inputs(tmp_path)
    inv["lungs"]["lung_left"].write_bytes(b"not a NIfTI")
    loaded=_read_case("PanTS_00000001",ct,inv,("colon",))
    assert loaded["lung_union"] is None
    assert "lung_left unreadable" in loaded["lung_unavailable_reason"]


def test_read_case_still_rejects_ct_to_selected_organ_mismatch(tmp_path):
    from dart_full_run import _read_case
    shifted=np.eye(4);shifted[1,3]=2.0
    ct,inv=_write_case_inputs(tmp_path,organ_affine=shifted)
    with pytest.raises(GridMismatchError,match="colon shape/affine mismatch"):
        _read_case("PanTS_00000001",ct,inv,("colon",))


def test_empty_reference_keeps_lung_metric_unavailability_reason():
    z=np.zeros((4,4,4),dtype=bool)
    row=metrics_for_masks("PanTS_00000001","colon",z,z,z,(1,1,1),None,0.1,
                          lung_unavailable_reason="lung_right missing")
    assert row["status"]=="not_assessable"
    assert row["fraction_of_raw_pred_inside_label_lungs"]==""
    assert "lung_right missing" in row["message"]


def test_unavailable_lung_overlap_is_blank_and_not_zero():
    mask=np.ones((4,4,4),dtype=bool)
    row=metrics_for_masks("PanTS_00000001","colon",mask,mask,mask,(1,1,1),None,0.1,
                          lung_unavailable_reason="lung_left grid mismatch against CT")
    assert row["status"]=="ok"
    assert row["fraction_of_raw_pred_inside_label_lungs"]==""
    assert "lung overlap unavailable" in row["message"]
    assert "lung_left grid mismatch" in row["message"]


def test_grid_mismatch_is_persisted_and_logged(tmp_path):
    metrics=tmp_path/"metrics.csv"
    errors=tmp_path/"errors.log"
    row=_empty_row("PanTS_00000003","colon","grid_mismatch","colon affine differs")
    _persist_case_rows(metrics,errors,[row])
    assert "grid_mismatch" in metrics.read_text(encoding="utf-8")
    assert "PanTS_00000003\tgrid_mismatch\tcolon affine differs" in errors.read_text(encoding="utf-8")

def test_archive_index_uses_verified_shard_mapping():
    from ct_stream_all import SHARDS
    inventory={f"PanTS_{n:08d}":{} for n in range(1,9902)}
    assert len(cases_from_archive(0,inventory))==1000
    assert cases_from_archive(9,inventory)[0]=="PanTS_00009001"
    assert len(cases_from_archive(9,inventory))==901

def test_inventory_ct_path_is_used_when_present_and_readable(tmp_path):
    ct=tmp_path/"ct.nii.gz"
    ct.write_bytes(b"placeholder")
    path,reason=_ready_ct_inventory({"ct_path":str(ct),"ct_header_readable":"True"})
    assert path==ct and reason==""

def test_inventory_ct_missing_path_is_not_ready():
    path,reason=_ready_ct_inventory({"ct_path":"","ct_header_readable":"True"})
    assert path is None and "ct_path is missing" in reason

def test_inventory_unreadable_ct_is_not_ready_even_if_file_exists(tmp_path):
    ct=tmp_path/"ct.nii.gz"
    ct.write_bytes(b"placeholder")
    path,reason=_ready_ct_inventory({"ct_path":str(ct),"ct_header_readable":"False"})
    assert path is None and "not affirmative" in reason

def test_inventory_limit_is_applied_after_eligibility_filtering(tmp_path):
    case_ids=[f"PanTS_{n:08d}" for n in range(1,101)]
    inventory={}
    eligible_ids=set(case_ids[:4]) | set(case_ids[50:96])  # 4 early + 46 later
    for cid in case_ids:
        ct=tmp_path/f"{cid}.nii.gz"
        readable=cid in eligible_ids
        if readable:
            ct.write_bytes(b"placeholder")
        inventory[cid]={"inventory":{
            "ct_path":str(ct) if readable else "",
            "ct_header_readable":"True" if readable else "False",
        }}

    selected,paths,skipped,eligible_count=select_inventory_ct_cases(case_ids,inventory,limit=50)

    assert eligible_count==50
    assert len(selected)==50 and len(paths)==50
    assert selected[:4]==case_ids[:4]
    assert selected[4]==case_ids[50]
    assert len(skipped)==50

def _write_selection_csv(path, rows, columns=("case_id","organ")):
    with path.open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

def test_cases_csv_can_select_colon_only(tmp_path):
    p=tmp_path/"colon.csv"
    _write_selection_csv(p,[{"case_id":"PanTS_00000010","organ":"colon"}])
    assert load_cases_file(p)=={"PanTS_00000010":("colon",)}

def test_cases_csv_can_select_stomach_only(tmp_path):
    p=tmp_path/"stomach.csv"
    _write_selection_csv(p,[{"case_id":"PanTS_00000010","organ":"stomach"}])
    assert load_cases_file(p)=={"PanTS_00000010":("stomach",)}

def test_cases_csv_can_select_both_organs_for_one_case(tmp_path):
    p=tmp_path/"both.csv"
    _write_selection_csv(p,[
        {"case_id":"PanTS_00000010","organ":"colon"},
        {"case_id":"PanTS_00000010","organ":"stomach"},
    ])
    assert load_cases_file(p)=={"PanTS_00000010":("stomach","colon")}

def test_cases_csv_rejects_duplicate_case_organ_pair(tmp_path):
    p=tmp_path/"duplicate.csv"
    _write_selection_csv(p,[
        {"case_id":"PanTS_00000010","organ":"colon"},
        {"case_id":"PanTS_00000010","organ":"colon"},
    ])
    with pytest.raises(ValueError,match="duplicate case_id/organ"):
        load_cases_file(p)

def test_cases_csv_rejects_invalid_organ(tmp_path):
    p=tmp_path/"invalid.csv"
    _write_selection_csv(p,[{"case_id":"PanTS_00000010","organ":"liver"}])
    with pytest.raises(ValueError,match="invalid organ"):
        load_cases_file(p)

def test_resume_skips_only_completed_selected_pairs():
    selected=("stomach","colon")
    done={("PanTS_00000010","colon")}
    assert pending_organs("PanTS_00000010",selected,done)==("stomach",)
    assert pending_organs("PanTS_00000010",("colon",),done)==()

def test_archive_and_qualification_defaults_still_select_both_organs(tmp_path):
    cases=["PanTS_00000010"]
    assert all_organs_for_cases(cases)=={"PanTS_00000010":("stomach","colon")}
    p=tmp_path/"legacy_case_list.txt"
    p.write_text("PanTS_00000010\n",encoding="utf-8")
    assert load_cases_file(p)=={"PanTS_00000010":("stomach","colon")}

def test_stream_status_only_accepts_validated_ct_at_configured_root(tmp_path):
    cid="PanTS_00000001"
    ct=tmp_path/cid/"ct.nii.gz";ct.parent.mkdir();ct.write_bytes(b"placeholder")
    status={cid:{"status":"downloaded_valid","ct_path":str(ct),
                 "geometry_status":"ras_grid_matches_stomach_and_colon","message":""}}
    path,reason=_ready_ct_stream(tmp_path,status,cid)
    assert path==ct and reason==""
    status[cid]["status"]="failed_download"
    path,reason=_ready_ct_stream(tmp_path,status,cid)
    assert path is None and "failed_download" in reason

def test_one_case_infers_and_writes_only_selected_organ(tmp_path,monkeypatch):
    import dart_full_run as runner
    original_output_mask=runner.output_mask
    def checked_output_mask(path,mask,affine):
        original_output_mask(path,mask,affine)
        assert Path(path).is_file(),f"output_mask did not create {path}; parent exists={Path(path).parent.exists()}"
    monkeypatch.setattr(runner,"output_mask",checked_output_mask)
    shape=(20,20,20)
    affine=np.eye(4)
    label=np.zeros(shape,dtype=bool);label[2:17,2:17,2:17]=True
    image=nib.Nifti1Image(label.astype(np.uint8),affine)
    loaded={"ct_img":image,"labels":{"colon":label},"ref_images":{"colon":image},
            "lung_union":np.zeros(shape,dtype=bool)}
    monkeypatch.setattr(runner,"_read_case",lambda *args,**kwargs:loaded)
    class FakeCuda:
        @staticmethod
        def is_available(): return False
        @staticmethod
        def synchronize(): pass
    class FakeTorch:
        cuda=FakeCuda()
    class FakeModel:
        prompts=None
        def predict_file(self,path,prompts):
            self.prompts=prompts
            return {"colon":label.astype(np.uint8)},affine
    model=FakeModel()
    rows=_one_case("PanTS_00000010",tmp_path/"ct.nii.gz",{},model,FakeTorch,
                   tmp_path/"out",set(),False,False,("colon",))
    assert rows[0]["status"]=="ok",rows[0]
    assert model.prompts==["colon"]
    assert [row["organ"] for row in rows]==["colon"]
    assert sorted(p.name for p in (tmp_path/"out"/"raw"/"PanTS_00000010").glob("*.nii.gz"))==["colon.nii.gz"]
    assert sorted(p.name for p in (tmp_path/"out"/"postprocessed"/"PanTS_00000010").glob("*.nii.gz"))==["colon.nii.gz"]

def test_archive_filter_keeps_only_candidate_organs_and_ranges_do_not_overlap():
    inventory={f"PanTS_{n:08d}":{} for n in range(1,9902)}
    candidates={
        "PanTS_00000001":("colon",),
        "PanTS_00000002":("stomach","colon"),
        "PanTS_00001001":("stomach",),
        "PanTS_00001002":("colon",),
    }
    first=candidate_organs_in_archive(0,candidates,inventory)
    second=candidate_organs_in_archive(1,candidates,inventory)
    assert first=={"PanTS_00000001":("colon",),"PanTS_00000002":("stomach","colon")}
    assert second=={"PanTS_00001001":("stomach",),"PanTS_00001002":("colon",)}
    assert set(first).isdisjoint(second)

def test_candidate_pairs_are_partitioned_once_across_all_ten_archives():
    from ct_stream_all import SHARDS
    inventory={f"PanTS_{n:08d}":{} for n in range(1,9902)}
    candidates={}
    for shard in SHARDS:
        candidates[f"PanTS_{shard.first:08d}"]=("colon",)
        candidates[f"PanTS_{shard.first+1:08d}"]=("stomach","colon")
    observed=[]
    for index in range(10):
        selected=candidate_organs_in_archive(index,candidates,inventory)
        observed.extend((cid,organ) for cid,organs in selected.items() for organ in organs)
    expected={(cid,organ) for cid,organs in candidates.items() for organ in organs}
    assert len(observed)==len(set(observed))
    assert set(observed)==expected

def test_cases_file_and_archive_index_can_be_supplied_together():
    args=build_parser().parse_args([
        "--cases-file","candidate.csv","--archive-index","0",
        "--use-inventory-ct-paths","--out","new-output",
    ])
    assert args.cases_file.name=="candidate.csv" and args.archive_index==0

def test_cases_csv_excludes_provisional_and_not_assessable_rows(tmp_path):
    p=tmp_path/"statuses.csv"
    _write_selection_csv(p,[
        {"case_id":"PanTS_00000001","organ":"colon","status_v2":"suspicious"},
        {"case_id":"PanTS_00000002","organ":"stomach","status_v2":"provisional_ok"},
        {"case_id":"PanTS_00000003","organ":"colon","status_v2":"not_assessable"},
    ],columns=("case_id","organ","status_v2"))
    assert load_cases_file(p)=={"PanTS_00000001":("colon",)}
