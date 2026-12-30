import { describe, expect, it } from "vitest";
import { toSlug, uniqueSlug } from "../src/slugs.js";

describe("toSlug", () => {
  it("lowercases and removes accents and punctuation", () => {
    expect(toSlug("Crème Brûlée!")).toBe("creme-brulee");
  });
  it("rejects titles with nothing usable", () => {
    expect(() => toSlug("!!!")).toThrow(RangeError);
  });
});

describe("uniqueSlug", () => {
  it("returns the plain slug when it is free", () => {
    expect(uniqueSlug("Hello World", [])).toBe("hello-world");
  });
  it("adds the first free number, starting at 2", () => {
    expect(uniqueSlug("Hello World", ["hello-world", "hello-world-2"])).toBe("hello-world-3");
  });
});
