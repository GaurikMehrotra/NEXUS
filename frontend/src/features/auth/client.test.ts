import { safeNextPath } from "./client";

describe("safeNextPath", () => {
  it("keeps same-origin paths, queries and fragments", () => {
    expect(safeNextPath("/members?x=1#a")).toBe("/members?x=1#a");
    expect(safeNextPath("/")).toBe("/");
  });

  it.each([
    "https://evil.example/",
    "//evil.example/",
    "/\\evil.example",
    "javascript:alert(1)",
    "members",
    "",
    null,
    undefined,
  ])("rejects %s", (value) => {
    expect(safeNextPath(value)).toBe("/");
  });

  it("uses the given fallback", () => {
    expect(safeNextPath("//x", "/home")).toBe("/home");
  });
});
