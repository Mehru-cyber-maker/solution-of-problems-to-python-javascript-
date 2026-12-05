import { describe, expect, it } from "vitest";

import { renderReport, reportStats } from "@/lib/data/mock/report";

import { inline, parseMarkdown, plain } from "./markdown";

describe("report markdown", () => {
  it("parses inline code, bold, italic and citations; code stays literal", () => {
    expect(inline("**block** `a_b_c` _quoted_ msg:17-0.")).toEqual([
      { t: "strong", c: [{ t: "text", v: "block" }] },
      { t: "text", v: " " },
      { t: "code", v: "a_b_c" },
      { t: "text", v: " " },
      { t: "em", c: [{ t: "text", v: "quoted" }] },
      { t: "text", v: " " },
      { t: "cite", id: "17-0" },
      { t: "text", v: "." },
    ]);
    expect(inline("feature unknown_sys_id_count")).toEqual([
      { t: "text", v: "feature unknown_sys_id_count" },
    ]);
  });

  it("never produces markup from text: tags stay text", () => {
    const blocks = parseMarkdown("<img src=x onerror=alert(1)> **<b>**");
    expect(blocks).toEqual([
      {
        t: "p",
        c: [
          { t: "text", v: "<img src=x onerror=alert(1)> " },
          { t: "strong", c: [{ t: "text", v: "<b>" }] },
        ],
      },
    ]);
  });

  it("parses a report in the backend's layout", () => {
    const body = renderReport({
      title: "replay on drone 1 at 2026-12-05T10:00:00.000Z",
      alert: {
        schema_version: 1,
        alert_id: "a",
        ts: 1_796_400_000,
        drone_id: 1,
        attack_type: "replay",
        score: 0.91,
        evidence_msg_ids: ["1796400000000-0"],
        shap_top_features: [["duplicate_frame_count", 0.58]],
        model_version: "m|x",
        affected_components: ["cmp_fc"],
        status: "awaiting_approval",
      },
      evidence: [],
      stats: reportStats([], 1_796_399_970, 1_796_400_000, () => true),
      approvals: [],
      decision: "block_sender",
      analysis: "Repeated frames.\nEvidence: msg:1796400000000-0.",
      generatedAt: 1_796_400_001,
      actor: "agent:r",
      runId: "r",
    });
    const blocks = parseMarkdown(body);
    expect(blocks[0]).toMatchObject({ t: "h", level: 1 });
    const table = blocks.find((b) => b.t === "table");
    expect(table?.t === "table" && table.rows.map((r) => plain(r[0] ?? []))).toContain("Model");
    const model =
      table?.t === "table" ? table.rows.find((r) => plain(r[0] ?? []) === "Model") : undefined;
    expect(plain(model?.[1] ?? [])).toBe("m|x");
    const quote = blocks.find((b) => b.t === "quote");
    expect(quote?.t === "quote" && quote.lines[1]).toContainEqual({
      t: "cite",
      id: "1796400000000-0",
    });
    expect(blocks.some((b) => b.t === "ul")).toBe(true);
  });
});
