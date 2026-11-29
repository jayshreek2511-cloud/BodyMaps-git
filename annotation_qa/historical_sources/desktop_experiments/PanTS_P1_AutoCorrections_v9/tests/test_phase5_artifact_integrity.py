import csv, json
from pathlib import Path
ROOT=Path(r'D:\PanTS_P1_AutoCorrections_v9')
def rows(name):
    with (ROOT/name).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))
def test_mapping_matrix_has_all_published_ids_and_reports_legacy_shifts():
    data=rows('label_mapping_audit.csv')
    assert len(data)==28
    assert [int(r['published_id']) for r in data]==list(range(1,29))
    assert all(int(r['nninteractive_backend_id'])==int(r['published_id']) for r in data)
    assert all(int(r['nninteractive_frontend_id'])==int(r['published_id']) for r in data)
    assert 0 not in {int(r['published_id']) for r in data}
    mismatches={r['organ']:(int(r['published_id']),int(r['bodymaps_git_backend_viewer_id'])) for r in data if int(r['published_id'])!=int(r['bodymaps_git_backend_viewer_id'])}
    assert mismatches=={'postcava':(22,23),'prostate':(23,24),'spleen':(24,25),'stomach':(25,26),'superior_mesenteric_artery':(26,27),'veins':(27,28),'pancreatic_lesion':(28,22)}
def test_candidate_run_rows_are_unique_and_counts_reconcile():
    data=rows('candidate_run_metrics_readonly.csv')
    assert len(data)==2068
    assert len({(r['case_id'],r['organ']) for r in data})==2068
    counts={(o,s):sum(r['organ']==o and r['status']==s for r in data) for o in ('colon','stomach') for s in ('ok','prediction_empty','grid_mismatch','ct_unavailable')}
    assert counts=={('colon','ok'):1555,('colon','prediction_empty'):52,('colon','grid_mismatch'):29,('colon','ct_unavailable'):28,('stomach','ok'):325,('stomach','prediction_empty'):31,('stomach','grid_mismatch'):33,('stomach','ct_unavailable'):15}
def test_remaining_manifest_excludes_pilots_and_is_pair_unique():
    data=rows('remaining_p1/remaining_p1_manifest.csv')
    pairs={(r['case_id'],r['organ']) for r in data}
    assert len(data)==len(pairs)==962
    assert not {('PanTS_00005444','stomach'),('PanTS_00002532','colon'),('PanTS_00003091','colon')} & pairs
def test_source_hash_snapshot_is_unchanged():
    before=json.loads((ROOT/'source_hashes_phase5_before.json').read_text(encoding='utf-8'))
    after=json.loads((ROOT/'source_hashes_phase5_after.json').read_text(encoding='utf-8'))
    assert before==after
    check=(ROOT/'source_hash_check_phase5.txt').read_text(encoding='utf-8')
    assert 'changed_count=0' in check
    qc=rows('candidate_qc_v9_assessment.csv')
    assert len(qc)==15
    assert all(r['p1_qc_v9_status']!='PASS' for r in qc)
