/** Local-only Phase 6.9 candidate allowlist. These are viewer IDs, not a global label remapping: the backend separately identifies published IDs. */
export const EXTRA_REVIEW_LAYERS = {
  constrained: { name: "ROI constrained", rgb: [183, 100, 255] },
  roi: { name: "Editable ROI", rgb: [80, 183, 248] },
  added: { name: "Added foreground", rgb: [73, 226, 158] },
  removed: { name: "Removed foreground", rgb: [255, 88, 111] },
} as const;
export type ExtraReviewLayer = keyof typeof EXTRA_REVIEW_LAYERS;
export type P1DemoMode = "original" | "candidate" | "nninteractive" | "codex" | "compare" | ExtraReviewLayer;
export type P1DemoOrgan = "stomach" | "colon";
export type P1DemoTarget = {
  caseId: string;
  organ: P1DemoOrgan;
  viewerSegmentId: number;
  publishedLabelId: number;
  hasLegacyCandidate: boolean;
  hasRefinement: boolean;
  hasCodex?: boolean;
};
export type P1DemoInfo = {
  case_id: string;
  organ: P1DemoOrgan;
  viewer_segment_id: number;
  published_label_id: number;
  display_url: string;
  reference_display_url: string;
  candidate_mesh_url: string;
  reference_mesh_url: string;
  conflict_mesh_url: string | null;
  original_voxels: number;
  candidate_voxels: number;
  original_volume_ml: number | null;
  candidate_volume_ml: number | null;
  dice_agreement: number | null;
  qc_status: string;
  conflict_voxels: number;
  conflict_label_counts: Record<string, number>;
  provenance_sha256: string;
  geometry_status: string;
  nninteractive_display_url?: string;
  nninteractive_mesh_url?: string;
  nninteractive_voxels?: number;
  nninteractive_volume_ml?: number;
  nninteractive_dice_agreement?: number | null;
  refinement_qc_status?: string;
  codex_display_url?: string;
  codex_mesh_url?: string;
  phase?: string;
  correction_method?: string;
  coverage_warning?: string | null;
  experiment_version?: number;
  experiment_outcome?: string | null;
  experiment_decision?: string | null;
  extra_layers?: Partial<Record<ExtraReviewLayer, { display_url: string; mesh_url: string }>>;
  metrics?: Partial<Record<Exclude<P1DemoMode, "compare">, {
    voxels: number;
    volume_ml: number;
    dice: number | null;
    components_6?: number;
    components_26?: number;
    outside_roi?: { added: number; removed: number } | null;
    focus_lps_mm?: [number, number, number] | null;
  }>>;
};
/** The 3911 stomach manifest records Codex final and ROI-constrained final as the same saved prediction. */
export function isKnownDuplicateP1DemoLayer(caseId: unknown, organ: P1DemoOrgan, layer: ExtraReviewLayer): boolean {
  return normalizeP1DemoCaseId(caseId) === "PanTS_00003911" && organ === "stomach" && layer === "constrained";
}

const APPROVED_PAIRS: readonly P1DemoTarget[] = [
  { caseId: "PanTS_00005444", organ: "stomach", viewerSegmentId: 26, publishedLabelId: 25, hasLegacyCandidate: false, hasRefinement: true, hasCodex: true },
  { caseId: "PanTS_00002532", organ: "colon", viewerSegmentId: 6, publishedLabelId: 6, hasLegacyCandidate: false, hasRefinement: true, hasCodex: true },
  { caseId: "PanTS_00003091", organ: "colon", viewerSegmentId: 6, publishedLabelId: 6, hasLegacyCandidate: false, hasRefinement: true, hasCodex: true },
  { caseId: "PanTS_00000950", organ: "stomach", viewerSegmentId: 26, publishedLabelId: 25, hasLegacyCandidate: true, hasRefinement: true, hasCodex: true },
  { caseId: "PanTS_00001826", organ: "stomach", viewerSegmentId: 26, publishedLabelId: 25, hasLegacyCandidate: false, hasRefinement: false, hasCodex: true },
  { caseId: "PanTS_00008534", organ: "colon", viewerSegmentId: 6, publishedLabelId: 6, hasLegacyCandidate: false, hasRefinement: false, hasCodex: true },
  { caseId: "PanTS_00003360", organ: "stomach", viewerSegmentId: 26, publishedLabelId: 25, hasLegacyCandidate: false, hasRefinement: false, hasCodex: true },
  { caseId: "PanTS_00007350", organ: "colon", viewerSegmentId: 6, publishedLabelId: 6, hasLegacyCandidate: false, hasRefinement: false, hasCodex: true },
  { caseId: "PanTS_00002628", organ: "stomach", viewerSegmentId: 26, publishedLabelId: 25, hasLegacyCandidate: false, hasRefinement: false, hasCodex: true },
  { caseId: "PanTS_00004170", organ: "colon", viewerSegmentId: 6, publishedLabelId: 6, hasLegacyCandidate: false, hasRefinement: false, hasCodex: true },
  { caseId: "PanTS_00004155", organ: "stomach", viewerSegmentId: 26, publishedLabelId: 25, hasLegacyCandidate: false, hasRefinement: false, hasCodex: true },
  { caseId: "PanTS_00005279", organ: "colon", viewerSegmentId: 6, publishedLabelId: 6, hasLegacyCandidate: false, hasRefinement: false, hasCodex: true },
  { caseId: "PanTS_00003911", organ: "stomach", viewerSegmentId: 26, publishedLabelId: 25, hasLegacyCandidate: false, hasRefinement: true, hasCodex: true },
  { caseId: "PanTS_00002974", organ: "colon", viewerSegmentId: 6, publishedLabelId: 6, hasLegacyCandidate: false, hasRefinement: true, hasCodex: true },
  { caseId: "PanTS_00001937", organ: "colon", viewerSegmentId: 6, publishedLabelId: 6, hasRefinement: false, hasCodex: true, hasLegacyCandidate: false },
  { caseId: "PanTS_00001802", organ: "stomach", viewerSegmentId: 26, publishedLabelId: 25, hasLegacyCandidate: true, hasRefinement: false },
  { caseId: "PanTS_00003049", organ: "colon", viewerSegmentId: 6, publishedLabelId: 6, hasLegacyCandidate: true, hasRefinement: false },
  { caseId: "PanTS_00001026", organ: "colon", viewerSegmentId: 6, publishedLabelId: 6, hasLegacyCandidate: true, hasRefinement: false },
];
export function normalizeP1DemoCaseId(value: unknown): string | null {
  const text = String(value ?? "").trim();
  const match = /^(?:PanTS_)?(\d{1,8})$/i.exec(text);
  return match ? `PanTS_${match[1].padStart(8, "0")}` : null;
}
export function getP1DemoTarget(caseId: unknown, viewerSegmentId: number | null | undefined): P1DemoTarget | null {
  const normalized = normalizeP1DemoCaseId(caseId);
  if (!normalized || viewerSegmentId == null) return null;
  return APPROVED_PAIRS.find((item) => item.caseId === normalized && item.viewerSegmentId === viewerSegmentId) ?? null;
}
export function getP1DemoCase(caseId: unknown): string | null {
  const normalized = normalizeP1DemoCaseId(caseId);
  return normalized && APPROVED_PAIRS.some((item) => item.caseId === normalized) ? normalized : null;
}
/** All allowlisted comparison targets for a case, independent of the active viewer organ. */
export function getP1DemoTargets(caseId: unknown): readonly P1DemoTarget[] {
  const normalized = normalizeP1DemoCaseId(caseId);
  return normalized ? APPROVED_PAIRS.filter((item) => item.caseId === normalized) : [];
}
/** The approved display and refinement cases each have exactly one organ target. */
export function getP1DemoDefaultTarget(caseId: unknown): P1DemoTarget | null {
  return getP1DemoTargets(caseId)[0] ?? null;
}
export function p1RefinementInfoUrl(apiBase: string, target: P1DemoTarget): string {
  return `${apiBase}/api/p1-refinement/${target.caseId}/${target.organ}/info`;
}
export function p1DemoInfoUrl(apiBase: string, target: P1DemoTarget): string {
  return `${apiBase}/api/p1-demo/${target.caseId}/${target.organ}/info`;
}
export function codexAgentInfoUrl(apiBase: string, target: P1DemoTarget): string {
  return `${apiBase}/api/codex-agent/${target.caseId}/${target.organ}/info`;
}
