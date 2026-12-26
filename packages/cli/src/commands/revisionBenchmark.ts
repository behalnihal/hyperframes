import { execFileSync, spawn } from "node:child_process";
import {
  cpSync,
  lstatSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { arch, cpus, platform, release, tmpdir, totalmem } from "node:os";
import { basename, dirname, isAbsolute, join, resolve, sep } from "node:path";

interface Fixture {
  name: string;
  project: string;
  file: string;
  before: string;
  after: string;
  seconds?: number;
}

function fixtureString(row: object, key: string): string {
  const value: unknown = Reflect.get(row, key);
  if (typeof value !== "string") throw Error("Invalid fixture field: " + key);
  return value;
}

function fixtureDuration(row: object) {
  const seconds = "seconds" in row ? row.seconds : undefined;
  if (
    seconds !== undefined &&
    (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds <= 0)
  )
    throw Error("seconds must be positive");
  return seconds;
}

function validateEditPath(file: string) {
  if (
    isAbsolute(file) ||
    file.includes("\\") ||
    file.split("/").includes("..") ||
    file.includes(":")
  )
    throw Error("Edit file must be inside the project");
}

function parseFixture(row: unknown): Fixture {
  if (!row || typeof row !== "object") throw Error("Invalid fixture");
  const name = fixtureString(row, "name");
  const project = fixtureString(row, "project");
  const file = fixtureString(row, "file");
  const before = fixtureString(row, "before");
  const after = fixtureString(row, "after");
  if (!/^[\w.-]+$/.test(name) || !project || !file.endsWith(".html") || !before || after === before)
    throw Error("Invalid fixture. Supply name, project, file, before and after.");
  const seconds = fixtureDuration(row);
  validateEditPath(file);
  return { name, project, file, before, after, seconds };
}

export function parseFixtures(data: unknown): Fixture[] {
  if (!Array.isArray(data) || !data.length) throw Error("Expected a non-empty fixture array");
  const names = new Set<string>();
  return data.map((row: unknown) => {
    const fixture = parseFixture(row);
    if (names.has(fixture.name)) throw Error("Duplicate fixture name");
    names.add(fixture.name);
    return fixture;
  });
}

export function median(values: number[]) {
  const sorted = [...values].sort((a, b) => a - b);
  if (!sorted.length) throw Error("No measurements");
  const mid = Math.floor(sorted.length / 2);
  return (sorted[mid]! + sorted[Math.floor((sorted.length - 1) / 2)]!) / 2;
}

export function treeRssKiB(snapshot: string, root: number) {
  const children = new Map<number, number[]>();
  const rss = new Map<number, number>();
  for (const line of snapshot.trim().split("\n")) {
    const [pid, ppid, kb] = line.trim().split(/\s+/).map(Number);
    if (pid === undefined || ppid === undefined || kb === undefined) continue;
    rss.set(pid, kb);
    const group = children.get(ppid) ?? [];
    group.push(pid);
    children.set(ppid, group);
  }
  let sum = 0;
  const queue = [root];
  for (const pid of queue) {
    sum += rss.get(pid) ?? 0;
    queue.push(...(children.get(pid) ?? []));
  }
  return sum;
}

const settings = [
  "--quality",
  "draft",
  "--fps",
  "30",
  "--workers",
  "2",
  "--no-browser-gpu",
  "--json",
];
function execute(bin: string, args: string[]) {
  return execFileSync(bin, args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();
}

// Run an actual CLI in a separate process so both versions pay startup and encoder costs.
async function render(cli: string, project: string, cache: string, out: string) {
  const start = performance.now();
  const child = spawn(process.execPath, [cli, "render", project, "--output", out, ...settings], {
    cwd: dirname(project),
    stdio: ["ignore", "pipe", "pipe"],
    env: {
      ...process.env,
      HYPERFRAMES_CACHE_DIR: cache,
      HYPERFRAMES_NO_UPDATE_CHECK: "1",
      HYPERFRAMES_SKIP_SKILLS: "1",
      HYPERFRAMES_NO_TELEMETRY: "1",
      HF_SEGMENTED_CAPTURE: "false",
    },
  });
  let log = "",
    peakKiB = 0;
  for (const stream of [child.stdout, child.stderr])
    stream.on("data", (chunk) => {
      log += chunk;
    });
  const timer = setInterval(() => {
    if (child.pid) {
      try {
        peakKiB = Math.max(
          peakKiB,
          treeRssKiB(execute("ps", ["-axo", "pid=,ppid=,rss="]), child.pid),
        );
      } catch {
        /* A missing sample is handled below. */
      }
    }
  }, 150);
  try {
    await new Promise<void>((done, reject) => {
      child.once("error", reject);
      child.once("close", (code) =>
        code === 0 ? done() : reject(Error("Render failed: " + log.slice(-1400))),
      );
    });
  } finally {
    clearInterval(timer);
  }
  const elapsedMs = Math.round(performance.now() - start);
  if (!peakKiB) throw Error("No process memory readings. Check access to ps.");
  const reused = [...log.matchAll(/\[static-dedup\] reused (\d+)\//g)].reduce(
    (n, m) => n + Number(m[1]),
    0,
  );
  return { elapsedMs, peakKiB, bytes: statSync(out).size, reused };
}

// Decode both tracks. Hashing container bytes would flag harmless metadata changes.
export function inspectOutput(file: string) {
  const info = JSON.parse(
    execute("ffprobe", [
      "-v",
      "error",
      "-show_entries",
      "stream=codec_type,width,height,nb_frames,start_time,duration,avg_frame_rate",
      "-of",
      "json",
      file,
    ]),
  );
  const video = info.streams.find((s: { codec_type: string }) => s.codec_type === "video");
  const audio = info.streams.find((s: { codec_type: string }) => s.codec_type === "audio");
  if (!audio || !video || !Number.isInteger(Number(video.nb_frames)) || Number(video.nb_frames) < 1)
    throw Error("Expected MP4 with audio and counted video frames");
  const hashes = execute("ffmpeg", [
    "-v",
    "error",
    "-xerror",
    "-i",
    file,
    "-map",
    "0:v:0",
    "-map",
    "0:a:0",
    "-f",
    "streamhash",
    "-hash",
    "sha256",
    "-",
  ]).split("\n");
  const offset = Number(audio.start_time) - Number(video.start_time);
  const end = offset + Number(audio.duration) - Number(video.duration);
  if (!Number.isFinite(end) || !hashes[0] || !hashes[1])
    throw Error("Cannot verify stream timing or hashes");
  return {
    frames: Number(video.nb_frames),
    size: [video.width, video.height].join("x"),
    fps: String(video.avg_frame_rate),
    offsetMs: offset * 1000,
    endDeltaMs: end * 1000,
    video: hashes[0],
    audio: hashes[1],
  };
}
type Output = ReturnType<typeof inspectOutput>;
export function regressions(ref: Output, out: Output) {
  const errors: string[] = [];
  for (const key of ["frames", "size", "fps", "video", "audio"] as const)
    if (ref[key] !== out[key]) errors.push(key);
  if (
    Math.abs(out.offsetMs - ref.offsetMs) > 1000 / 30 ||
    Math.abs(out.endDeltaMs - ref.endDeltaMs) > 1000 / 30
  )
    errors.push("audio timing");
  return errors;
}

export function editOnce(text: string, before: string, after: string) {
  const parts = text.split(before);
  if (parts.length !== 2) throw Error("Expected exactly one visual edit target");
  return parts.join(after);
}

// Each trial has its own project and application cache. Never pass the source project to a CLI.
export function prepare(source: string, dir: string, f: Fixture) {
  if (dir.startsWith(source + sep) || source === dir)
    throw Error("The benchmark directory must be outside the project");
  const ignored = new Set([".git", ".hyperframes", "node_modules", "renders", "qa", ".env"]);
  cpSync(source, dir, {
    recursive: true,
    filter: (path) => {
      if (ignored.has(basename(path))) return false;
      if (lstatSync(path).isSymbolicLink())
        throw Error("Symlinks are not supported in revision fixtures");
      return true;
    },
  });
  const root = join(dir, "index.html"),
    scene = join(dir, f.file);
  let html = readFileSync(root, "utf8");
  if (f.seconds !== undefined) {
    const match = /data-duration="([\d.]+)"/.exec(html);
    if (!match || Number(match[1]) < f.seconds) throw Error("Invalid root duration for " + f.name);
    html = html.replace(match[0], `data-duration="${f.seconds}"`);
    writeFileSync(root, html);
  }
  const original = readFileSync(scene, "utf8");

  const audio = html.replace(/(<audio\b[^>]*?\bdata-volume=")1"/, (_, prefix) => prefix + '0.5"');
  if (audio === html) throw Error("Expected an audio clip with data-volume set to 1");
  const visual = editOnce(original, f.before, f.after);
  return (mode: Mode) => {
    if (mode === "audio") {
      if (root !== scene && readFileSync(scene, "utf8") !== original)
        writeFileSync(scene, original);
      writeFileSync(root, audio);
    }
    if (mode === "scene") {
      writeFileSync(scene, visual);
    }
  };
}
const modes = ["cold", "warm", "scene", "audio"] as const;
type Mode = (typeof modes)[number];
type Engine = "baseline" | "fork";
type Sample = Awaited<ReturnType<typeof render>> & {
  name: string;
  engine: Engine;
  run: number;
  mode: Mode;
  capturedFrames: number;
  output: Output;
  differences: string[];
};

export function summarize(samples: Sample[]) {
  const groups = new Map<string, Sample[]>();
  for (const s of samples) {
    const key = [s.name, s.engine, s.mode].join("/");
    const group = groups.get(key) ?? [];
    group.push(s);
    groups.set(key, group);
  }
  return [...groups.values()].map((group) => {
    const { name, engine, mode } = group[0]!;
    return {
      name,
      engine,
      mode,
      runs: group.length,
      elapsedMs: median(group.map((x) => x.elapsedMs)),
      peakKiB: median(group.map((x) => x.peakKiB)),
      capturedFrames: median(group.map((x) => x.capturedFrames)),
      bytes: median(group.map((x) => x.bytes)),
      mismatches: group.filter((s) => s.differences.length).length,
    };
  });
}

interface RevisionTrial {
  source: string;
  f: Fixture;
  cli: Record<Engine, string>;
  refs: Map<Mode, Output>;
  runs: number;
}

async function runTrial(trial: RevisionTrial, engine: Engine, run: number) {
  const { source, f, cli, runs } = trial;
  const samples: Sample[] = [];
  const work = mkdtempSync(join(tmpdir(), "hf-revision-"));
  try {
    const project = join(work, "project");
    const change = prepare(source, project, f);
    for (const mode of modes) {
      console.error(`${f.name} ${engine} ${run}/${runs} ${mode}`);
      change(mode);
      const out = join(work, mode + ".mp4");
      const stats = await render(cli[engine], project, join(work, "cache"), out);
      const output = inspectOutput(out);
      const reference = await referenceFor(mode, output, work, trial);
      const differences = regressions(reference, output);
      const capturedFrames = output.frames - stats.reused;
      if (capturedFrames < 0) throw Error("Unexpected frame reuse count");
      samples.push({
        name: f.name,
        engine,
        run,
        mode,
        ...stats,
        capturedFrames,
        output,
        differences,
      });
    }
  } finally {
    rmSync(work, { recursive: true, force: true });
  }
  return samples;
}

async function referenceFor(
  mode: Mode,
  output: Output,
  work: string,
  trial: RevisionTrial,
): Promise<Output> {
  const { source, f, refs, cli } = trial;
  const key = mode === "warm" ? "cold" : mode;
  const existing = refs.get(key);
  if (existing) return existing;
  if (key === "cold") {
    refs.set(key, output);
    return output;
  }
  // Compare edits with a clean export that has no inherited cache entries.
  const clean = join(work, "fresh-" + mode);
  prepare(source, clean, f)(mode);
  const file = clean + ".mp4";
  await render(cli.baseline, clean, clean + "-cache", file);
  const reference = inspectOutput(file);
  const base = refs.get("cold")!;
  if (key === "scene" && reference.video === base.video)
    throw Error("Scene edit is invisible in " + f.name);
  if (key === "audio" && (reference.audio === base.audio || reference.video !== base.video))
    throw Error("Audio edit must change only the sound in " + f.name);
  refs.set(key, reference);
  return reference;
}

export async function runRevisions(manifest: string, baseline: string, fork: string, runs: number) {
  if (platform() !== "darwin" && platform() !== "linux")
    throw Error("Revision benchmarks require macOS or Linux ps");
  const fixtures = parseFixtures(JSON.parse(readFileSync(manifest, "utf8")));
  const cli = { baseline: resolve(baseline), fork: resolve(fork) };
  const version = (file: string) => execute(process.execPath, [file, "--version"]);
  const system = {
    platform: platform(),
    release: release(),
    arch: arch(),
    cpu: cpus()[0]?.model,
    logicalCpus: cpus().length,
    ram: totalmem(),
    node: process.version,
    ffmpeg: execute("ffmpeg", ["-version"]).split("\n")[0],
    ffprobe: execute("ffprobe", ["-version"]).split("\n")[0],
    chrome: process.env.HYPERFRAMES_BROWSER_PATH
      ? execute(process.env.HYPERFRAMES_BROWSER_PATH, ["--version"])
      : "auto",
    baseline: version(cli.baseline),
    fork: version(cli.fork),
  };
  const samples: Sample[] = [];
  for (const f of fixtures) {
    const source = resolve(dirname(manifest), f.project);
    const refs = new Map<Mode, Output>();
    const trial = { source, f, cli, refs, runs };
    for (let run = 1; run <= runs; run++) {
      const order: Engine[] = run % 2 ? ["baseline", "fork"] : ["fork", "baseline"];
      for (const engine of order) {
        samples.push(...(await runTrial(trial, engine, run)));
      }
    }
  }
  return {
    system,
    settings,
    fixtures: fixtures.map(({ name, seconds }) => ({ name, seconds })),
    runs,
    summary: summarize(samples),
    samples,
  };
}
