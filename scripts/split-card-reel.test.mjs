import assert from "node:assert/strict";
import { test } from "node:test";
import { splitCardReel } from "./split-card-reel.mjs";

const narration = '<audio id="voice" data-track-index="2"></audio>';
const effects = '<audio id="fx" data-track-index="3"></audio>';
const captions =
  '<div data-composition-src="compositions/captions.html" data-track-kind="captions" data-track-index="4"></div>';
const index = `<div id="deck" data-composition-src="compositions/deck.html" data-start="0" data-duration="9" data-width="1080" data-height="1920"></div>${narration}${effects}${captions}`;
const deck = `<template>
<style>#root .card{opacity:0}</style>
<div id="root" data-composition-id="deck" data-width="1080" data-height="1920">
<section id="hook" class="card">Hello</section>
<section id="card-1" class="card"><h2 class="term" id="heading">A<br>term</h2></section>
<section id="outro" class="card">End</section>
</div>
<script>
const tl = gsap.timeline({paused:true});
tl.fromTo("#card-1",{opacity:1,y:1920},{y:0,duration:.34},2.500);
tl.set("#hook",{opacity:0},2.840);
tl.to("#heading",{opacity:1},2.670);
tl.fromTo("#outro",{opacity:1,y:1920},{y:0,duration:.34},6.000);
tl.set("#card-1",{opacity:0},6.340);
tl.set({},{},9);
window.__timelines["deck"] = tl;
</script>
</template>`;
test("rebase animation times, preserve transition handles and avoid existing tracks", () => {
  const result = splitCardReel(index, deck);
  assert.equal(result.files.size, 3);
  assert.ok(result.index.includes(narration + effects + captions));
  assert.ok(result.index.includes('data-timeline-label="A term"'));
  assert.match(result.index, /data-start="2\.500" data-duration="3\.840" data-track-index="5"/);
  assert.match(result.index, /data-start="6\.000" data-duration="3\.000"/);
  assert.ok(result.files.get("scene-card-1").includes('tl.to("#heading",{opacity:1},0.170);'));
  assert.ok(!result.files.get("scene-hook").includes("#heading"));
});
test("reject unsupported scripts, unknown targets, duplicate IDs and invalid cuts", () => {
  for (const invalid of [
    deck.replace("tl.to", "custom"),
    deck.replace("#heading", "#missing"),
    deck.replace('id="heading"', 'id="outro"'),
    deck.replace("2.840", "1.800"),
    deck.replace("2.670", "1.200"),
  ])
    assert.throws(() => splitCardReel(index, invalid));
});
