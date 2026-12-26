// Opt-in export for the flat, generated card-deck format. Never execute user scripts.
// Only accept the known line-oriented emitter language. Never partially migrate a deck.
import { cpSync, lstatSync, mkdirSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import { dirname, join, resolve, sep } from "node:path";
import { pathToFileURL } from "node:url";

const seconds = (n) => n.toFixed(3);

function deckHost(index) {
  const host = index.match(
    /<div id="deck" [^>]*data-composition-src="compositions\/deck\.html"[^>]*><\/div>/,
  )?.[0];
  const length = Number(host?.match(/data-duration="([\d.]+)"/)?.[1]);
  if (
    !host ||
    !(length > 0) ||
    !host.includes('data-start="0"') ||
    !host.includes('data-width="1080" data-height="1920"')
  )
    throw Error("Expected a 1080×1920 deck host at time zero");
  return { host, length };
}

function parseCards(markup) {
  const owners = new Map();
  const cards = markup.split(/\r?\n/).map((line, i) => {
    const id = line.match(/^<section id="(hook|card-\d+|outro)" .*<\/section>$/)?.[1];
    if (!id || (i === 0) !== (id === "hook"))
      throw Error("Unsupported section near line " + (i + 1));
    const card = { id, line, start: i === 0 ? 0 : undefined, end: undefined, actions: [] };
    for (const [, key] of line.matchAll(/\sid="([^"]+)"/g)) {
      if (owners.has(key)) throw Error("Repeated element ID: " + key);
      owners.set(key, card);
    }
    return card;
  });
  if (cards.at(-1)?.id !== "outro") throw Error("Missing outro");
  return { cards, owners };
}

function parseAction(line, owners) {
  const call =
    line.match(/^(tl\.(?:to|fromTo|set)\("#([\w-]+)[^"]*",.*?,)([\d.]+)(\);)$/) ??
    line.match(/^(packet\("([\w-]+)",)([\d.]+)(,[\d.]+\);)$/);
  const card = call && owners.get(call[2]);
  if (!card || !Number.isFinite(Number(call[3])))
    throw Error("Unsupported deck action: " + line.slice(0, 80));
  const [, prefix, target, time, suffix] = call;
  return { card, prefix, target, time, suffix };
}

function assignActions(commands, owners) {
  for (const line of commands.trim().split(/\r?\n/)) {
    const { card, prefix, target, time, suffix } = parseAction(line, owners);
    if (prefix === `tl.set("#${card.id}",{opacity:0},`) {
      if (card.end !== undefined) throw Error("Repeated scene exit");
      card.end = Number(time);
      continue;
    }
    if (target === card.id && prefix.startsWith(`tl.fromTo("#${card.id}",{opacity:1,y:1920},`)) {
      if (card.start !== undefined) throw Error("Repeated scene entry");
      card.start = Number(time);
    }
    card.actions.push({ prefix, at: Number(time), suffix });
  }
}

function validateCut(id, start, end, length, previous) {
  if (
    !Number.isFinite(start) ||
    !Number.isFinite(end) ||
    end <= start ||
    end > length ||
    (previous && (start <= previous.start || start > previous.end))
  )
    throw Error("Invalid cut for " + id);
}

export function splitCardReel(index, deck) {
  const { host, length } = deckHost(index);
  const parts = deck
    .trim()
    .match(
      /^<template>\s*<style>([\s\S]*?)<\/style>\s*(<div id="root" data-composition-id="deck"[^>]*>)\s*([\s\S]*?)\s*<\/div>\s*<script>\s*(const tl = gsap.timeline\(\{paused:true\}\);\s*(?:function packet\(key, at, duration\) \{[\s\S]*?\n\})?)\s*([\s\S]*?)\s*tl\.set\(\{\},\{\},[\d.]+\);\s*window\.__timelines\["deck"\] = tl;\s*<\/script>\s*<\/template>$/,
    );
  if (!parts) throw Error("Unrecognized card generator layout");
  const [, css, root, markup, setup, commands] = parts;
  const { cards, owners } = parseCards(markup);
  assignActions(commands, owners);
  // Avoid colliding with pre-existing narration, effect or caption tracks.
  const reserved = new Set(
    [...index.replace(host, "").matchAll(/data-track-index="(\d+)"/g)].map((m) => Number(m[1])),
  );
  const lanes = [];
  for (let n = 1; lanes.length < 2; n++) if (!reserved.has(n)) lanes.push(n);
  const files = new Map();
  const hosts = cards.map(({ id, line, start, end, actions }, i) => {
    if (i === cards.length - 1) end = length;
    validateCut(id, start, end, length, cards[i - 1]);
    const duration = seconds(end - start);
    const name = "scene-" + id;
    const local = actions.map(({ prefix, at, suffix }) => {
      if (at < start || at >= end) throw Error("Action outside " + id);
      return prefix + seconds(at - start) + suffix;
    });
    // Keep the outgoing scene mounted for the complete incoming slide.
    // A transparent wrapper lets the previous card show through during overlap.
    files.set(
      name,
      `<template>
<style>${css}
#root {background:transparent}
#root #${id} {opacity:1}
</style>
${root.replace('data-composition-id="deck"', `data-composition-id="${name}"`)}
${line}
</div>
<script>
${setup}
${local.join("\n")}
tl.set({},{},${duration});
window.__timelines["${name}"] = tl;
</script>
</template>
`,
    );
    const title = line
      .match(/<h2 class="term"[^>]*>(.*?)<\/h2>/)?.[1]
      .replace(/<br\s*\/?>/g, " ")
      .replace(/<[^>]+>/g, "")
      .replaceAll('"', "&quot;");
    const label = title || id[0].toUpperCase() + id.slice(1).replace("-", " ");
    return `<div id="host-${id}" data-timeline-label="${label}" class="clip" data-composition-id="${name}" data-composition-src="compositions/${name}.html" data-start="${seconds(start)}" data-duration="${duration}" data-track-index="${lanes[i % 2]}" data-track-kind="graphics" data-width="1080" data-height="1920" style="position:absolute;inset:0;z-index:${i}"></div>`;
  });
  return { index: index.replace(host, () => hosts.join("\n    ")), files };
}

function exportDeck(source, dest) {
  if (!source || !dest) throw Error("Provide source project and a new output directory");
  const from = realpathSync(source),
    to = resolve(dest);
  if (to === from || (realpathSync(dirname(to)) + sep).startsWith(from + sep))
    throw Error("Choose an output outside the source project");
  const result = splitCardReel(
    readFileSync(join(from, "index.html"), "utf8"),
    readFileSync(join(from, "compositions/deck.html"), "utf8"),
  );
  mkdirSync(to);
  for (const folder of ["assets", "compositions"])
    cpSync(join(from, folder), join(to, folder), {
      recursive: true,
      filter: (path) => {
        if (lstatSync(path).isSymbolicLink())
          throw Error("Linked assets must be bundled before export");
        return path !== join(from, "compositions", "deck.html");
      },
    });
  for (const [name, html] of result.files)
    writeFileSync(join(to, "compositions", name + ".html"), html, { flag: "wx" });
  writeFileSync(join(to, "index.html"), result.index);
  console.log(`Exported ${result.files.size} scenes to ${to}`);
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  exportDeck(process.argv[2], process.argv[3]);
