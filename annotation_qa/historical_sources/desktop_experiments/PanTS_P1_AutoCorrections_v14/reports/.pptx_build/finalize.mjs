import path from "node:path";
import { pathToFileURL } from "node:url";
const SKILL_DIR="C:/Users/PC-019/.codex/plugins/cache/openai-primary-runtime/presentations/26.1119.11507/skills/Presentations";
const workspaceDir="D:/PanTS_P1_AutoCorrections_v14";
const candidatePath="D:/PanTS_P1_AutoCorrections_v14/reports/.pptx_build/candidate.pptx";
const finalPath="D:/PanTS_P1_AutoCorrections_v14/reports/professor_presentation.pptx";
const {finalizePresentation}=await import(pathToFileURL(path.join(SKILL_DIR,"container_tools/artifact_tool_utils.mjs")).href);
const result=await finalizePresentation({
  workspaceDir,candidatePath,finalPath,
  pythonExecutable:"C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1119-907-0_26.1119.907.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe",
  integrityValidatorPath:path.join(SKILL_DIR,"container_tools/inspect_presentation_package_integrity.py"),
  layoutValidatorPath:path.join(SKILL_DIR,"container_tools/inspect_presentation_layout_geometry.py"),
  layoutArgs:["--expected-slide-size-emu","12192000,6858000","--validate-bullet-geometry","--validate-heading-fit"],
  explicitTotalSlideCount:8,
  requiredNativeTableOwnerSlides:[],requiredNativeChartOwnerSlides:[],
  fontPolicy:{basis:"design",families:["Arial"]},verifyArtifactToolImport:true,
  receiptPath:"D:/PanTS_P1_AutoCorrections_v14/validation/presentation_validation.json"
});
console.log(JSON.stringify(result));


