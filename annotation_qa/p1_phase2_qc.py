"""Fresh three-pair P1 rerun plus independent, descriptive candidate QC."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

import nibabel as nib
import numpy as np

QA_DIR = Path(__file__).resolve().parent
if str(QA_DIR) not in sys.path:
    sys.path.insert(0, str(QA_DIR))
import p1_auto_correction as p1
from p1_colon_qc import evaluate_colon
from p1_stomach_qc import evaluate_stomach
from p1_qc_common import describe_mask, overlap_spatial

DEFAULT_OUT = Path(r"D:\PanTS_P1_AutoCorrections_v6")
OLD_V5 = Path(r"D:\PanTS_P1_AutoCorrections_v5")
OLD_V4 = Path(r"D:\PanTS_P1_AutoCorrections_v4")
OLD_FULL_RAW = Path(r"D:\PanTS_data\dart_candidate_full_2068_v1\raw")
LABEL_NAMES = {
    4:"bladder", 6:"colon", 8:"duodenum", 12:"kidney_left", 13:"kidney_right",
    14:"liver", 15:"lung_left", 16:"lung_right", 17:"pancreas", 24:"spleen", 25:"stomach",
}


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _write_csv_new(path, rows, fields):
    with Path(path).open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _json_default(value):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def _load_ras(path):
    image = nib.as_closest_canonical(nib.load(str(path)))
    return image, np.asanyarray(image.dataobj)


def _stage0_check(mask, organ, combined, spacing):
    """Apply existing Stage 0 technical rules unchanged; no retuning."""
    from checks import technical_error
    from config import LABEL_IDS
    from features import extract_features
    label_id = LABEL_IDS[organ]
    label_volume = np.where(np.asarray(mask, bool), label_id, 0).astype(np.uint8)
    features = extract_features(label_volume, label_id, spacing, combined)
    return features, technical_error(features, organ)


def classify_candidate(geometry_ok, binary_ok, nonempty, technical_error):
    """Keep valid candidates in REVIEW; invalid technical outputs are FAIL."""
    return "REVIEW" if geometry_ok and binary_ok and nonempty and not technical_error else "FAIL"


def _selection_row(case_id, organ, candidate_id, method, path, checkpoint,
                   qc, technical_error, valid, reference_dice=""):
    status = classify_candidate(valid, valid, valid, technical_error)
    rationale = (
        "Technically readable; no automatic anatomical selection. Expert review remains required."
        if valid else "Invalid, empty, unreadable, or geometrically mismatched candidate."
    )
    return {
        "case_id":case_id, "organ":organ, "candidate_id":candidate_id,
        "inference_method":method, "checkpoint_sha256":checkpoint or "",
        "candidate_status":status, "mask_path":str(path) if path else "",
        "volume_ml":qc.get("volume_ml",""), "voxel_volume_ml":qc.get("voxel_volume_ml",""),
        "n_components_26":qc.get("n_components_26",""),
        "component_sizes_vox":json.dumps(qc.get("component_sizes_vox",[])),
        "bbox_size_mm":json.dumps(qc.get("bbox_size_mm",[])),
        "centroid_ras_mm":json.dumps(qc.get("centroid_ras_mm",[])),
        "axial_occupancy_fraction":qc.get("axial_occupancy_fraction",""),
        "surface_voxel_fraction":qc.get("surface_voxel_fraction",""),
        "neighbor_overlap_by_label":json.dumps(qc.get("neighbor_overlap_by_label",{}),sort_keys=True),
        "stage0_technical_error":technical_error,
        "organ_specific_qc_json":json.dumps(qc,sort_keys=True),
        "dice_vs_existing_annotation":reference_dice,
        "selection_rationale":rationale,
    }


def _digest_overlap(case_id, organ, candidate_id, mask, combined, label_id, affine, voxel_ml):
    rows=[]
    for item in overlap_spatial(mask, combined, label_id, affine):
        rows.append({
            "case_id":case_id, "organ":organ, "candidate_id":candidate_id,
            "label_id":item["label_id"], "label_name":LABEL_NAMES.get(item["label_id"],"other"),
            "overlap_voxels":item["voxels"],
            "fraction_of_candidate":item["fraction_of_candidate"],
            "overlap_volume_ml":item["voxels"]*voxel_ml,
            "bbox_min_ijk":json.dumps(item["bbox_min_ijk"]),
            "bbox_max_ijk":json.dumps(item["bbox_max_ijk"]),
            "overlap_centroid_ras_mm":json.dumps(item["centroid_ras_mm"]),
        })
    return rows


def _load_completed_pilot(output, expected, checkpoint_hash):
    """Reuse a completed fresh pilot after QC-only failure; never rerun or overwrite it."""
    metrics_path=output/"pilot_metrics.csv"
    metadata_path=output/"run_metadata.json"
    if not metrics_path.is_file() or not metadata_path.is_file():
        raise FileExistsError(f"Output exists without a verifiable completed pilot; refusing reuse: {output}")
    rows=_read_csv(metrics_path)
    keys=[(r.get("case_id"),r.get("organ")) for r in rows]
    if len(rows)!=len(expected) or set(keys)!=set(expected) or len(keys)!=len(set(keys)):
        raise RuntimeError("Existing pilot metrics do not contain exactly the three expected unique pairs")
    if any(r.get("status")!="ok" for r in rows):
        raise RuntimeError("Existing pilot has a non-success row; refusing QC-only reuse")
    metadata=json.loads(metadata_path.read_text(encoding="utf-8"))
    if (metadata.get("checkpoint_sha256")!=checkpoint_hash
            or metadata.get("selected_case_organ_pairs")!=[list(x) for x in expected]
            or metadata.get("dart_prediction_source")!="fresh local inference"):
        raise RuntimeError("Existing pilot metadata does not match this fresh three-pair run")
    for row in rows:
        for column in ("ct_path","reference_mask_path","combined_labels_path",
                       "dart_raw_prediction_path","dart_clean_prediction_path","combined_candidate_path"):
            if not Path(row[column]).is_file():
                raise FileNotFoundError(f"Completed pilot artifact is missing: {row[column]}")
    return rows


def run_phase2(output=DEFAULT_OUT):
    output=Path(output)
    required=(OLD_V4/"pilot_metrics.csv",OLD_V5/"pilot_metrics.csv",OLD_V4/"nninteractive_metrics_supplement.csv")
    missing=[str(p) for p in required if not p.is_file()]
    if missing:
        raise FileNotFoundError("Required prior pilot files are missing: "+", ".join(missing))
    pairs=tuple(p1.DEFAULT_PILOT)
    expected=(
        ("PanTS_00005444","stomach"),
        ("PanTS_00002532","colon"),
        ("PanTS_00003091","colon"),
    )
    if pairs!=expected:
        raise RuntimeError("The verified pilot selection changed; refusing to run")

    checkpoint=p1.MODEL_DIR/"model.safetensors"
    if not checkpoint.is_file():
        raise FileNotFoundError(f"Local DART checkpoint missing: {checkpoint}")
    checkpoint_hash=_sha256(checkpoint)
    if output.exists():
        # The previous invocation completed inference and failed only in QC.
        # Reuse its verified artifacts; never rerun inference or overwrite outputs.
        protected=("phase2_qc_results.csv","candidate_selection_report.csv",
                   "spatial_overlap_by_label.csv","prior_prediction_comparison.csv",
                   "pilot_comparison_v4_v5.csv","phase2_provenance.json","phase2_report.txt")
        existing=[str(output/name) for name in protected if (output/name).exists()]
        if existing or (output/"qc_case_reports").exists():
            raise FileExistsError("QC output already exists; refusing overwrite: "+", ".join(existing))
        base_rows=_load_completed_pilot(output,expected,checkpoint_hash)
    else:
        # This call performs fresh DART inference on only the fixed 3 pairs; NN is not started or contacted.
        base_rows=p1.run_pilot(
            manifest=p1.P1_MANIFEST, output=output, pairs=pairs,
            nninteractive=False, reuse_raw_from=None,
        )
    if len(base_rows)!=3 or {(r["case_id"],r["organ"]) for r in base_rows}!=set(expected):
        raise RuntimeError("Runner did not return exactly the fixed three case-organ pairs")

    v4={(r["case_id"],r["organ"]):r for r in _read_csv(OLD_V4/"pilot_metrics.csv")}
    v5={(r["case_id"],r["organ"]):r for r in _read_csv(OLD_V5/"pilot_metrics.csv")}
    rows_by_pair={(r["case_id"],r["organ"]):r for r in _read_csv(output/"pilot_metrics.csv")}
    qc_rows=[]; selection=[]; overlaps=[]; prior=[]; comparisons=[]; case_reports=[]
    checkpoint=p1.MODEL_DIR/"model.safetensors"
    checkpoint_hash=_sha256(checkpoint)

    for case_id,organ in expected:
        row=rows_by_pair[(case_id,organ)]
        label_id=p1.PUBLISHED_IDS[organ]
        paths={
            "ct":Path(row["ct_path"]),
            "reference":Path(row["reference_mask_path"]),
            "combined":Path(row["combined_labels_path"]),
            "dart_raw":output/"predictions"/"raw"/case_id/f"{organ}.nii.gz",
            "dart_clean":output/"predictions"/"clean"/case_id/f"{organ}.nii.gz",
        }
        if row.get("status")!="ok" or not all(p.is_file() for p in paths.values()):
            selection.append({
                "case_id":case_id,"organ":organ,"candidate_id":"DART",
                "inference_method":"DART-Seg","checkpoint_sha256":checkpoint_hash,
                "candidate_status":"FAIL","mask_path":row.get("dart_raw_prediction_path",""),
                "selection_rationale":row.get("qc_reason","Fresh prediction unavailable"),
            })
            continue

        images={}; arrays={}
        for key,path in paths.items():
            images[key],arrays[key]=_load_ras(path)
        ct_img=images["ct"]
        grid_ok=all(p1.grids_match(ct_img,images[k]) for k in ("reference","combined","dart_raw","dart_clean"))
        if not grid_ok:
            raise RuntimeError(f"CT/reference/candidate grid mismatch for {case_id}/{organ}; no comparison written")
        spacing=tuple(float(v) for v in ct_img.header.get_zooms()[:3])
        affine=np.asarray(ct_img.affine)
        combined=arrays["combined"]
        reference=arrays["reference"]>0
        evaluate=evaluate_stomach if organ=="stomach" else evaluate_colon

        variants=[
            ("original","existing annotation",reference,paths["reference"],""),
            ("dart_raw","DART-Seg raw",arrays["dart_raw"]>0,paths["dart_raw"],checkpoint_hash),
            ("dart_clean","DART-Seg cleaned",arrays["dart_clean"]>0,paths["dart_clean"],checkpoint_hash),
        ]
        pair_qc=[]
        for variant,method,mask,path,variant_hash in variants:
            saved=np.asanyarray(nib.load(str(path)).dataobj)
            binary_ok=bool(np.isin(saved,(0,1)).all() and saved.dtype==np.uint8)
            qc=evaluate(mask,spacing,affine,combined)
            feats,tech=_stage0_check(mask,organ,combined,spacing)
            valid=bool(grid_ok and binary_ok and mask.any())
            d="" if variant=="original" else p1.dice_iou(mask,reference)[0]
            qrow={
                "case_id":case_id,"organ":organ,"candidate_id":variant,
                "technical_error":tech,"geometry_valid":grid_ok,"binary_uint8":binary_ok,
                "voxels":qc["voxels"],"volume_ml":qc["volume_ml"],
                "spacing_mm":json.dumps(spacing),"bbox_size_mm":json.dumps(qc["bbox_size_mm"]),
                "centroid_ras_mm":json.dumps(qc["centroid_ras_mm"]),
                "components_26":qc["n_components_26"],
                "component_sizes_vox":json.dumps(qc["component_sizes_vox"]),
                "occupied_axial_slices":qc["occupied_axial_slices"],
                "axial_occupancy_fraction":qc["axial_occupancy_fraction"],
                "longest_empty_axial_run":qc["longest_empty_axial_run"],
                "surface_voxel_fraction":qc["surface_voxel_fraction"],
                "neighbor_overlap_by_label":json.dumps(qc["neighbor_overlap_by_label"],sort_keys=True),
                "organ_specific_qc_json":json.dumps(qc,sort_keys=True),
                "dice_vs_existing_annotation":d,
                "candidate_status":classify_candidate(valid, valid, valid, tech),
            }
            qc_rows.append(qrow); pair_qc.append(qrow)
            selection.append(_selection_row(case_id,organ,variant,method,path,variant_hash,qc,tech,valid,d))
            if variant!="original":
                overlaps.extend(_digest_overlap(
                    case_id,organ,variant,mask,combined,label_id,affine,qc["voxel_volume_ml"]
                ))
        # Existing full-run / v5 masks are read-only comparison inputs; old checkpoint identity is unavailable.
        for source,prior_path in (
            ("previous_2k_raw",OLD_FULL_RAW/case_id/f"{organ}.nii.gz"),
            ("v5_raw",OLD_V5/"predictions"/"raw"/case_id/f"{organ}.nii.gz"),
        ):
            record={
                "case_id":case_id,"organ":organ,"source":source,
                "prior_path":str(prior_path),"current_path":str(paths["dart_raw"]),
                "prior_checkpoint_sha256":"not recorded in source output",
                "current_checkpoint_sha256":checkpoint_hash,"status":"missing",
                "prior_voxels":"","current_voxels":int((arrays["dart_raw"]>0).sum()),
                "dice_prior_vs_current":"",
            }
            if prior_path.is_file():
                old_img,old_arr=_load_ras(prior_path)
                if p1.grids_match(ct_img,old_img):
                    old_mask=old_arr>0
                    record.update(status="grid_match",prior_voxels=int(old_mask.sum()),
                                  dice_prior_vs_current=p1.dice_iou(old_mask,arrays["dart_raw"]>0)[0])
                else:
                    record["status"]="grid_mismatch"
            prior.append(record)

        # Prior v4 nnInteractive masks remain distinct candidates, with no new model call.
        for side in ("baseline_on","baseline_off"):
            nn_path=OLD_V4/"nninteractive"/case_id/organ/f"{side}.nii.gz"
            if not nn_path.is_file():
                continue
            nn_img,nn_arr=_load_ras(nn_path)
            nn_ok=p1.grids_match(ct_img,nn_img)
            if nn_ok:
                nn_mask=nn_arr>0
                qc=evaluate(nn_mask,spacing,affine,combined)
                _,tech=_stage0_check(nn_mask,organ,combined,spacing)
                binary_ok=bool(np.isin(nn_arr,(0,1)).all())
                selection.append(_selection_row(
                    case_id,organ,f"nn_{side}","nnInteractive prior v4",nn_path,"",
                    qc,tech,bool(nn_ok and binary_ok and nn_mask.any()),
                    p1.dice_iou(nn_mask,reference)[0],
                ))
            else:
                selection.append({
                    "case_id":case_id,"organ":organ,"candidate_id":f"nn_{side}",
                    "inference_method":"nnInteractive prior v4","candidate_status":"FAIL",
                    "mask_path":str(nn_path),"selection_rationale":"Prior output grid differs; not compared.",
                })

        old4=v4.get((case_id,organ),{})
        old5=v5.get((case_id,organ),{})
        comparisons.append({
            "case_id":case_id,"organ":organ,
            "v6_raw_dice":row.get("dice_raw_vs_existing",""),
            "v6_clean_dice":row.get("dice_after_vs_existing",""),
            "v5_raw_dice":old5.get("dice_raw_vs_existing",""),
            "v5_clean_dice":old5.get("dice_after_vs_existing",""),
            "v4_raw_dice":old4.get("dice_raw_vs_existing",""),
            "v4_clean_dice":old4.get("dice_after_vs_existing",""),
            "v4_nn_on_dice":old4.get("dice_nninteractive_on_vs_existing",""),
            "v4_nn_off_dice":old4.get("dice_nninteractive_off_vs_existing",""),
            "v6_raw_volume_ml":row.get("raw_volume_ml",""),
            "v5_raw_volume_ml":old5.get("raw_volume_ml",""),
            "v6_clean_volume_ml":row.get("candidate_volume_ml",""),
            "v5_clean_volume_ml":old5.get("candidate_volume_ml",""),
        })
        case_reports.append({
            "case_id":case_id,"organ":organ,"published_label_id":label_id,
            "v6_metrics":row,"candidate_qc":pair_qc,"v4_metrics":old4,"v5_metrics":old5,
            "interpretation":"Agreement with the existing annotation is not evidence of ground-truth correctness.",
        })

    _write_csv_new(output/"phase2_qc_results.csv",qc_rows,
        ["case_id","organ","candidate_id","technical_error","geometry_valid","binary_uint8","voxels",
         "volume_ml","spacing_mm","bbox_size_mm","centroid_ras_mm","components_26","component_sizes_vox",
         "occupied_axial_slices","axial_occupancy_fraction","longest_empty_axial_run",
         "surface_voxel_fraction","neighbor_overlap_by_label","organ_specific_qc_json",
         "dice_vs_existing_annotation","candidate_status"])
    selection_fields=[
        "case_id","organ","candidate_id","inference_method","checkpoint_sha256","candidate_status","mask_path",
        "volume_ml","voxel_volume_ml","n_components_26","component_sizes_vox","bbox_size_mm",
        "centroid_ras_mm","axial_occupancy_fraction","surface_voxel_fraction",
        "neighbor_overlap_by_label","stage0_technical_error","organ_specific_qc_json",
        "dice_vs_existing_annotation","selection_rationale",
    ]
    _write_csv_new(output/"candidate_selection_report.csv",selection,selection_fields)
    _write_csv_new(output/"spatial_overlap_by_label.csv",overlaps,[
        "case_id","organ","candidate_id","label_id","label_name","overlap_voxels",
        "fraction_of_candidate","overlap_volume_ml","bbox_min_ijk","bbox_max_ijk","overlap_centroid_ras_mm"])
    _write_csv_new(output/"prior_prediction_comparison.csv",prior,[
        "case_id","organ","source","prior_path","current_path","prior_checkpoint_sha256",
        "current_checkpoint_sha256","status","prior_voxels","current_voxels","dice_prior_vs_current"])
    _write_csv_new(output/"pilot_comparison_v4_v5.csv",comparisons,[
        "case_id","organ","v6_raw_dice","v6_clean_dice","v5_raw_dice","v5_clean_dice",
        "v4_raw_dice","v4_clean_dice","v4_nn_on_dice","v4_nn_off_dice",
        "v6_raw_volume_ml","v5_raw_volume_ml","v6_clean_volume_ml","v5_clean_volume_ml"])
    for report in case_reports:
        folder=output/"qc_case_reports"; folder.mkdir(exist_ok=True)
        with (folder/f"{report['case_id']}_{report['organ']}.json").open("x",encoding="utf-8") as stream:
            json.dump(report,stream,indent=2,default=_json_default)

    checkpoint=p1.MODEL_DIR/"model.safetensors"
    provenance={
        "checkpoint_sha256":_sha256(checkpoint),"checkpoint_bytes":checkpoint.stat().st_size,
        "model_directory":str(p1.MODEL_DIR),"prompts":["colon","stomach"],
        "fresh_dart_inference":True,
        "cleaning":"26-connectivity; retain components strictly > 3000 voxels",
        "nninteractive_fresh_run":"not run; no local listener was present at preflight; v4 outputs are reported separately",
        "selected_pairs":[list(x) for x in expected],
        "coordinate_convention":"RAS-canonical arrays by lossless axis permutation/flip; mask and CT grid equality checked",
        "published_label_ids":{"colon":6,"stomach":25},
        "model_assets":{},
    }
    from config import MIN_VOLUME_ML, MAX_VOLUME_ML, MAX_COMPONENTS
    provenance["existing_stage0_technical_rules"]={
        "min_volume_ml":MIN_VOLUME_ML,"max_volume_ml":MAX_VOLUME_ML,"max_components_26":MAX_COMPONENTS,
    }
    for filename in ("dart_seg.py","config.json","prompts.txt","text_bank.npz"):
        asset=p1.MODEL_DIR/filename
        if asset.is_file():
            provenance["model_assets"][filename]={"sha256":_sha256(asset),"bytes":asset.stat().st_size}
    with (output/"phase2_provenance.json").open("x",encoding="utf-8") as stream:
        json.dump(provenance,stream,indent=2)

    stage0_rules=provenance["existing_stage0_technical_rules"]
    report=[
        "P1 Phase 2 three-pair pilot",
        "Exactly three selected pairs were processed; no full P1 batch was run.",
        "Source CTs and annotations were read-only. All new files are under this v6 output root.",
        f"Fresh DART checkpoint SHA256: {provenance['checkpoint_sha256']}",
        "Published IDs: colon=6, stomach=25. The frontend category array is zero-based and stored IDs are index + 1.",
        "All technically valid candidates remain REVIEW pending expert assessment. No automated anatomy-based PASS was assigned.",
        "Existing Stage 0 technical rules were applied unchanged. No new anatomical cutoffs were introduced.",
        "Current Stage 0 limits: min volume={:.1f} mL; maximum volume={}; maximum components={}. ".format(stage0_rules["min_volume_ml"], stage0_rules["max_volume_ml"], stage0_rules["max_components_26"]),
        "DART and nnInteractive Dice values measure agreement with the existing annotations, not correctness.",
        "The prior 2K run did not record its checkpoint hash/config; the old stomach DART mask differs from the fresh one, so its cause remains unverified.",
        "Colon overlap tables report intersections with current combined labels; they do not establish which mask is wrong.",
        "No fresh nnInteractive call was made. Existing v4 baseline-on/off measurements are kept as separate prior candidates.",
        "A future viewer should keep original, DART raw/clean and optional nnInteractive masks separate and store reviewer decisions separately from source labels.",
        "",
        "Per-pair fresh results:",
    ]
    for comparison in comparisons:
        report.append(
            "{} {}: v6 raw/clean Dice={}/{}; v5 raw/clean={}/{}; v4 nn-on/off={}/{}.".format(
                comparison["case_id"], comparison["organ"], comparison["v6_raw_dice"],
                comparison["v6_clean_dice"], comparison["v5_raw_dice"], comparison["v5_clean_dice"],
                comparison["v4_nn_on_dice"], comparison["v4_nn_off_dice"],
            )
        )
    for r in base_rows:
        report.append(
            f"{r['case_id']} {r['organ']}: {r['status']}; QC={r.get('qc_status','')}; "
            f"raw/clean Dice={r.get('dice_raw_vs_existing','')}/{r.get('dice_after_vs_existing','')}."
        )
    (output/"phase2_report.txt").write_text("\n".join(report)+"\n",encoding="utf-8",newline="")
    return base_rows


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=DEFAULT_OUT)
    args=parser.parse_args(argv)
    rows=run_phase2(args.out)
    print(f"Three-pair Phase 2 run finished: {sum(r.get('status')=='ok' for r in rows)}/3; output={args.out}")
    for row in rows:
        print(f"{row['case_id']} {row['organ']}: {row['status']}; "
              f"raw/clean Dice={row.get('dice_raw_vs_existing','')}/{row.get('dice_after_vs_existing','')}")
    return 0 if all(r.get("status")=="ok" for r in rows) else 2


if __name__=="__main__":
    raise SystemExit(main())
