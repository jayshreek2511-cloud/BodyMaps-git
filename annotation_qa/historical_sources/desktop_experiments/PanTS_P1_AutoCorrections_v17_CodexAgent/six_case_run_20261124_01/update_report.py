from pathlib import Path
import json
r=Path(r'D:\PanTS_P1_AutoCorrections_v17_CodexAgent\six_case_run_20261124_01')
p=r/'run_manifest.json';m=json.loads(p.read_text(encoding='utf-8'))
reasons={'PanTS_00001826':'P2 manifest entry: suspicious original QA; raw Dice <0.50; raw/label volume ratio outside 0.8–1.25; component signal; HD95 unavailable.','PanTS_00008534':'P2 manifest entry: suspicious original QA; component signal; raw Dice 0.50–<0.70; raw/label volume ratio outside 0.8–1.25; HD95 unavailable.'}
for c in m['cases']:
 if c['case_id'] in reasons:c['selection_reason']=reasons[c['case_id']]
p.write_text(json.dumps(m,indent=2),encoding='utf-8')
rp=r/'six_case_report.md';t=rp.read_text(encoding='utf-8')
t=t.replace('See `qc/source_mask_metrics.csv` for volume, 26-connected components, largest-component fraction, pairwise Dice agreement, combined-label overlap, and CT-edge contact. These are technical descriptors.', 'See `qc/source_mask_metrics.csv` for volume, 26-connected components, largest-component fraction, pairwise Dice agreement, combined-label overlap (counts exclude background label 0 and the target label), and CT-edge contact. These are technical descriptors.')
t=t.replace('- **PanTS_00008534 / colon (P2):** The agent could not confidently distinguish colon from adjacent small bowel near scan edge; stopped at 0 prompts.', '- **PanTS_00008534 / colon (P2):** The agent could not confidently distinguish colon from adjacent small bowel near scan edge; stopped at 0 prompts. Its P2 manifest reason included suspicious QA, component signal, raw Dice 0.50–<0.70 and volume ratio outside 0.8–1.25 (HD95 unavailable).')
t=t.replace('- **PanTS_00001826 / stomach (P2):** Adjacent gas-containing structures prevented confident stomach tracing; stopped at 0 prompts.', '- **PanTS_00001826 / stomach (P2):** Adjacent gas-containing structures prevented confident stomach tracing; stopped at 0 prompts. Its P2 manifest reason included suspicious QA, raw Dice <0.50, volume ratio outside 0.8–1.25 and component signal (HD95 unavailable).')
rp.write_text(t,encoding='utf-8')
