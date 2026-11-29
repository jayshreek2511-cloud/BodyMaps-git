export type P1DemoOverlayRequestGate = {
  begin(): number;
  isCurrent(request: number): boolean;
  invalidate(): number;
};

/** Prevents delayed mask loads from applying a mode after a newer user action. */
export function createP1DemoOverlayRequestGate(): P1DemoOverlayRequestGate {
  let latest = 0;
  return {
    begin: () => ++latest,
    isCurrent: (request) => request === latest,
    invalidate: () => ++latest,
  };
}
