import { Bounds, OrbitControls, useBounds, useGLTF } from "@react-three/drei";
import { Canvas, useThree } from "@react-three/fiber";
import { registerMeshRoot } from "../../helpers/viewer/meshCapture";
import { Component, Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { Box3, Group, Object3D, Vector3 } from "three";
import { APP_CONSTANTS } from "../../helpers/constants";
import { EXTRA_REVIEW_LAYERS, type ExtraReviewLayer, type P1DemoInfo, type P1DemoMode } from "../../helpers/p1DemoCandidate";
import { cornerstoneLpsMmToThree, type Vec3 } from "../../helpers/utils";
import type { MeshManifest } from "../../types";
import { OrganMesh } from "./OrganMesh";
import { SceneCrosshair3D } from "./SceneCrosshair3D";
import type { Color } from "@cornerstonejs/core/types";
import { LiveSegmentMesh } from "./LiveSegmentMesh";
import type { CheckBoxData } from "../../types";
import ErrorBoundary from "../ErrorBoundary";
import { IconCube } from "@tabler/icons-react";
import "./MeshViewer.css";

type MeshLoadState = "queued" | "loading" | "loaded" | "failed";
const MAX_CONCURRENT_MESH_LOADS = 2;

function admitQueuedMeshes(states: Record<number, MeshLoadState>, organIds: number[]) {
  const next = { ...states };
  let slots = MAX_CONCURRENT_MESH_LOADS - Object.values(next).filter((state) => state === "loading").length;
  for (const id of organIds) {
    if (slots <= 0) break;
    if (next[id] === "queued") { next[id] = "loading"; slots -= 1; }
  }
  return next;
}

// A failed organ must not unmount the other meshes or the camera controls.
class OrganLoadBoundary extends Component<{
  id: number;
  onFailed: (id: number) => void;
  children: ReactNode;
}, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() { return { failed: true }; }

  componentDidCatch() { this.props.onFailed(this.props.id); }

  render() { return this.state.failed ? null : this.props.children; }
}

function InitialMeshBounds({ bounds, loadedCount }: {
  bounds: MeshManifest["bounds"];
  loadedCount: number;
}) {
  const api = useBounds();
  const controls = useThree((state) => state.controls);
  const framed = useRef(false);
  useEffect(() => {
    if (!controls || framed.current) return;
    const validBounds = bounds && [bounds.min, bounds.max].every((point) =>
      Array.isArray(point) && point.length === 3 && point.every(Number.isFinite),
    ) && bounds.min.every((value, axis) => value < bounds.max[axis]);
    if (!validBounds && loadedCount === 0) return;
    // Manifest bounds use the same centered Three.js space as the GLBs. Fit
    // once, without waiting for all requests or resetting a user's camera on retry.
    api.refresh(validBounds
      ? new Box3(new Vector3(...bounds.min), new Vector3(...bounds.max))
      : undefined).clip().fit();
    framed.current = true;
  }, [api, bounds, controls, loadedCount]);
  return null;
}

/** Refit the camera to visible mesh bounds when visibility or the canvas changes. */
export function RefitToVisibleOrgans({ groupRef, signature }: {
  groupRef: RefObject<Group | null>;
  signature: string;
}) {
  const api = useBounds();
  const size = useThree((state) => state.size);
  useEffect(() => {
    const group = groupRef.current;
    if (!group || typeof group.updateMatrixWorld !== "function") return;
    group.updateMatrixWorld(true);
    const bounds = new Box3();
    const includeVisible = (object: Object3D, ancestorsVisible: boolean) => {
      const visible = ancestorsVisible && object.visible;
      if (!visible) return;
      if ((object as { isMesh?: boolean }).isMesh) bounds.expandByObject(object);
      object.children.forEach((child) => includeVisible(child, visible));
    };
    includeVisible(group, true);
    if (bounds.isEmpty()) return;
    api.refresh(bounds).clip().fit();
  }, [api, groupRef, signature, size?.width, size?.height]);
  return null;
}

function RestoreOpeningBounds({ enabled, bounds }: { enabled: boolean; bounds: MeshManifest["bounds"] }) {
  const api = useBounds();
  const previous = useRef(enabled);
  useEffect(() => {
    if (previous.current && !enabled) {
      api.refresh(new Box3(new Vector3(...bounds.min), new Vector3(...bounds.max))).clip().fit();
    }
    previous.current = enabled;
  }, [api, enabled, bounds]);
  return null;
}

type SegmentationMeshViewerProps = {
  caseId: string;
  loading: boolean
  checkState: boolean[];
  opacity: number;
  crosshairMm: Vec3 | null
  customOrgans?: CheckBoxData[];
  editedOrgans?: CheckBoxData[];
  maskRevisions?: Record<number, number>;
  fitVisible?: boolean;
  labelColorMap?: { [key: number]: Color };
  onSwitchToVolume?: () => void;
  // Uploaded scans have no pre-baked meshes; fetch from the session route, which
  // builds them on demand from the session's combined_labels.
  isSession?: boolean;
  /** Demo-only, immutable meshes returned by the local P1 candidate API. */
  p1DemoCandidate?: { url: string; referenceUrl?: string; conflictUrl?: string | null; nnInteractiveUrl?: string | null; codexUrl?: string | null; v21?: boolean; extraLayers?: P1DemoInfo["extra_layers"] } | null;
  p1DemoMode?: P1DemoMode;
  p1DemoTargetVisible?: boolean;
};

function MeshUnavailableState({ onSwitchToVolume }: Pick<SegmentationMeshViewerProps, "onSwitchToVolume">) {
  return (
    <div className="mesh-viewer-unavailable" role="status">
      <IconCube className="mesh-viewer-unavailable__icon" size={28} stroke={1.6} aria-hidden="true" />
      <div className="mesh-viewer-unavailable__copy">
        <strong>3D structures unavailable</strong>
        <span>You can still view this scan in 3D.</span>
      </div>
      {onSwitchToVolume && (
        <button type="button" className="mesh-viewer-unavailable__action" onClick={onSwitchToVolume}>
          View CT volume
        </button>
      )}
    </div>
  );
}

export async function fetchMeshManifest(caseId: string, isSession = false): Promise<MeshManifest> {
  const base = isSession
    ? `${APP_CONSTANTS.API_ORIGIN}/api/sessions/${caseId}/mesh-manifest`
    : `${APP_CONSTANTS.API_ORIGIN}/api/cases/${caseId}/mesh-manifest`;
  const res = await fetch(base);
  if (!res.ok) throw new Error(`Failed to fetch mesh manifest: ${res.status}`);
  const data = await res.json() as Partial<MeshManifest>;
  if (!Array.isArray(data.organs) || !Array.isArray(data.center)) {
    throw new Error("Mesh manifest response is invalid");
  }
  return data as MeshManifest;
}

export function SegmentationMeshViewer(props: SegmentationMeshViewerProps) {
  // A case switch disposes its statuses, error boundaries, and pending callbacks.
  return <CaseMeshViewer key={`${props.isSession ? "session" : "case"}:${props.caseId}`} {...props} />;
}

function CaseMeshViewer({ caseId, checkState, loading, opacity, crosshairMm, customOrgans = [], editedOrgans = [], maskRevisions = {}, fitVisible = false, labelColorMap = {}, onSwitchToVolume, isSession = false, p1DemoCandidate = null, p1DemoMode = "original", p1DemoTargetVisible = true}: SegmentationMeshViewerProps) {
  const [manifest, setManifest] = useState<MeshManifest | null>(null);
  const [manifestError, setManifestError] = useState(false);
  const [manifestAttempt, setManifestAttempt] = useState(0);
  const [meshStates, setMeshStates] = useState<Record<number, MeshLoadState>>({});
  const [meshAttempts, setMeshAttempts] = useState<Record<number, number>>({});
  const organIds = useRef<number[]>([]);
  const meshGroupRef = useRef<Group | null>(null);
  const paneRef = useRef<HTMLElement | null>(null);
  const focusAfterRetry = useRef(false);
  const [canvasAttempt, setCanvasAttempt] = useState(0);
  const [p1DemoMeshRevision, setP1DemoMeshRevision] = useState(0);
  const onP1DemoMeshLoaded = useCallback(() => setP1DemoMeshRevision((revision) => revision + 1), []);
  useEffect(() => {
    if (manifest && !manifestError && focusAfterRetry.current && paneRef.current) {
      paneRef.current.focus();
      focusAfterRetry.current = false;
    }
  }, [manifest, manifestError, canvasAttempt]);

  // Drop the renderer handle when this pane goes away, so a capture can never
  // reach into a disposed WebGL context.
  useEffect(() => () => registerMeshRoot(null), []);

  const crosshairPosition = useMemo(() => {
    if (!manifest || !crosshairMm) return null;
    return cornerstoneLpsMmToThree(crosshairMm, manifest.center);
  }, [manifest, crosshairMm]);

  useEffect(() => {
    let alive = true;
    setManifest(null);
    setManifestError(false);
    setMeshStates({});
    setMeshAttempts({});
    organIds.current = [];
    fetchMeshManifest(caseId, isSession)
      .then((data) => {
        if (!alive) return;
        organIds.current = data.organs.map((organ) => organ.id);
        setMeshStates(admitQueuedMeshes(Object.fromEntries(organIds.current.map((id) => [id, "queued"])), organIds.current));
        setManifest(data);
      })
      .catch((error: unknown) => {
        if (!alive) return;
        console.error("Failed to load 3D segmentation manifest", error);
        setManifestError(true);
      });
    return () => { alive = false; };
  }, [caseId, isSession, manifestAttempt]);

  const organs = useMemo(() => manifest?.organs ?? [], [manifest]);
  const liveOrgans = useMemo(() => {
    const result = new Map(customOrgans.map(organ => [organ.id, organ]));
    for (const organ of editedOrgans) result.set(organ.id, organ);
    return [...result.values()];
  }, [customOrgans, editedOrgans]);
  const liveOrganIds = useMemo(() => new Set(liveOrgans.map(({ id }) => id)), [liveOrgans]);
  const loadedCount = organs.filter((organ) => meshStates[organ.id] === "loaded").length;
  const failedOrgans = organs.filter((organ) => meshStates[organ.id] === "failed");
  const loadingCount = organs.filter((organ) => meshStates[organ.id] === "loading").length;
  const queuedCount = organs.filter((organ) => meshStates[organ.id] === "queued").length;
  const fitSignature = `${p1DemoMode}:${p1DemoTargetVisible}:${p1DemoMeshRevision}:${loadedCount}:${organs.map((organ) => `${organ.id}-${!!checkState[organ.id]}`).join(",")}:${customOrgans.map((organ) => `${organ.id}-${!!checkState[organ.id]}`).join(",")}`;
  const onLoaded = useCallback((id: number) => {
    setMeshStates((states) => states[id] !== "loading" ? states
      : admitQueuedMeshes({ ...states, [id]: "loaded" }, organIds.current));
  }, []);
  const onFailed = useCallback((id: number) => {
    setMeshStates((states) => states[id] !== "loading" ? states
      : admitQueuedMeshes({ ...states, [id]: "failed" }, organIds.current));
  }, []);
  const retryFailed = () => {
    // useGLTF also caches rejected requests. Clear only those entries, leaving
    // successful scenes and their materials mounted.
    for (const organ of failedOrgans) useGLTF.clear(organ.url);
    setMeshStates((states) => {
      const next = { ...states };
      for (const organ of failedOrgans) next[organ.id] = "queued";
      return admitQueuedMeshes(next, organIds.current);
    });
    setMeshAttempts((attempts) => {
      const next = { ...attempts };
      for (const organ of failedOrgans) next[organ.id] = (next[organ.id] ?? 0) + 1;
      return next;
    });
  };

  if (manifestError) return <div className="mesh-viewer-error" role="alert">
    <MeshUnavailableState onSwitchToVolume={onSwitchToVolume} />
    <button type="button" onClick={() => { focusAfterRetry.current = true; setManifestAttempt((attempt) => attempt + 1); }}>Retry 3D meshes</button>
  </div>;
  if (!manifest || loading || !checkState || checkState.length === 0) {
    return <div role="status">Loading 3D segmentation...</div>;
  }
  return (
    <div style={{ display: "flex", width: "100%", height: "100%" }}>
      <main ref={paneRef} tabIndex={-1} style={{ flex: 1, minWidth: 0, position: "relative" }}>
        {/*
          preserveDrawingBuffer is REQUIRED for the AI assistant's snapshots.
          WebGL clears the drawing buffer as soon as the frame is composited, so
          without it canvas.toDataURL() reads an already-cleared buffer and the
          captured "3D view" is a black rectangle. data-bodymaps-3d marks the
          canvas so the capture helper picks this one and never an unrelated
          canvas that happens to sit in the same pane.
        */}
        <ErrorBoundary resetKey={String(canvasAttempt)} fallback={<div role="alert">
          <span>3D segmentation unavailable.</span>
          <MeshUnavailableState onSwitchToVolume={onSwitchToVolume} />
          <button type="button" onClick={() => { focusAfterRetry.current = true; setCanvasAttempt(attempt => attempt + 1); }}>Retry 3D meshes</button>
        </div>}>
        <Canvas
          camera={{ position: [0, 250, 650], fov: 45, near: 0.1, far: 5000 }}
          gl={{ preserveDrawingBuffer: true, antialias: true }}
          frameloop="always"
          onCreated={(state) => {
            registerMeshRoot(state);
            state.gl.domElement.setAttribute("data-bodymaps-3d", "1");
          }}
        >
          <color attach="background" args={["#050505"]} />
          <ambientLight intensity={0.7} />
          <directionalLight position={[300, 500, 300]} intensity={1.2} />
            <Bounds margin={1.2}>
              <InitialMeshBounds bounds={manifest.bounds} loadedCount={loadedCount} />
              <RestoreOpeningBounds enabled={fitVisible} bounds={manifest.bounds} />
              {fitVisible && <RefitToVisibleOrgans groupRef={meshGroupRef} signature={fitSignature} />}
              <group ref={meshGroupRef}>
                {organs.map((organ) => {
                  // Admit only two network loads at a time. Completed meshes
                  // stay mounted, and retries wait without displacing active loads.
                  if (meshStates[organ.id] === "queued") return null;
                  // Once a catalog organ is edited, use a surface extracted
                  // from the current labelmap after edits settle. Until then,
                  // retain the pre-baked mesh for fast initial loading.
                  if (liveOrganIds.has(organ.id) && (meshStates[organ.id] === "loaded" || meshStates[organ.id] === "failed")) return null;
                  return (
                    <OrganLoadBoundary key={`${organ.id}:${meshAttempts[organ.id] ?? 0}`} id={organ.id} onFailed={onFailed}>
                      <Suspense fallback={null}>
                        <OrganMesh
                          organ={organ}
                          visible={!!checkState[organ.id]}
                          opacity={opacity/100}
                          color={labelColorMap[organ.id]}
                          onLoaded={onLoaded}
                        />
                      </Suspense>
                    </OrganLoadBoundary>
                  );
                })}
                {liveOrgans.map((organ) => (
                  <LiveSegmentMesh
                    key={organ.id}
                    segmentIndex={organ.id}
                    maskRevision={maskRevisions[organ.id] ?? 0}
                    color={labelColorMap[organ.id] ?? [255, 255, 255, 255]}
                    visible={!!checkState[organ.id]}
                    opacity={opacity / 100}
                    manifestCenter={manifest.center as [number, number, number]}
                  />
                ))}
                {p1DemoCandidate && (p1DemoMode === "original" || p1DemoMode === "compare") && p1DemoTargetVisible && p1DemoCandidate.referenceUrl && (
                  <Suspense fallback={null}>
                    <OrganMesh
                      organ={{ id: 249, key: "p1_original_reference", name: "Original PanTS Annotation", color: "#00dcff", url: p1DemoCandidate.referenceUrl, vertices: 0, faces: 0 }}
                      visible
                      opacity={opacity / 100}
                      color={[0, 220, 255, 255]}
                      onLoaded={onP1DemoMeshLoaded}
                    />
                  </Suspense>
                )}
                {p1DemoCandidate && (p1DemoMode === "candidate" || p1DemoMode === "compare") && p1DemoTargetVisible && (
                  <Suspense fallback={null}>
                    <OrganMesh
                      organ={{ id: 250, key: "p1_dartseg_candidate", name: "DartSeg Candidate", color: "#ff962d", url: p1DemoCandidate.url, vertices: 0, faces: 0 }}
                      visible
                      opacity={opacity / 100}
                      color={[255, 150, 45, 255]}
                      onLoaded={onP1DemoMeshLoaded}
                    />
                    {p1DemoCandidate.conflictUrl && (
                      <OrganMesh
                        organ={{ id: 251, key: "p1_dartseg_conflicts", name: "Candidate overlaps other labels", color: "#f537a5", url: p1DemoCandidate.conflictUrl, vertices: 0, faces: 0 }}
                        visible
                        opacity={opacity / 100}
                        color={[245, 55, 165, 255]}
                        onLoaded={onP1DemoMeshLoaded}
                      />
                    )}
                  </Suspense>
                )}
                {p1DemoCandidate?.nnInteractiveUrl && (p1DemoMode === "nninteractive" || p1DemoMode === "compare") && p1DemoTargetVisible && (
                  <Suspense fallback={null}>
                    <OrganMesh
                      organ={{ id: 252, key: "p1_nninteractive_refined", name: "nnInteractive refined — REVIEW_REQUIRED", color: "#7ddc4b", url: p1DemoCandidate.nnInteractiveUrl, vertices: 0, faces: 0 }}
                      visible
                      opacity={opacity / 100}
                      color={[125, 220, 75, 255]}
                      onLoaded={onP1DemoMeshLoaded}
                    />
                  </Suspense>
                )}
                {p1DemoCandidate?.codexUrl && (p1DemoMode === "codex" || (p1DemoMode === "compare" && !p1DemoCandidate.v21)) && p1DemoTargetVisible && (
                  <Suspense fallback={null}>
                    <OrganMesh
                      organ={{ id: 253, key: "codex_agent_v18", name: "Codex Agent v18", color: "#b764ff", url: p1DemoCandidate.codexUrl, vertices: 0, faces: 0 }}
                      visible
                      opacity={opacity / 100}
                      color={[183, 100, 255, 255]}
                      onLoaded={onP1DemoMeshLoaded}
                    />
                  </Suspense>
                )}
                {p1DemoTargetVisible && (Object.keys(EXTRA_REVIEW_LAYERS) as ExtraReviewLayer[]).map((kind, index) => {
                  const url = p1DemoCandidate?.extraLayers?.[kind]?.mesh_url;
                  if (!url || (p1DemoMode !== kind && !(p1DemoMode === "compare" && kind === "constrained"))) return null;
                  const { name, rgb } = EXTRA_REVIEW_LAYERS[kind];
                  return (
                    <Suspense key={kind} fallback={null}>
                      <OrganMesh organ={{ id: 254 + index, key: kind, name, color: "rgb(" + rgb.join(",") + ")", url, vertices: 0, faces: 0 }}
                        visible opacity={opacity / 100} color={[...rgb, 255]} onLoaded={onP1DemoMeshLoaded} />
                    </Suspense>
                  );
                })}
              </group>
            </Bounds>
            {crosshairPosition && manifest.bounds && (
              <SceneCrosshair3D position={crosshairPosition} bounds={manifest.bounds} />
            )}
          <OrbitControls makeDefault />
        </Canvas>
        <div className="mesh-viewer-status">
          <span role="status" aria-live="polite">
            {organs.length === 0 ? "No 3D meshes available." : `${loadedCount} of ${organs.length} meshes loaded.`}
            {loadingCount > 0 && ` ${loadingCount} loading.`}
            {queuedCount > 0 && ` ${queuedCount} queued.`}
            {failedOrgans.length > 0 && ` ${failedOrgans.length} unavailable.`}
          </span>
          {failedOrgans.length > 0 && <button type="button" onClick={retryFailed}>Retry failed meshes</button>}
        </div>
        </ErrorBoundary>
      </main>
    </div>
  );
}
