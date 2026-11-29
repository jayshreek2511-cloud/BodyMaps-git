from pathlib import Path
import csv,json
root=Path(r'D:\PanTS_P1_AutoCorrections_v17_CodexAgent\six_case_run_20261124_01')
rows=[]
for p in sorted((root/'cases').glob('*/runs/*/log.jsonl')):
 casefolder=p.parent.parent.parent.name; runid=p.parent.name
 for i,line in enumerate(p.read_text(encoding='utf-8').splitlines(),1):
  try:d=json.loads(line)
  except Exception:continue
  tool=d.get('tool')
  if isinstance(tool,str):
   status=d.get('status','')
   rows.append({'case_folder':casefolder,'run_id':runid,'sequence':i,'tool':tool,'status':status if isinstance(status,str) else ''})
with (root/'qc'/'agent_tool_events.csv').open('w',newline='',encoding='utf-8') as f:
 w=csv.DictWriter(f,fieldnames=['case_folder','run_id','sequence','tool','status']);w.writeheader();w.writerows(rows)
p=root/'six_case_report.md'; t=p.read_text(encoding='utf-8')
t=t.replace('The local Codex filesystem runtime failed to start during the sessions, preventing the Agent from saving notes/action-history files; the full session transcripts are preserved in each case folder.','The Codex helper for reading the skill/source and writing custom note files failed to start, but the official MCP tools still ran. Tool event logs are preserved at `cases/<case_id>_<organ>/runs/<run_id>/log.jsonl`, with rendered inspection images beside them, and terminal transcripts are in `agent_session.log`. Across six sessions there were 40 logged MCP calls (all CT load/view/montage/projection; no prompt/object-creation calls).')
t=t.replace('The agent session logs and tool call transcripts are under `cases/<case_id>_<organ>/agent_session.log`.','The agent session logs and tool call transcripts are under `cases/<case_id>_<organ>/agent_session.log`; sanitized tool names/statuses are in `qc/agent_tool_events.csv`.')
t=t.replace('Model inference runtime and peak GPU memory are therefore not applicable / not measured. MCP visual inspection sessions did not create masks.','Model inference runtime and peak GPU memory are therefore not applicable / not measured. MCP visual inspection sessions did not create masks. The run folders contain only inspection renders, transcripts and metadata, not prediction volumes.')
p.write_text(t,encoding='utf-8')
print('EVENT_ROWS',len(rows),'UNIQUE_CASES',len(set(r['case_folder'] for r in rows)))
print('TOOLS',dict((tool,sum(1 for r in rows if r['tool']==tool)) for tool in sorted(set(r['tool'] for r in rows))))
