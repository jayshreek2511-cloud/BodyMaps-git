import json
import math
import shutil
import time
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import SimpleITK as sitk
from scipy import ndimage as ndi
from skimage.measure import marching_cubes
from p3_qc import aligned_mask, dice

root = Path('.v18-synthetic-mcp-run')
experiment = Path('D:/PanTS_P1_AutoCorrections_v18_ControlValidation')
dest = experiment/'P1_REVIEW_REQUIRED'
historical = Path('D:/PanTS_P1_AutoCorrections_v16_nninteractive/complete_run/cases')
cases = json.loads(r'''[{"id":"PanTS_00005444","organ":"stomach","ct":"D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00005444/ct.nii.gz","mask":"D:/PanTS_data/dart_candidate_full_2068_v1/raw/PanTS_00005444/stomach.nii.gz","ann":"D:/PanTS_data/labels/PanTS_00005444/segmentations/stomach.nii.gz","center":[35,291,354],"focus":[110,294,248],"method":"nnInteractive correction","final":"trial01","coverage":"186 slices, 0.8 mm axial spacing. The superior acquisition edge intersects stomach in both masks. Most of the small annotation lies inside DartSeg, indicating likely under-labeling within the acquired scan. Coverage limits whole-organ assessment but does not explain the 17.63-fold in-field discrepancy. Distal stomach–duodenum boundary remains uncertain.","reason":"Negative scribble through detached gas foreground inferior to the main gastric contour. Orthogonal views show removal of detached pockets and preservation of the dominant shape. One component retained without conventional cleanup. Possible distal extension remains for review.","prompts":[{"axis":0,"positive":false,"points":[[110,290,244],[110,291,246],[110,292,248]],"wall_seconds":1.022,"result":["prompt #1: negative scribble in axis0=110, 5 px long\nline: 100% inside the current mask; intensity along the line median -953 (5-95%: -957 to -940)\nchange: +2,937 / -4,160 voxels\n277,947 voxels (81 ml)\nbbox (half-open): axis0 0-85, axis1 243-339, axis2 234-433\nconnected components: 1\nintensity inside: median 25 (5-95%: -60 to 86)\ntouches image border at axis0=0"],"mcp_seconds":0.45,"stage":"trial01","status":"retained","reason":"Detached gas pocket separated from the main stomach and overlapping lung labels. Verified its separation on three planes."}],"captures":[80,81,82,83,84,85,86]},{"id":"PanTS_00002532","organ":"colon","ct":"D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00002532/ct.nii.gz","mask":"D:/PanTS_data/dart_candidate_full_2068_v1/raw/PanTS_00002532/colon.nii.gz","ann":"D:/PanTS_data/labels/PanTS_00002532/segmentations/colon.nii.gz","center":[95,177,325],"focus":[72,186,353],"method":"Unchanged","final":"initial","coverage":"234 slices, 0.8 mm axial spacing. Raw and annotation touch the inferior acquisition edge. The full colon course cannot be inferred from this scan.","reason":"Targeted the posterior gas pocket separated from an adjacent tagged lumen by a visible tissue plane. Substantial overlap with both lung labels supports review of non-target gas, but the anatomy and labels near these interfaces are ambiguous. The trial removed the target and also made broad additions and removals, including loss of inferior edge foreground. Preserved the raw mask. Severe non-target overlap and excessive volume remain unresolved.","prompts":[{"axis":0,"positive":false,"points":[[72,178,340],[72,181,353],[72,184,366]],"wall_seconds":2.601,"result":["prompt #1: negative scribble in axis0=72, 27 px long\nline: 100% inside the current mask; intensity along the line median -988 (5-95%: -999 to -933)\nchange: +258,114 / -923,006 voxels\n766,764 voxels (453 ml)\nbbox (half-open): axis0 23-228, axis1 147-292, axis2 94-406\nconnected components: 10 (largest 71%; sizes 544,297, 222,213, 211, 16, 9, ...)\nintensity inside: median -980 (5-95%: -999 to -151)\nwarning: axis2: empty slices inside the object at 219-326 (object split along axis2)"],"mcp_seconds":2.07,"stage":"trial01","status":"rejected","reason":"Negative scribble in the posterior pocket using the visible tissue plane and non-target label overlap. Broad changes beyond that pocket made this unreliable."}],"captures":[89,90,91,92,93,94,95]},{"id":"PanTS_00003091","organ":"colon","ct":"D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00003091/ct.nii.gz","mask":"D:/PanTS_data/dart_candidate_full_2068_v1/raw/PanTS_00003091/colon.nii.gz","ann":"D:/PanTS_data/labels/PanTS_00003091/segmentations/colon.nii.gz","center":[70,119,333],"focus":[70,100,320],"method":"Unchanged","final":"initial","coverage":"200 slices, 0.8 mm axial spacing. Both masks meet the inferior boundary, which truncates the colon. Large unsegmented gas-filled spaces remain within the acquired slab.","reason":"Two independently seeded positive scribbles filled the candidate lumen but also erased existing foreground and increased fragmentation. The gas interfaces and severe lung-label overlap prevent confidence in wholesale filling. Preserved raw components and the in-field baseline. Missing anatomy and non-target overlap remain unresolved.","prompts":[{"axis":0,"positive":true,"points":[[70,92,292],[70,101,314],[70,112,341]],"wall_seconds":2.707,"result":["prompt #1: positive scribble in axis0=70, 50 px long\nline: 0% inside the current mask; intensity along the line median -975 (5-95%: -1000 to -946)\nchange: +2,191,015 / -748,650 voxels\n3,821,896 voxels (1.15e+03 ml)\nbbox (half-open): axis0 0-196, axis1 61-310, axis2 46-458\nconnected components: 52 (largest 99%; sizes 3,801,516, 17,158, 1,698, 638, 166, ...)\nintensity inside: median -989 (5-95%: -1000 to -641)\ntouches image border at axis0=0\nwarning: axis1: area jumps 66 -> 5790 voxels between slices 61 and 62"],"mcp_seconds":2.67,"stage":"trial01","status":"rejected","reason":"Long line in a visible in-field candidate lumen adjoining tagged content. Recovered local foreground but erased neighboring existing contour and increased fragmentation."},{"axis":0,"positive":true,"points":[[70,69,315],[70,73,331],[70,78,345]],"wall_seconds":2.837,"result":["prompt #1: positive scribble in axis0=70, 31 px long\nline: 0% inside the current mask; intensity along the line median -982 (5-95%: -1000 to -958)\nchange: +2,554,036 / -435,326 voxels\n4,498,241 voxels (1.35e+03 ml)\nbbox (half-open): axis0 0-196, axis1 59-310, axis2 44-458\nconnected components: 33 (largest 99%; sizes 4,442,534, 51,071, 1,455, 1,147, 966, ...)\nintensity inside: median -988 (5-95%: -1000 to -514)\ntouches image border at axis0=0\nwarning: axis1: area jumps 487 -> 7565 voxels between slices 61 and 62"],"mcp_seconds":2.78,"stage":"trial02","status":"rejected","reason":"Independent shorter anterior line from the raw mask, closer to tagged content. Still caused large global changes and increased fragmentation."}],"captures":[98,99,100,101,102,105,106]},{"id":"PanTS_00000950","organ":"stomach","ct":"D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00000950/ct.nii.gz","mask":"D:/PanTS_data/dart_candidate_full_2068_v1/raw/PanTS_00000950/stomach.nii.gz","ann":"D:/PanTS_data/labels/PanTS_00000950/segmentations/stomach.nii.gz","center":[45,101,150],"focus":[51,101,150],"method":"Unchanged","final":"initial","coverage":"52 axial slices at 1.5 mm. Both masks intersect the inferior acquisition edge. The stomach remains visible at the last slice, so full stomach volume cannot be assessed.","reason":"The visible single component follows a plausible gastric contour on the reviewed planes. Noise and the inferior cut limit interpretation of disagreement; no localized correction was justified and no off-scan reconstruction was attempted.","prompts":[],"captures":[109,110,111]}]''')

def slices_of(mask):
    return tuple(slice(int(v.min()),int(v.max())+1) for v in np.nonzero(mask))

def metrics(mask, spacing):
    voxel_count = int(mask.sum())
    counts = {}
    if voxel_count:
        crop = mask[slices_of(mask)]
        for connectivity, rank in ((6,1),(26,3)):
            label, n = ndi.label(crop,structure=ndi.generate_binary_structure(3,rank))
            counts[f'components_{connectivity}'] = n
            counts[f'largest_component_voxels_{connectivity}'] = int(np.bincount(label.ravel())[1:].max())
    faces = {}
    for axis in range(3):
        faces[f'axis{axis}_min'] = int(np.take(mask,0,axis=axis).sum())
        faces[f'axis{axis}_max'] = int(np.take(mask,-1,axis=axis).sum())
    return dict(voxels=voxel_count,volume_ml=voxel_count*math.prod(spacing)/1000,boundary_faces_voxels=faces,**counts)

def visuals(out, ct, masks, spacing, center, focus, orient):
    colors = ['#74d7fa','#ffcb4a','#b49cf7','#5ce1ab']
    bounds = [slices_of(mask) for mask in masks.values()]
    limits = [slice(max(0,min(s[i].start for s in bounds)-10),
                    min(ct.shape[i],max(s[i].stop for s in bounds)+10)) for i in range(3)]
    for name, point in [('comparison_2d',center),('focused_comparison_2d',focus)]:
        fig, axes = plt.subplots(len(masks),3,figsize=(12,2.7*len(masks)),layout='constrained',squeeze=False)
        for row, (label,mask) in enumerate(masks.items()):
            for axis, ax in enumerate(axes[row]):
                selectors = list(limits)
                selectors[axis] = point[axis]
                if name.startswith('focused'):
                    for i in range(3):
                        if i != axis:
                            selectors[i] = slice(max(0,point[i]-60),min(ct.shape[i],point[i]+61))
                selectors = tuple(selectors)
                dims = [i for i in range(3) if i!=axis]
                extent = [selectors[dims[1]].start,selectors[dims[1]].stop,
                          selectors[dims[0]].stop,selectors[dims[0]].start]
                ax.imshow(ct[selectors],cmap='gray',vmin=-250,vmax=250,extent=extent,
                          aspect=spacing[dims[0]]/spacing[dims[1]])
                cut = mask[selectors]
                if cut.any():
                    ax.contour(cut,levels=[.5],colors=[colors[row]],linewidths=1,extent=extent,origin='upper')
                ax.set_title(f"{label} | {('axial','coronal','sagittal')[axis]} {point[axis]}",fontsize=9)
                ax.set_xlabel(f'axis {dims[1]} index',fontsize=8)
                ax.set_ylabel(f'axis {dims[0]} index',fontsize=8)
        fig.suptitle(f'{out.name} | CT array orientation {orient} (XYZ)')
        fig.savefig(out/f'{name}.png',dpi=130)
        plt.close(fig)
    fig = plt.figure(figsize=(10,3*len(masks)),layout='constrained')
    for row, (label,mask) in enumerate(masks.items()):
        crop=mask[tuple(limits)]
        padded=np.pad(crop,1)
        verts, triangles, _, _ = marching_cubes(padded,level=.5,spacing=spacing,step_size=2)
        origin=np.array([r.start-1 for r in limits])*spacing
        verts += origin
        for col, (elev,azim) in enumerate(((14,-95),(62,38))):
            ax=fig.add_subplot(len(masks),2,row*2+col+1,projection='3d')
            ax.plot_trisurf(verts[:,2],verts[:,1],triangles,verts[:,0],color=colors[row],
                            linewidth=0,antialiased=False)
            for setter,i in [(ax.set_xlim,2),(ax.set_ylim,1),(ax.set_zlim,0)]:
                setter(limits[i].start*spacing[i],limits[i].stop*spacing[i])
            ax.set_box_aspect([(limits[i].stop-limits[i].start)*spacing[i] for i in (2,1,0)])
            ax.view_init(elev=elev,azim=azim)
            ax.set_axis_off()
            ax.set_title(label,fontsize=10)
    fig.suptitle('Matched 3D surfaces | REVIEW_REQUIRED')
    fig.savefig(out/'comparison_3d.png',dpi=125)
    plt.close(fig)

def run_case(case):
    case_id=case['id']
    work=root/'p1'/case_id[-5:]
    out=dest/f"{case_id}_{case['organ']}_REVIEW_REQUIRED"
    out.mkdir()
    source={ 'annotation': Path(case['ann']), 'initial':Path(case['mask'])}
    old=historical/f"{case_id}_{case['organ']}"/'masks'/'nninteractive_refined.nii.gz'
    if old.is_file():
        source['v16']=old
    for prompt in case['prompts']:
        source[prompt['stage']]=work/prompt['stage']/'ct_instances.nii.gz'
    source['final']=source[case['final']]
    names=dict(annotation='original_pants_annotation.nii.gz',initial='initial_dartseg.nii.gz',
               v16='v16_nninteractive_prediction.nii.gz',final='final_v18_REVIEW_REQUIRED.nii.gz')
    names.update({p['stage']:f"{p['stage']}_{p['status']}_REVIEW_REQUIRED.nii.gz" for p in case['prompts']})
    for key,path in source.items():
        shutil.copy2(path,out/names[key])
    capture_dir=out/'mcp_review_views'
    capture_dir.mkdir()
    for i in case['captures']:
        p=next((root/'renders').glob(f'{i:04d}_*.png'))
        shutil.copy2(p,capture_dir/p.name)
    ref=sitk.ReadImage(case['ct'])
    orientation=sitk.DICOMOrientImageFilter.GetOrientationFromDirectionCosines(ref.GetDirection())
    spacing=tuple(reversed(ref.GetSpacing()))
    masks={key:aligned_mask(path,ref) for key,path in source.items() if key!='final'}
    masks['final']=masks[case['final']]
    annotation=masks['annotation']
    initial=masks['initial']
    stages={}
    for key,mask in masks.items():
        stages[key]=dict(**metrics(mask,spacing),dice_vs_original_annotation=dice(mask,annotation),
            dice_vs_initial=dice(mask,initial),added_voxels=int((mask&~initial).sum()),
            removed_voxels=int((initial&~mask).sum()),non_target_overlap_voxels={})
    union=np.zeros_like(initial)
    skipped={}
    for path in sorted(source['annotation'].parent.glob('*.nii.gz')):
        if path==source['annotation']:
            continue
        try:
            neighbor=aligned_mask(path,ref)
        except ValueError as exc:
            skipped[path.name]=str(exc)
            continue
        union |= neighbor
        for key,mask in masks.items():
            stages[key]['non_target_overlap_voxels'][path.name.removesuffix('.nii.gz')]=int((mask&neighbor).sum())
    for key,mask in masks.items():
        stages[key]['non_target_union_overlap_voxels']=int((mask&union).sum())
    selected={'PanTS annotation':annotation,'Raw DartSeg':initial}
    if 'v16' in masks:
        selected['Historical v16']=masks['v16']
    selected['Final v18 candidate']=masks['final']
    visuals(out,sitk.GetArrayViewFromImage(ref),selected,spacing,case['center'],case['focus'],orientation)
    result=dict(case_id=case_id,organ=case['organ'],status='REVIEW_REQUIRED',method=case['method'],
                coverage=case['coverage'],reason=case['reason'],ct_orientation_xyz=orientation,
                ct_shape_zyx=list(reversed(ref.GetSize())),ct_spacing_zyx_mm=spacing,
                sources={key:str(p) for key,p in source.items()},stages=stages,skipped_non_target_labels=skipped,
                mcp_prompt_seconds=sum(p['mcp_seconds'] for p in case['prompts']))
    (out/'qc_metrics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    (out/'prompt_history.json').write_text(json.dumps(dict(status='REVIEW_REQUIRED',
        coordinates='MCP voxel order [axis0, axis1, axis2]',
        timing='MCP elapsed seconds include inference and response handling. Client wall seconds also recorded.',
        reason=case['reason'],prompts=case['prompts']),indent=2),encoding='utf-8')
    return result

def summary_line(item):
    initial=item['stages']['initial']
    final=item['stages']['final']
    hist=item['stages'].get('v16',{})
    return (f"| {item['case_id']} | {item['organ']} | {item['method']} | "
            f"{initial['volume_ml']:.2f} → {final['volume_ml']:.2f} | "
            f"{initial['dice_vs_original_annotation']:.4f} → {final['dice_vs_original_annotation']:.4f} | "
            f"{hist.get('volume_ml',float('nan')):.2f} | {final['components_6']} / {final['components_26']} | "
            f"{final['added_voxels']:,} / {final['removed_voxels']:,} | "
            f"{item['mcp_prompt_seconds']:.2f} |")

def main():
    dest.mkdir(exist_ok=True)
    if (dest/'comparison.json').exists():
        raise FileExistsError(dest/'comparison.json')
    results=[]
    for case in cases:
        saved = dest/f"{case['id']}_{case['organ']}_REVIEW_REQUIRED"/'qc_metrics.json'
        result = json.loads(saved.read_text(encoding='utf-8')) if saved.is_file() else run_case(case)
        results.append(result)
        print(summary_line(result).replace('→', 'to'),flush=True)
    elapsed=round(time.time()-1795518661634/1000,1)
    data=dict(status='REVIEW_REQUIRED',total_experiment_wall_seconds=elapsed,cases=results)
    (dest/'comparison.json').write_text(json.dumps(data,indent=2),encoding='utf-8')
    report=[
        '# P1 comparison', '', 'All candidates are REVIEW_REQUIRED.', '',
        f'Experiment wall time through QC and rendering was {elapsed:.1f} seconds. Prompt timing includes MCP handling.',
        'Dice measures agreement with the existing annotation. Non-target overlap is label agreement and can include annotation conflicts.', '',
        '| Case | Organ | Final action | Volume initial → final (mL) | Dice initial → final | v16 volume (mL) | Final components 6 / 26 | Added / removed | MCP prompt s |',
        '|---|---|---|---:|---:|---:|---:|---:|---:|',
        *(summary_line(item) for item in results),
    ]
    for result in results:
        report += ['', f"## {result['case_id']} — {result['organ']}", '', result['coverage'], '',result['reason'],'']
        for stage, stats in result['stages'].items():
            report.append(f"- **{stage}**. Dice {stats['dice_vs_original_annotation']:.4f}, initial-to-stage Dice {stats['dice_vs_initial']:.4f}, "
                          f"{stats['components_6']} / {stats['components_26']} components, and {stats['non_target_union_overlap_voxels']:,} voxels overlapping the union of non-target labels.")
    (dest/'comparison_report.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
    consolidated=[
        '# v18 ControlValidation summary','','All retained candidates are REVIEW_REQUIRED.','',
        '| Phase | Case | Retained action | Rejected trials and outstanding issues |','|---|---|---|---|',
        '| P4 | PanTS_00002628 stomach | Unchanged | Junction boundaries for review |',
        '| P4 | PanTS_00004170 colon | Unchanged | Endpoint convention and flexures for review |',
        '| P3 | PanTS_00003360 stomach | Conventional cleanup, three detached voxels | Negative-point trial rejected for broad changes |',
        '| P3 | PanTS_00007350 colon | Unchanged | No focal correction justified |',
        '| P2 | PanTS_00001826 stomach | Conventional cleanup, nine components to one | Two partial negative trials rejected as final; inferior truncation and dominant contour uncertainty remain |',
        '| P2 | PanTS_00008534 colon | nnInteractive partial correction of visible left-colon gap | Negative trial rejected for right-sided extension; right-sided overlap and inferior truncation remain |',
    ]
    for result in results:
        rejected=sum(p['status']=='rejected' for case in cases if case['id']==result['case_id'] for p in case['prompts'])
        consolidated.append(f"| P1 | {result['case_id']} {result['organ']} | {result['method']} | {rejected} rejected; {result['coverage']} |")
    consolidated += ['', 'Across ten cases, two retained candidates used nnInteractive corrections, two used conventional cleanup, and six preserved the raw mask. A retained correction addresses a localized finding; residual anatomical uncertainty is documented in the phase reports.', '',
                     '- [P4 QC](../P4_REVIEW_REQUIRED/comparison.json)',
                     '- [P3 QC](../P3_REVIEW_REQUIRED/comparison.json)',
                     '- [P2 QC](../P2_REVIEW_REQUIRED/comparison.json)',
                     '- [P1 comparison](comparison_report.md)']
    (dest/'consolidated_P4_to_P1.md').write_text('\n'.join(consolidated)+'\n',encoding='utf-8')
    print('Total experiment seconds',elapsed,flush=True)

if __name__=='__main__':
    main()
