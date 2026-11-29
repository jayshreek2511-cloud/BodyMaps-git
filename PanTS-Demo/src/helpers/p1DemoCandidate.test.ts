import { describe, expect, it } from "vitest";
import { codexAgentInfoUrl, getP1DemoCase, getP1DemoDefaultTarget, getP1DemoTarget, getP1DemoTargets, normalizeP1DemoCaseId, p1RefinementInfoUrl, isKnownDuplicateP1DemoLayer } from "./p1DemoCandidate";

describe("Phase 6.9 candidate allowlist", () => {
	it("normalizes only exact numeric PanTS case identifiers", () => {
		expect(normalizeP1DemoCaseId("950")).toBe("PanTS_00000950");
		expect(normalizeP1DemoCaseId("PanTS_00001026")).toBe("PanTS_00001026");
		expect(normalizeP1DemoCaseId("../../950")).toBeNull();
	});

	it("defaults each approved case to its sole demo organ when no structure is active", () => {
		expect(getP1DemoDefaultTarget("950")).toMatchObject({ organ: "stomach", viewerSegmentId: 26, publishedLabelId: 25 });
		expect(getP1DemoDefaultTarget("1802")).toMatchObject({ organ: "stomach", viewerSegmentId: 26 });
		expect(getP1DemoDefaultTarget("3049")).toMatchObject({ organ: "colon", viewerSegmentId: 6 });
		expect(getP1DemoDefaultTarget("1026")).toMatchObject({ organ: "colon", viewerSegmentId: 6 });
		expect(getP1DemoDefaultTarget("951")).toBeNull();
	});

	it("exposes only the four completed nnInteractive case-organ pairs", () => {
		expect(getP1DemoDefaultTarget("5444")).toMatchObject({ organ: "stomach", hasLegacyCandidate: false, hasRefinement: true });
		expect(getP1DemoDefaultTarget("2532")).toMatchObject({ organ: "colon", hasLegacyCandidate: false, hasRefinement: true });
		expect(getP1DemoDefaultTarget("3091")).toMatchObject({ organ: "colon", hasLegacyCandidate: false, hasRefinement: true });
		expect(getP1DemoDefaultTarget("950")).toMatchObject({ hasLegacyCandidate: true, hasRefinement: true });
		expect(p1RefinementInfoUrl("http://localhost:5001", getP1DemoDefaultTarget("5444")!)).toBe("http://localhost:5001/api/p1-refinement/PanTS_00005444/stomach/info");
		expect(getP1DemoDefaultTarget("951")).toBeNull();
	});
	it("hides only the manifest-confirmed identical 3911 stomach prediction", () => {
		expect(isKnownDuplicateP1DemoLayer("3911", "stomach", "constrained")).toBe(true);
		expect(isKnownDuplicateP1DemoLayer("3911", "stomach", "roi")).toBe(false);
		expect(isKnownDuplicateP1DemoLayer("3911", "colon", "constrained")).toBe(false);
		expect(isKnownDuplicateP1DemoLayer("2974", "colon", "constrained")).toBe(false);
	});

	it("lists case comparison organs independently from the active viewer organ", () => {
		expect(getP1DemoTargets("3911")).toMatchObject([
			{ caseId: "PanTS_00003911", organ: "stomach", viewerSegmentId: 26 },
		]);
		expect(getP1DemoTargets("951")).toEqual([]);
	});

	it("keeps published IDs distinct from the frontend stomach catalog ID", () => {
		expect(getP1DemoTarget("950", 26)).toMatchObject({ organ: "stomach", publishedLabelId: 25, viewerSegmentId: 26 });
		expect(getP1DemoTarget("3049", 6)).toMatchObject({ organ: "colon", publishedLabelId: 6, viewerSegmentId: 6 });
	});

	it("registers all five v21 organs and enables trial controls only for the two prompted cases", () => {
		const cases = [
			["4155", 26, false], ["5279", 6, false], ["3911", 26, true],
			["2974", 6, true], ["1937", 6, false],
		] as const;
		for (const [id, segment, prompted] of cases) {
			const target = getP1DemoTarget(id, segment);
			expect(target).toMatchObject({ hasCodex: true, hasRefinement: prompted });
			expect(codexAgentInfoUrl("", target!)).toBe(`/api/codex-agent/${target!.caseId}/${target!.organ}/info`);
			expect(getP1DemoTarget(id, segment === 6 ? 26 : 6)).toBeNull();
		}
	});

	it("rejects other cases and wrong selected organs", () => {
		expect(getP1DemoTarget("950", 25)).toBeNull();
		expect(getP1DemoTarget("951", 26)).toBeNull();
		expect(getP1DemoTarget("1026", 6)).toMatchObject({ caseId: "PanTS_00001026", organ: "colon" });
		expect(getP1DemoCase("PanTS_00003049")).toBe("PanTS_00003049");
		expect(getP1DemoCase("951")).toBeNull();
	});
});
