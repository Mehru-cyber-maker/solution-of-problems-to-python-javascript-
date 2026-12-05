import { expect, test } from "@playwright/test";

/** docs/review.md S-5: no page can be framed (clickjacking of Approve/Reject), and cheap hardening headers. */
for (const path of ["/", "/login", "/alerts"]) {
  test(`${path} sends the security headers`, async ({ request }) => {
    const res = await request.get(path, { maxRedirects: 0 });
    const h = res.headers();
    expect(h["x-frame-options"]).toBe("DENY");
    expect(h["content-security-policy"]).toContain("frame-ancestors 'none'");
    expect(h["x-content-type-options"]).toBe("nosniff");
    expect(h["referrer-policy"]).toBe("strict-origin-when-cross-origin");
    expect(h["permissions-policy"]).toContain("camera=()");
    expect(h["x-powered-by"]).toBeUndefined();
  });
}
