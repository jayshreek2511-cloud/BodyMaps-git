from pathlib import Path
import csv, json, math, textwrap
from datetime import date
from docx import Document
from docx.shared import Inches,Pt,RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT,WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER,TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle,Image,PageBreak,KeepTogether

ROOT=Path(r"D:\PanTS_P1_AutoCorrections_v14");REPORTS=ROOT/"reports";FIG=ROOT/"figures"
DOCX=REPORTS/"professor_report.docx";PDF=REPORTS/"professor_report.pdf"

with (REPORTS/"four_case_findings.csv").open(encoding="utf-8-sig",newline="") as f: rows=list(csv.DictReader(f))
if len(rows)!=4:raise ValueError("Expected exactly four case rows.")
def fnum(v,n=3):
 try:return f"{float(v):,.{n}f}"
 except:return "not available"
def short(r):
 return [r["case_id"],r["organ"],f"{int(r['reference_voxels']):,}/{int(r['raw_voxels']):,}/{int(r['clean_voxels']):,}",f"{float(r['dice_raw']):.3f}/{float(r['dice_clean']):.3f}",f"{r['components_ref_26']}/{r['components_raw_26']}/{r['components_clean_26']}"]
title="Pilot Evaluation of Automated Stomach and Colon Annotation Correction in the PanTS Dataset Using DartSeg"
cases=[("PanTS_00000950","stomach"),("PanTS_00001802","stomach"),("PanTS_00003049","colon"),("PanTS_00001026","colon")]
def set_cell_shading(cell,fill):
 tcPr=cell._tc.get_or_add_tcPr();shd=OxmlElement("w:shd");shd.set(qn("w:fill"),fill);tcPr.append(shd)
def make_docx():
 d=Document();sec=d.sections[0];sec.top_margin=Inches(.62);sec.bottom_margin=Inches(.62);sec.left_margin=Inches(.68);sec.right_margin=Inches(.68)
 st=d.styles["Normal"];st.font.name="Arial";st.font.size=Pt(9.5);st.font.color.rgb=RGBColor(38,51,64);st.paragraph_format.space_after=Pt(5)
 for name,size,color in [("Heading 1",18,"17324D"),("Heading 2",13,"17324D"),("Heading 3",10,"177E89")]:
  s=d.styles[name];s.font.name="Arial";s.font.size=Pt(size);s.font.bold=True;s.font.color.rgb=RGBColor.from_string(color)
 titlep=d.add_paragraph(style="Title");titlep.alignment=WD_ALIGN_PARAGRAPH.LEFT;titlep.add_run(title);titlep.runs[0].font.name="Arial";titlep.runs[0].font.size=Pt(24);titlep.runs[0].font.color.rgb=RGBColor(23,50,77)
 p=d.add_paragraph("Phase 6.8 four-pair pilot | 23 November 2026");p.runs[0].font.size=Pt(11);p.runs[0].font.color.rgb=RGBColor(23,126,137)
 d.add_paragraph("Prepared for expert review. Automated measurements are preliminary and do not establish anatomical correctness.")
 d.add_heading("Executive summary",level=1)
 d.add_paragraph("This pilot re-examined four existing fresh DART-Seg predictions from Phase 6.7: two stomach and two colon pairs. It reused the existing raw and cleaned predictions; no inference was run and no source CT, reference annotation, combined labelmap, or v13 result was changed.")
 d.add_paragraph("All 20 CT, reference, combined-label, raw-prediction, and cleaned-prediction grid comparisons passed after lossless RAS axis reorientation at affine tolerance 1e-4. No resampling was used. Raw Dice against the existing annotations ranged from 0.401 to 0.797. Official v13 cleanup changed three pairs by removing small connected components; Dice was unchanged or increased slightly. Those changes measure agreement with the existing annotations, not correction quality.")
 d.add_paragraph("No independent expert ground truth is available. All four anatomical review statuses remain ANATOMICAL_UNREVIEWED. No new candidate was justified, and no case is presented as corrected or approved.")
 d.add_heading("Background",level=1)
 d.add_paragraph("The project investigates whether automated candidates can help identify and address possible defects in existing stomach and colon masks. Existing PanTS annotations remain the reference for agreement calculations, but they are not assumed to be error-free. This four-pair review package supports expert inspection and does not validate a correction.")
 d.add_heading("Study question and scope",level=1)
 d.add_paragraph("The question is whether existing automated candidates warrant expert review and whether the current component cleanup meaningfully changes them. The work is a four-pair demonstration only; it is not representative of the full PanTSMini cohort.")
 d.add_heading("Methods",level=1)
 d.add_paragraph("Cases were selected in the Phase 6.7 manifest from the pre-registered P1 pilot sample. Existing v13 fresh DART-Seg raw and cleaned masks were reused. The local model checkpoint and configuration hashes were re-read and recorded in reports/model_provenance.txt; weights were not loaded. V13 used selected-organ prompts and applied the documented cleanup: 26-connectivity, remove components of 3,000 voxels or fewer, retain components strictly larger than 3,000 voxels.")
 d.add_paragraph("NIfTI data were loaded with nibabel and reoriented to closest canonical RAS by axis reindexing only. Shapes and numeric affines were compared at absolute tolerance 1e-4. No interpolation or resampling was used. Binary masks were compared voxel-for-voxel. Dice and IoU are agreement metrics with the existing reference. Neighbour conflicts are counts of candidate voxels coinciding with non-target IDs in the combined labelmap and are not anatomical adjudication.")
 d.add_paragraph("Spatial-unit metadata is incomplete. CT headers declare millimeters. The two stomach reference headers declare millimeters; both colon reference headers and all raw/clean prediction headers declare unknown spatial units. Voxel counts are therefore primary; physical mask volumes are not reported for masks with unknown units. Bounding coordinates, where provided, are expressed through the numerically matched CT affine.")
 quant_heading=d.add_heading("Quantitative results",level=1);quant_heading.paragraph_format.keep_with_next=True
 t=d.add_table(rows=1,cols=5);t.alignment=WD_TABLE_ALIGNMENT.CENTER;t.style="Light Shading Accent 1"
 for c,lab in zip(t.rows[0].cells,["Case / organ","Reference/raw/clean voxels","Dice raw/clean","Components ref/raw/clean","Grid / review"]):
  c.text=lab;set_cell_shading(c,"DCE8EF")
 for r in rows:
  cells=t.add_row().cells
  vals=[r["case_id"]+" / "+r["organ"],f"{int(r['reference_voxels']):,} / {int(r['raw_voxels']):,} / {int(r['clean_voxels']):,}",f"{float(r['dice_raw']):.3f} / {float(r['dice_clean']):.3f}",f"{r['components_ref_26']} / {r['components_raw_26']} / {r['components_clean_26']}","grid pass / unreviewed"]
  for c,v in zip(cells,vals):c.text=v;c.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
 for row in t.rows:
  for cell in row.cells:
   for para in cell.paragraphs:para.paragraph_format.keep_with_next=True;para.paragraph_format.keep_together=True
 d.add_paragraph("Raw-to-reference and cleaned-to-reference voxel-count ratios were 2.719/2.719, 1.987/1.986, 2.833/2.802, and 1.191/1.190, respectively. These ratios use aligned voxel counts and avoid assuming undocumented mask units.")
 for r in rows:
  d.add_page_break();d.add_heading(r["case_id"]+" - "+r["organ"],level=1)
  d.add_paragraph("Selection status: "+r["original_QA_status"]+" ("+r["original_QA_reason"]+"). Technical grid status: "+r["grid_status"]+". Existing v13 status: "+r["technical_status_v13"]+". Anatomical status: "+r["anatomical_status"]+".")
  tbl=d.add_table(rows=0,cols=2);tbl.style="Light Shading Accent 1"
  fields=[("Voxel counts ref/raw/clean",f"{int(r['reference_voxels']):,} / {int(r['raw_voxels']):,} / {int(r['clean_voxels']):,}"),("Dice raw/clean",f"{float(r['dice_raw']):.6f} / {float(r['dice_clean']):.6f}"),("IoU raw/clean",f"{float(r['iou_raw']):.6f} / {float(r['iou_clean']):.6f}"),("26-components ref/raw/clean",f"{r['components_ref_26']} / {r['components_raw_26']} / {r['components_clean_26']}"),("Largest-component fraction ref/raw/clean",f"{float(r['largest_fraction_ref']):.4f} / {float(r['largest_fraction_raw']):.4f} / {float(r['largest_fraction_clean']):.4f}"),("V13 cleanup removed / added voxels",f"{int(r['voxels_removed_by_cleanup']):,} / {int(r['voxels_added_clean_vs_raw']):,}"),("Raw non-target combined-label voxels",f"{int(r['raw_non_target_ID_voxels']):,} ({r['raw_non_target_ID_counts']})"),("Internal empty superior-axis slices ref/raw/clean",f"{json.loads(r['ref_slice_profile'])['z_internal_empty']} / {json.loads(r['raw_slice_profile'])['z_internal_empty']} / {json.loads(r['clean_slice_profile'])['z_internal_empty']}")]
  for a,b in fields:cells=tbl.add_row().cells;cells[0].text=a;cells[1].text=b
  d.add_paragraph("Interpretation: these measurements quantify overlap and shape differences on a shared voxel grid. They cannot determine whether either candidate follows anatomy. The combined-label intersections listed above are encoded-ID co-occurrences.")
  p=FIG/(r["case_id"]+"_"+r["organ"])/"full_extent_3x3.png";d.add_picture(str(p),width=Inches(6.65));cap=d.add_paragraph("Figure. Axial, coronal and sagittal views at q20, q50 and q80 of the union of original, raw and cleaned masks. Cyan is original, red is raw DART-Seg, orange is cleaned. Same CT window (L40/W400); slice positions are identical across masks.");cap.runs[0].italic=True;cap.runs[0].font.size=Pt(8)
  d.add_picture(str(FIG/(r["case_id"]+"_"+r["organ"])/"difference_maps.png"),width=Inches(6.5));d.add_paragraph("Difference views select the slice of greatest voxel disagreement in each plane. Cyan indicates reference-only voxels; orange indicates candidate-only voxels. This is a visualization of disagreement, not a defect map.",style=None)
 d.add_page_break();d.add_heading("Discussion",level=1)
 d.add_paragraph("The measurements show technical comparability and small changes from the published cleanup. They support structured candidate review but do not establish anatomical superiority; a qualified reviewer must assess coverage, boundaries and false-positive tissue on the CT.")
 d.add_heading("Candidate assessment",level=1)
 d.add_paragraph("The original annotation, DART raw prediction, and official v13 cleaned prediction are preserved as separate masks. Raw-versus-clean is the conservative alternative comparison: raw retains all predicted components; clean applies only the published v13 component rule. No additional erosion, dilation, smoothing, filling, or component threshold was supported by independent anatomical evidence, so candidate D was not created.")
 d.add_paragraph("For all four pairs, clean Dice was equal to or slightly above raw Dice. This cannot show that cleanup improved anatomy because the source annotation is not independent ground truth. Small components may be valid anatomy or artifacts; their status remains unresolved.")
 d.add_heading("NNInteractive",level=1)
 d.add_paragraph("No nnInteractive refinement was run. The local environment reports nnInteractive 2.7.0 and model files are present, but the task supplied no anatomically established prompt points or validated coordinate prompts for these cases. No service was contacted or started. Arbitrary prompts would not be scientifically justified.")
 d.add_heading("Limitations",level=1)
 for x in ["No qualified expert ground truth or human adjudication is included.","The four selected pairs are a small, purpose-selected pilot and do not estimate full-cohort performance.","The original annotations may be incorrect; DART-Seg may omit anatomy or add false positives.","Dice and IoU measure agreement with the existing label, not correctness.","Spatial-unit metadata is unknown for colon references and all candidate predictions; voxel counts are used for those masks.","Label-ID overlap is a mechanical comparison and cannot establish anatomical leakage.","The 3D figures use block-max downsampling to render voxel masks; they are not surface meshes.","3D Slicer was not found in PATH or common install directories; the loader is provided but not interactively tested."]:
  d.add_paragraph(x,style="List Bullet")
 d.add_heading("Independent review and next steps",level=1)
 d.add_paragraph("Please inspect the supplied CT overlays and 3D Slicer views, then complete reports/review_form.csv. For each pair, record whether the original is defective, whether DART-Seg recovers visible missing anatomy, whether it adds false positives, which mask is preferable, and whether further correction is needed. Keep uncertainty explicit. Only after review should another correction step or remaining-P1 processing be proposed.")
 d.add_paragraph("Current disposition: four technically grid-aligned pairs, all anatomically unreviewed; no confirmed improvement or approval.")
 d.save(DOCX)

def make_pdf():
 styles=getSampleStyleSheet()
 styles.add(ParagraphStyle(name="TitleX",parent=styles["Title"],fontName="Helvetica-Bold",fontSize=22,leading=27,textColor=colors.HexColor("#17324D"),alignment=TA_LEFT,spaceAfter=12))
 styles.add(ParagraphStyle(name="H1X",parent=styles["Heading1"],fontSize=16,leading=20,textColor=colors.HexColor("#17324D"),spaceBefore=10,spaceAfter=6))
 styles.add(ParagraphStyle(name="H2X",parent=styles["Heading2"],fontSize=12,leading=15,textColor=colors.HexColor("#177E89"),spaceBefore=7,spaceAfter=4))
 styles.add(ParagraphStyle(name="BodyX",parent=styles["BodyText"],fontSize=9,leading=12,spaceAfter=6))
 styles.add(ParagraphStyle(name="CaptionX",parent=styles["BodyText"],fontSize=7.5,leading=9,textColor=colors.HexColor("#52606D"),spaceAfter=7))
 story=[Paragraph(title,styles["TitleX"]),Paragraph("Phase 6.8 four-pair pilot | 23 November 2026",styles["H2X"]),Paragraph("Prepared for expert review. Automated measurements are preliminary and do not establish anatomical correctness.",styles["BodyX"]),Paragraph("Executive summary",styles["H1X"])]
 for txt in ["This pilot re-examined four existing fresh DART-Seg predictions from Phase 6.7: two stomach and two colon pairs. It reused the existing raw and cleaned predictions; no inference was run and no source CT, reference annotation, combined labelmap, or v13 result was changed.","All 20 CT/reference/combined-label/raw/clean grid comparisons passed after lossless RAS axis reorientation at affine tolerance 1e-4. No resampling was used. Raw Dice against existing annotations ranged from 0.401 to 0.797. Cleanup changed three pairs by removing small connected components; its Dice was unchanged or slightly higher. This measures agreement only.","No independent expert ground truth exists for this package. All four anatomical review statuses remain ANATOMICAL_UNREVIEWED. No new candidate was justified; no case is presented as corrected or approved."]:story.append(Paragraph(txt,styles["BodyX"]))
 story.append(Paragraph("Background",styles["H1X"]))
 story.append(Paragraph("The project investigates whether automated candidates can help identify and address possible defects in existing stomach and colon masks. Existing PanTS annotations are used for agreement calculations but are not assumed to be error-free. This package supports expert inspection and does not validate a correction.",styles["BodyX"]))
 story.append(Paragraph("Methods",styles["H1X"]))
 for txt in ["Selection followed the Phase 6.7 manifest. Existing v13 fresh DART-Seg raw and cleaned masks were reused; the model was not loaded. V13 cleanup used 26-connectivity and retained components strictly larger than 3,000 voxels.","Geometry used nibabel.as_closest_canonical (axis reindexing only), shape equality and affine tolerance 1e-4. No resampling. Dice/IoU quantify agreement with existing annotations. Neighbor conflicts count intersections with non-target IDs in the combined labelmap.","CT headers declare mm. Stomach reference headers declare mm; colon reference headers and all raw/clean prediction headers declare unknown units. Physical mask volumes are omitted when header units are unknown; voxel counts are primary."]:story.append(Paragraph(txt,styles["BodyX"]))
 story.append(Paragraph("Quantitative results",styles["H1X"]))
 data=[["Case / organ","Reference/raw/clean voxels","Dice raw/clean","26-components ref/raw/clean"]]+[[r["case_id"]+" / "+r["organ"],f"{int(r['reference_voxels']):,} / {int(r['raw_voxels']):,} / {int(r['clean_voxels']):,}",f"{float(r['dice_raw']):.3f} / {float(r['dice_clean']):.3f}",f"{r['components_ref_26']} / {r['components_raw_26']} / {r['components_clean_26']}"] for r in rows]
 t=Table(data,colWidths=[1.5*inch,2.3*inch,1.1*inch,2.1*inch],repeatRows=1)
 t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#17324D")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"),("FONTSIZE",(0,0),(-1,-1),8),("GRID",(0,0),(-1,-1),.35,colors.HexColor("#C7D2DC")),("VALIGN",(0,0),(-1,-1),"MIDDLE"),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#F1F5F8")]),("LEFTPADDING",(0,0),(-1,-1),5),("RIGHTPADDING",(0,0),(-1,-1),5),("TOPPADDING",(0,0),(-1,-1),5),("BOTTOMPADDING",(0,0),(-1,-1),5)]))
 story += [t,Spacer(1,8),Paragraph("V13 component cleanup changed three pairs. Raw/clean Dice was equal for case 950 and increased by less than 0.004 for each other pair. The increase is not evidence of anatomical improvement.",styles["BodyX"])]
 for r in rows:
  story += [PageBreak(),Paragraph(r["case_id"]+" - "+r["organ"],styles["H1X"]),Paragraph("Selection status: "+r["original_QA_status"]+" ("+r["original_QA_reason"]+"). Grid status: numeric affine pass after RAS. Technical status in v13: "+r["technical_status_v13"]+". Anatomical status: UNREVIEWED.",styles["BodyX"])]
  body=[["Measure","Value"],["Voxel counts ref/raw/clean",f"{int(r['reference_voxels']):,} / {int(r['raw_voxels']):,} / {int(r['clean_voxels']):,}"],["Dice raw/clean",f"{float(r['dice_raw']):.6f} / {float(r['dice_clean']):.6f}"],["IoU raw/clean",f"{float(r['iou_raw']):.6f} / {float(r['iou_clean']):.6f}"],["26-components ref/raw/clean",f"{r['components_ref_26']} / {r['components_raw_26']} / {r['components_clean_26']}"],["Cleanup voxels removed / added",f"{int(r['voxels_removed_by_cleanup']):,} / {int(r['voxels_added_clean_vs_raw']):,}"],["Non-target combined IDs, raw",r["raw_non_target_ID_counts"]]]
  tt=Table(body,colWidths=[3.1*inch,3.8*inch],repeatRows=1);tt.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#177E89")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.3,colors.HexColor("#CBD5DF")),("FONTSIZE",(0,0),(-1,-1),8),("VALIGN",(0,0),(-1,-1),"TOP"),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#F3F7FA")])]))
  story += [tt,Spacer(1,7),Paragraph("Agreement and encoded-label overlap do not establish anatomy. No additional mask transformation was supported.",styles["BodyX"])]
  p=FIG/(r["case_id"]+"_"+r["organ"])/"full_extent_3x3.png";im=Image(str(p),width=6.7*inch,height=5.5*inch,kind="proportional");story += [im,Paragraph("Figure. Axial, coronal and sagittal views across q20/q50/q80 of union extent. Cyan original, red raw, orange cleaned. Same L40/W400 window and same slice positions across masks.",styles["CaptionX"])]
  story += [PageBreak(),Paragraph(r["case_id"]+" - disagreement and 3D views",styles["H2X"])]
  for fn,cap in [("difference_maps.png","Difference panels: cyan reference-only, orange prediction-only voxels at the slices with greatest disagreement per plane."),("3d_voxel_views.png","Downsampled block-max 3D voxel views. These are not triangulated surface meshes."),("neighbor_label_conflicts.png","Combined-label ID intersections are mechanical co-occurrence, not anatomical adjudication.")]:
   im=Image(str(FIG/(r["case_id"]+"_"+r["organ"])/fn),width=6.5*inch,height=3.2*inch,kind="proportional");story += [im,Paragraph(cap,styles["CaptionX"])]
 story += [PageBreak(),Paragraph("Discussion",styles["H1X"]),Paragraph("The measurements show technical comparability and small changes from the published cleanup. They support structured candidate review but do not establish anatomical superiority; a qualified reviewer must assess coverage, boundaries and false-positive tissue on the CT.",styles["BodyX"]),Paragraph("Candidate assessment and next steps",styles["H1X"]),Paragraph("The original, raw, and v13 cleaned masks remain separate alternatives. Raw retains all predicted components; clean applies only the existing 3,000-voxel rule. No additional candidate was established. A small increase in Dice can reflect closer agreement with the label and cannot determine which mask is anatomically correct.",styles["BodyX"]),Paragraph("NNInteractive",styles["H2X"]),Paragraph("No nnInteractive refinement was run. The local package version and model directory are present, but no reliable anatomical prompts were supplied. No service was contacted or started.",styles["BodyX"]),Paragraph("Limitations",styles["H2X"])]
 for txt in ["No independent expert ground truth; original annotations may be wrong.","Four selected pairs are not representative of the full dataset.","Dice/IoU measure agreement, not correctness; model omissions and false positives remain possible.","Unknown mask spatial units prevent physical-volume reporting for those files.","3D views are block-max downsampled; Slicer was not detected in searched common locations and its loader was not interactively tested."]:story.append(Paragraph("- "+txt,styles["BodyX"]))
 story += [Paragraph("Requested expert review",styles["H2X"]),Paragraph("Review the CT overlays in axial, coronal, sagittal, and 3D views; record original-mask defects, candidate omissions, false positives, preferred mask, further correction need, and uncertainty in reports/review_form.csv. All four remain ANATOMICAL_UNREVIEWED.",styles["BodyX"])]
 def footer(canvas,doc):
  canvas.saveState();canvas.setFont("Helvetica",8);canvas.setFillColor(colors.HexColor("#52606D"));canvas.drawString(.65*inch,.4*inch,"PanTS Phase 6.8 | preliminary four-pair review");canvas.drawRightString(7.85*inch,.4*inch,str(doc.page));canvas.restoreState()
 doc=SimpleDocTemplate(str(PDF),pagesize=letter,rightMargin=.65*inch,leftMargin=.65*inch,topMargin=.62*inch,bottomMargin=.68*inch,title=title,author="PanTS annotation-QA research")
 doc.build(story,onFirstPage=footer,onLaterPages=footer)

make_docx();make_pdf()
print("Created",DOCX,"and",PDF)

