import csv,os
from pathlib import Path
import numpy as np,vtk,slicer
ROOT=Path(__file__).resolve().parents[1];M=ROOT/"validation"/"provenance_manifest.csv";CASE=os.environ.get("PHASE68_CASE_ID","PanTS_00000950")
rows=list(csv.DictReader(M.open(encoding="utf-8-sig",newline="")));cr=[r for r in rows if r["case_id"]==CASE and r["role"]=="ct"];orgs={r["organ"] for r in rows if r["case_id"]==CASE and r["organ"]}
if len(cr)!=1 or len(orgs)!=1:raise RuntimeError("Set PHASE68_CASE_ID to one of the four cases")
org=next(iter(orgs));ct=slicer.util.loadVolume(cr[0]["path"],{"name":CASE+"_CT"});ct.GetDisplayNode().SetWindowLevel(400,40);dims=tuple(ct.GetImageData().GetDimensions())
def mat(n):
 m=vtk.vtkMatrix4x4();n.GetIJKToRASMatrix(m);return np.array([[m.GetElement(i,j) for j in range(4)] for i in range(4)])
aff=mat(ct);logic=slicer.modules.segmentations.logic()
for fn,name,color in [("original_reference.nii.gz","Original annotation",(0,.9,1)),("dart_raw.nii.gz","DART raw",(1,.2,.2)),("dart_cleaned.nii.gz","DART cleaned",(1,.6,.12))]:
 p=ROOT/"cases"/(CASE+"_"+org)/"masks"/fn;lab=slicer.util.loadLabelVolume(str(p))
 if tuple(lab.GetImageData().GetDimensions())!=dims or not np.allclose(mat(lab),aff,atol=1e-4,rtol=0):slicer.mrmlScene.RemoveNode(lab);raise RuntimeError("Grid mismatch; overlay refused")
 seg=slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode",CASE+"_"+name.replace(" ","_"));seg.CreateDefaultDisplayNodes();seg.SetReferenceImageGeometryParameterFromVolumeNode(ct)
 if not logic.ImportLabelmapToSegmentationNode(lab,seg):raise RuntimeError("Import failed")
 slicer.mrmlScene.RemoveNode(lab);s=seg.GetSegmentation();sid=s.GetNthSegmentID(0);s.GetSegment(sid).SetName(name);s.GetSegment(sid).SetColor(*color);d=seg.GetDisplayNode();d.SetOpacity2DFill(.14);d.SetOpacity2DOutline(.95);d.SetOpacity3D(.3);d.SetVisibility(True);seg.CreateClosedSurfaceRepresentation()
slicer.app.layoutManager().setLayout(slicer.vtkMRMLLayoutNode.SlicerLayoutFourUpView);slicer.util.setSliceViewerLayers(background=ct);slicer.util.resetSliceViews();print("Loaded",CASE,org,"with grids checked.")
