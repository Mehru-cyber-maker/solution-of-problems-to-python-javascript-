/**
 * The report as a PDF (ADR-0013, decision 2), built in the browser with @react-pdf/renderer from the same
 * parsed Markdown as the page. Loaded only when someone clicks "Download PDF". Uses the PDF standard fonts, so
 * nothing is fetched; characters those fonts lack are replaced.
 */
import { Document, Page, StyleSheet, Text, View, pdf } from "@react-pdf/renderer";

import type { Block, Inline } from "@/lib/reports/markdown";

const s = StyleSheet.create({
  page: { padding: 40, fontSize: 9.5, fontFamily: "Helvetica", color: "#111827", lineHeight: 1.4 },
  meta: { fontSize: 8, color: "#4b5563", marginBottom: 12 },
  h1: { fontSize: 16, fontFamily: "Helvetica-Bold", marginBottom: 6 },
  h2: { fontSize: 12, fontFamily: "Helvetica-Bold", marginTop: 10, marginBottom: 4 },
  h3: { fontSize: 10.5, fontFamily: "Helvetica-Bold", marginTop: 6, marginBottom: 3 },
  p: { marginBottom: 5 },
  quote: {
    borderLeft: "2pt solid #a78bfa",
    paddingLeft: 8,
    marginBottom: 5,
    fontFamily: "Helvetica-Oblique",
  },
  table: { marginBottom: 6, borderTop: "0.5pt solid #9ca3af" },
  row: { flexDirection: "row", borderBottom: "0.5pt solid #d1d5db" },
  head: { fontFamily: "Helvetica-Bold", backgroundColor: "#f3f4f6" },
  cell: { flex: 1, padding: 2.5, fontSize: 8 },
  li: { flexDirection: "row", marginBottom: 2 },
  bullet: { width: 10 },
  code: { fontFamily: "Courier", fontSize: 8.5 },
  cite: { fontFamily: "Courier", fontSize: 8.5, color: "#0e7490" },
  footer: {
    position: "absolute",
    bottom: 20,
    left: 40,
    right: 40,
    fontSize: 7.5,
    color: "#6b7280",
  },
});

const REPLACE: Record<string, string> = {
  "→": "->",
  "←": "<-",
  "−": "-",
  "⚠": "(!)",
  "×": "x",
  "≥": ">=",
  "≤": "<=",
};
/** The standard PDF fonts cover Latin-1; anything else becomes a close ASCII form or "?". */
export const pdfSafe = (t: string) => t.replace(/[^\u0000-ÿ–—‘’“”•…]/g, (ch) => REPLACE[ch] ?? "?");

function Runs({ c }: { c: readonly Inline[] }) {
  return (
    <>
      {c.map((x, i) => {
        switch (x.t) {
          case "text":
            return pdfSafe(x.v);
          case "code":
            return (
              <Text key={i} style={s.code}>
                {pdfSafe(x.v)}
              </Text>
            );
          case "cite":
            return (
              <Text key={i} style={s.cite}>
                msg:{x.id}
              </Text>
            );
          case "strong":
            return (
              <Text key={i} style={{ fontFamily: "Helvetica-Bold" }}>
                <Runs c={x.c} />
              </Text>
            );
          case "em":
            return (
              <Text key={i} style={{ fontFamily: "Helvetica-Oblique" }}>
                <Runs c={x.c} />
              </Text>
            );
        }
      })}
    </>
  );
}

function ReportDocument({
  title,
  meta,
  blocks,
}: {
  title: string;
  meta: string;
  blocks: readonly Block[];
}) {
  return (
    <Document title={pdfSafe(title)} author="DroneNet Sentinel" creator="DroneNet Sentinel">
      <Page size="A4" style={s.page} wrap>
        <Text style={s.meta}>{pdfSafe(meta)}</Text>
        {blocks.map((b, i) => {
          switch (b.t) {
            case "h":
              return (
                <Text
                  key={i}
                  style={b.level === 1 ? s.h1 : b.level === 2 ? s.h2 : s.h3}
                  minPresenceAhead={30}
                >
                  <Runs c={b.c} />
                </Text>
              );
            case "p":
              return (
                <Text key={i} style={s.p}>
                  <Runs c={b.c} />
                </Text>
              );
            case "quote":
              return (
                <View key={i} style={s.quote}>
                  {b.lines.map((l, j) => (
                    <Text key={j}>
                      <Runs c={l} />
                    </Text>
                  ))}
                </View>
              );
            case "ul":
              return (
                <View key={i} style={s.p}>
                  {b.items.map((it, j) => (
                    <View key={j}>
                      <View style={s.li}>
                        <Text style={s.bullet}>•</Text>
                        <Text style={{ flex: 1 }}>
                          <Runs c={it.c} />
                        </Text>
                      </View>
                      {it.sub.map((sub, k) => (
                        <View key={k} style={[s.li, { paddingLeft: 12 }]}>
                          <Text style={s.bullet}>-</Text>
                          <Text style={{ flex: 1 }}>
                            <Runs c={sub} />
                          </Text>
                        </View>
                      ))}
                    </View>
                  ))}
                </View>
              );
            case "table":
              return (
                <View key={i} style={s.table}>
                  <View style={[s.row, s.head]}>
                    {b.head.map((h, j) => (
                      <Text key={j} style={s.cell}>
                        <Runs c={h} />
                      </Text>
                    ))}
                  </View>
                  {b.rows.map((r, j) => (
                    <View key={j} style={s.row} wrap={false}>
                      {r.map((cell, k) => (
                        <Text key={k} style={s.cell}>
                          <Runs c={cell} />
                        </Text>
                      ))}
                    </View>
                  ))}
                </View>
              );
          }
        })}
        <Text
          style={s.footer}
          fixed
          render={({ pageNumber, totalPages }) =>
            `DroneNet Sentinel report · page ${pageNumber} of ${totalPages}`
          }
        />
      </Page>
    </Document>
  );
}

export async function reportPdfBlob(
  title: string,
  meta: string,
  blocks: readonly Block[],
): Promise<Blob> {
  return pdf(<ReportDocument title={title} meta={meta} blocks={blocks} />).toBlob();
}
