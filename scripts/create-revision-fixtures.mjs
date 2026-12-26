// Self-contained test inputs. No production footage, narration or downloaded media.
import { execFileSync } from "node:child_process";
import { copyFileSync, mkdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve, join } from "node:path";

const requireCore = createRequire(new URL("../packages/core/package.json", import.meta.url));
const gsap = requireCore.resolve("gsap/dist/gsap.min.js");
const root = resolve(process.argv[2] ?? "hyperframes-bench");
mkdirSync(root); // refuse an existing destination
const fixtures = [
  { name: "reel", width: 1080, height: 1920, count: 4, hold: 2 },
  { name: "deck", width: 1080, height: 1920, count: 6, hold: 3 },
  { name: "film", width: 1920, height: 1080, count: 30, hold: 4 },
];

const manifest = [];
for (const { name, width, height, count, hold } of fixtures) {
  const dir = join(root, name);
  const duration = count * hold;
  mkdirSync(join(dir, "assets"), { recursive: true });
  mkdirSync(join(dir, "compositions"));
  copyFileSync(gsap, join(dir, "assets", "gsap.min.js"));
  // Quiet periodic calibration pulses make drift and gain changes measurable.
  execFileSync("ffmpeg", [
    "-v",
    "error",
    "-f",
    "lavfi",
    "-i",
    `aevalsrc=0.04*sin(2*PI*440*t)*lt(mod(t\\,1)\\,0.08):s=48000:d=${duration}`,
    join(dir, "assets", "sync.wav"),
  ]);
  const size = `data-width="${width}" data-height="${height}"`;
  const hosts = [];
  for (let i = 0; i < count; i++) {
    const id = "shot-" + i;
    const file = "compositions/" + id + ".html";
    const caption =
      name === "deck"
        ? `<p id="word-${i}" style="position:absolute;bottom:18%;font:54px sans-serif">Step ${i + 1} of ${count}</p>`
        : "";
    const animateCaption = caption
      ? `tl.fromTo("#word-${i}",{opacity:0},{opacity:1,duration:0.15},0.25);`
      : "";
    const label = `Sequence ${i + 1}`;
    hosts.push(
      `<div class="clip" id="host-${i}" data-composition-id="${id}" data-composition-src="${file}" ${size} data-start="${i * hold}" data-duration="${hold}" data-track-kind="graphics" data-track-index="0"></div>`,
    );
    writeFileSync(
      join(dir, file),
      `<template>
<section id="${id}" data-composition-id="${id}" ${size} style="position:absolute;inset:0;display:grid;place-items:center;color:white;background:${i % 2 ? "#254653" : "#15253c"}">
  <div id="title-${i}" style="font:bold 84px sans-serif">${label}</div>
  <div id="bar-${i}" style="position:absolute;left:15%;width:70%;height:18px;top:60%;background:#75eacc;transform-origin:left"></div>
  ${caption}
</section>
<script>
const tl=gsap.timeline({paused:true});
tl.fromTo("#title-${i}",{y:36,opacity:0},{y:0,opacity:1,duration:0.35},0);
tl.fromTo("#bar-${i}",{scaleX:0},{scaleX:1,duration:${hold},ease:"none"},0);
${animateCaption}
window.__timelines["${id}"]=tl;
</script>
</template>\n`,
    );
    if (i === 0) manifest.push({ name, project: name, file, before: label, after: "Revised 1" });
  }
  writeFileSync(
    join(dir, "index.html"),
    `<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Benchmark ${name}</title><script src="assets/gsap.min.js"></script>
<style>body{margin:0}#root{position:relative;width:${width}px;height:${height}px;overflow:hidden;background:#15253c}</style></head>
<body>
<div id="root" data-composition-id="main" data-start="0" data-duration="${duration}" data-fps="30" ${size}>
${hosts.join("\n")}
<audio id="sync" class="clip" src="assets/sync.wav" data-start="0" data-duration="${duration}" data-volume="1" data-track-index="1"></audio>
</div>
<script>window.__timelines=window.__timelines||{};window.__timelines.main=gsap.timeline({paused:true});</script>
</body></html>\n`,
  );
}
writeFileSync(join(root, "fixtures.json"), JSON.stringify(manifest, null, 2) + "\n");
console.log(join(root, "fixtures.json"));
