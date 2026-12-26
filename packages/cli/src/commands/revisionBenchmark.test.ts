import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  editOnce,
  median,
  parseFixtures,
  prepare,
  regressions,
  summarize,
  treeRssKiB,
} from "./revisionBenchmark.js";

const fixture = {
  name: "deck",
  project: "./deck",
  file: "compositions/title.html",
  before: "Hello",
  after: "Welcome",
};
const reference = {
  frames: 60,
  size: "1080x1920",
  fps: "30/1",
  video: "v",
  audio: "a",
  offsetMs: 0,
  endDeltaMs: 0,
};

describe("revision benchmarks", () => {
  it("rejects ambiguous edits and treats replacement text literally", () => {
    expect(editOnce("a hello b", "hello", "$&")).toBe("a $& b");
    expect(() => editOnce("a", "b", "c")).toThrow();
    expect(() => editOnce("a a", "a", "b")).toThrow();
  });
  it("requires distinct names, positive durations and local HTML edits", () => {
    expect(parseFixtures([fixture])).toEqual([fixture]);
    expect(() => parseFixtures([fixture, fixture])).toThrow();
    for (const file of ["/tmp/x.html", "a/../../x.html", "..\\outside.html", "a.wav"])
      expect(() => parseFixtures([{ ...fixture, file }])).toThrow();
    expect(() => parseFixtures([{ ...fixture, seconds: -1 }])).toThrow();
  });
  it("counts memory for the renderer and all descendants only", () => {
    expect(treeRssKiB(" 4 3 7\n1 0 500\n3 2 20\n2 1 10\n9 1 40\n", 2)).toBe(37);
  });
  it("distinguishes drift from media changes and tolerates one frame", () => {
    expect(regressions(reference, { ...reference, offsetMs: 33 })).toEqual([]);
    expect(regressions(reference, { ...reference, audio: "b", endDeltaMs: 34 })).toEqual([
      "audio",
      "audio timing",
    ]);
    expect(regressions(reference, { ...reference, frames: 59, video: "w" })).toEqual([
      "frames",
      "video",
    ]);
  });
  it("reports medians per scenario and retains mismatch counts", () => {
    expect(median([7, 1, 2, 4])).toBe(3);
    const sample = {
      name: "test",
      engine: "baseline",
      mode: "cold",
      output: reference,
      bytes: 100,
      reused: 4,
      capturedFrames: 56,
      elapsedMs: 30,
      run: 1,
      peakKiB: 700,
      differences: [],
    } as const;
    const rows = summarize([
      { ...sample, differences: [] },
      { ...sample, run: 2, elapsedMs: 800, differences: ["audio"] },
      { ...sample, run: 3, elapsedMs: 10, differences: [] },
      { ...sample, mode: "warm", differences: [] },
    ]);
    expect(rows).toMatchObject([
      { mode: "cold", elapsedMs: 30, mismatches: 1, runs: 3 },
      { mode: "warm", runs: 1 },
    ]);
  });
});

it("isolates project copies and restores the original scene for an audio-only revision", () => {
  const root = mkdtempSync(join(tmpdir(), "test-bench-input-"));
  try {
    const source = join(root, "source"),
      copy = join(root, "copy");
    mkdirSync(join(source, "compositions"), { recursive: true });
    const html = '<div data-duration="12"><audio data-volume="1"></audio></div>';
    writeFileSync(join(source, "index.html"), html);
    writeFileSync(join(source, fixture.file), "Hello");
    const change = prepare(source, copy, { ...fixture, seconds: 2 });
    change("cold");
    change("warm");
    expect(readFileSync(join(copy, "index.html"), "utf8")).toBe(html.replace("12", "2"));
    change("scene");
    expect(readFileSync(join(copy, fixture.file), "utf8")).toBe("Welcome");
    change("audio");
    expect(readFileSync(join(copy, fixture.file), "utf8")).toBe("Hello");
    expect(readFileSync(join(copy, "index.html"), "utf8")).toContain('data-volume="0.5"');
    expect(readFileSync(join(source, "index.html"), "utf8")).toBe(html);
    expect(readFileSync(join(source, fixture.file), "utf8")).toBe("Hello");
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
