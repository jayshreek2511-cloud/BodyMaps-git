import fs from "node:fs/promises";
import { Presentation, PresentationFile } from "file:///C:/Program%20Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1119-907-0_26.1119.907.0_x64__3k8sg7r9htsxt/dependencies/node/node_modules/@oai/artifact-tool/dist/artifact_tool.mjs";
const OUT="D:/PanTS_P1_AutoCorrections_v14/reports/.pptx_build";
const ROOT="D:/PanTS_P1_AutoCorrections_v14";
await fs.mkdir(OUT,{recursive:true});
const p=Presentation.create({slideSize:{width:1280,height:720}});
const C={navy:"#102A43",blue:"#176B87",ink:"#172B4D",muted:"#52606D",paper:"#F6F8FA",white:"#FFFFFF",orange:"#E07A28",cyan:"#00A6A6",red:"#D64545",line:"#D9E2EC"};
function box(slide,x,y,w,h,text,size,color=C.ink,bold=false){const s=slide.shapes.add({geometry:"textbox",position:{left:x,top:y,width:w,height:h},fill:"none",line:{style:"solid",fill:"none",width:0}});s.text=text;s.text.style={fontFamily:"Arial",fontSize:`${size}pt`,color,bold,verticalAlignment:"middle",wrap:true};return s;}
function base(title,kicker="PHASE 6.8 | FOUR-CASE PILOT"){const s=p.slides.add();s.background.fill=C.paper;box(s,58,26,1160,24,kicker,11,C.blue,true);box(s,58,58,1160,54,title,30,C.navy,true);const rule=s.shapes.add({geometry:"rect",position:{left:58,top:120,width:1164,height:2},fill:C.line,line:{style:"solid",fill:"none",width:0}});box(s,58,682,1160,18,"DART-Seg candidate comparison | All cases remain anatomically unreviewed",9,C.muted,false);return s;}
function addImage(s,file,x,y,w,h,alt){const bytes=fs.readFile(file);return bytes.then(b=>s.images.add({blob:b.buffer.slice(b.byteOffset,b.byteOffset+b.byteLength),contentType:"image/png",alt,fit:"contain",position:{left:x,top:y,width:w,height:h}}));}
// 1 Cover
let s=p.slides.add();s.background.fill=C.navy;box(s,76,76,1128,30,"PHASE 6.8  |  PROFESSOR REVIEW",14,"#80D6D0",true);box(s,76,170,1050,118,"Four-case segmentation\ncomparison",40,C.white,true);box(s,80,340,1030,94,"Existing annotations and fresh DART-Seg candidates\nTwo stomach cases and two colon cases",21,"#D9E2EC",false);box(s,80,580,1050,48,"Evidence package prepared 23 November 2026",13,"#B8C7D9",false);
// 2 Scope
s=base("Scope and evidence");box(s,70,153,1090,40,"Four selected case-organ pairs from the Phase 6.7 pilot",21,C.ink,true);box(s,78,212,1085,138,"- Reused v13 raw and cleaned DART-Seg masks; no inference or nnInteractive refinement was run.\n- Compared original, raw and cleaned masks after RAS axis reorientation only.\n- All 20 CT/reference/combined/raw/clean grid checks matched at affine tolerance 1e-4; no resampling.\n- Source-file hashes were unchanged across the audit.",17,C.ink,false);box(s,78,397,1085,108,"Spatial-unit metadata is incomplete: CTs declare millimeters, stomach references declare millimeters, while colon references and candidate masks report unknown units. Voxel counts are primary; candidate physical volumes are omitted where units are unknown.",16,C.muted,false);box(s,78,556,1085,62,"Dice and IoU quantify agreement with the existing annotation. They do not establish anatomical correctness.",17,C.red,true);
// 3 Quantitative table
s=base("Measured comparison");const headers=["Case / organ","Reference / raw / clean voxels","Dice raw / clean","Components ref / raw / clean","Cleanup removed"];
const rows=[
["00950 / stomach","7,482 / 20,343 / 20,343","0.401 / 0.401","1 / 1 / 1","0"],
["01802 / stomach","178,265 / 354,207 / 354,142","0.669 / 0.669","25 / 3 / 1","65"],
["03049 / colon","18,206 / 51,582 / 51,022","0.432 / 0.436","1 / 7 / 1","560"],
["01026 / colon","1,716,506 / 2,044,308 / 2,043,393","0.797 / 0.798","35 / 20 / 1","915"]];
const xs=[68,278,525,710,1008], ws=[200,236,176,286,190];
headers.forEach((t,i)=>box(s,xs[i],154,ws[i],48,t,13,C.blue,true));
rows.forEach((r,ri)=>{const y=218+ri*82; s.shapes.add({geometry:"rect",position:{left:64,top:y-4,width:1156,height:68},fill:ri%2?"#FFFFFF":"#EAF0F5",line:{style:"solid",fill:"none",width:0}});r.forEach((t,i)=>box(s,xs[i],y,ws[i],56,t,14,C.ink,i===0));});
box(s,72,566,1120,66,"Cleanup is the existing rule only: 26-connected components of 3,000 voxels or fewer are removed; larger components are retained. No additional cleanup was applied.",15,C.muted,false);
// 4-7 case evidence slides
const cases=[
{ id:"PanTS_00000950", organ:"Stomach", vox:"7,482 reference | 20,343 raw | 20,343 clean", dice:"Dice raw/clean 0.401 / 0.401; 1 / 1 / 1 components", note:"Candidate contains 2 liver, 17 pancreas and 2 spleen ID-coinciding voxels in the combined map. Mechanical overlap only; not anatomical adjudication."},
{ id:"PanTS_00001802", organ:"Stomach", vox:"178,265 reference | 354,207 raw | 354,142 clean", dice:"Dice raw/clean 0.669 / 0.669; 25 / 3 / 1 components", note:"Cleanup removed 65 voxels. Raw non-target ID coincidences: 10,136 duodenum and 6,256 liver. These counts do not establish leakage."},
{ id:"PanTS_00003049", organ:"Colon", vox:"18,206 reference | 51,582 raw | 51,022 clean", dice:"Dice raw/clean 0.432 / 0.436; 1 / 7 / 1 components", note:"Cleanup removed 560 voxels. No raw candidate voxels coincided with non-target IDs in the combined map; absence of ID overlap is not proof of anatomical accuracy."},
{ id:"PanTS_00001026", organ:"Colon", vox:"1,716,506 reference | 2,044,308 raw | 2,043,393 clean", dice:"Dice raw/clean 0.797 / 0.798; 35 / 20 / 1 components", note:"Cleanup removed 915 voxels. Raw non-target ID coincidences: 29 duodenum and 4 liver. Mechanical overlap only; not anatomical adjudication."}
];
for(const c of cases){s=base(`${c.id} | ${c.organ}`,"CASE REVIEW  |  ORIGINAL CYAN  |  RAW RED  |  CLEANED ORANGE");await addImage(s,`${ROOT}/figures/${c.id}_${c.organ.toLowerCase()}/full_extent_3x3.png`,62,144,785,500,`${c.id} multi-plane CT and candidate comparison`);box(s,873,168,334,46,"Measured",19,C.blue,true);box(s,873,222,334,104,c.vox,15,C.ink,false);box(s,873,330,334,94,c.dice,15,C.ink,false);box(s,873,433,334,156,c.note,14,C.muted,false);}
// 8 conclusion
s=base("What the pilot supports");box(s,76,158,1110,72,"The four pairs are technically comparable on a common voxel grid after lossless axis reorientation.",21,C.ink,true);box(s,82,260,1090,144,"- Dice is highest for case 01026 and lower for the other three, but agreement is not ground truth.\n- Cleanup changes Dice only slightly; it reduces component count in three cases and leaves case 00950 at one component.\n- Neighbor-label counts identify encoded-label intersections only; CT review is required to assess anatomy.\n- No case has been marked corrected, approved or clinically validated.",17,C.ink,false);box(s,82,467,1088,102,"Requested next step: independent expert review of the aligned CT overlays, with explicit notes on missed anatomy, extra tissue, boundaries, fragmentation and uncertainty.",17,C.blue,true);box(s,82,598,1088,42,"No nnInteractive prompts were run because anatomically established prompt coordinates were unavailable.",14,C.muted,false);
for(let i=0;i<p.slides.items.length;i++){const slide=p.slides.items[i];const blob=await p.export({slide,format:"png",scale:1});await fs.writeFile(`${OUT}/slide-${String(i+1).padStart(2,"0")}.png`,new Uint8Array(await blob.arrayBuffer()));}
const draft=await PresentationFile.exportPptx(p);await draft.save(`${OUT}/candidate.pptx`);console.log(`draft slides=${p.slides.items.length}`);

