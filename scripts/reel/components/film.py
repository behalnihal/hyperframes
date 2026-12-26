"""Shared generator for single-timeline portrait films, compatible with shortkit consumers."""

import json
import re
from pathlib import Path

from ..project import load, local, save

CUTS = {"1.0.0": {"fade", "cut"}, "1.1.0": {"fade", "cut", "drop"}}

W, H = 1080, 1920
FAM = {
    "ab": ("'Archivo Black',sans-serif", 400),
    "in": ("Inter,sans-serif", 800),
    "inr": ("Inter,sans-serif", 600),
    "mo": ("'JetBrains Mono',monospace", 700),
    "pf": ("'Playfair Display',serif", 800),
}


class Film:
    def __init__(self, root, bg, tail=1.5, cut="fade", *, version):
        if version not in CUTS or cut not in CUTS[version]:
            raise ValueError(f"Unsupported film transition {cut!r} for components {version}")
        self.version = version
        self.root = Path(root)
        self.bg = bg
        self.words = load(local(self.root, "assets/audio/transcript.json"))
        if not self.words:
            raise ValueError("Film requires a non-empty assets/audio/transcript.json")
        last = self.words[-1]
        self.audio_end = last.get("end", last["start"] + 0.5)
        self.END = round(self.audio_end + tail, 2)
        self.cut = cut
        self.scenes = []  # (id, t_in)
        self.html = {}
        self.js = []
        self.bg_html = []
        self.fg_html = []

    # ---------------------------------------------------------- timing
    def T(self, i, expect, off=0.0):
        got = self.words[i]["text"].lower()
        if expect.lower() not in got:
            raise ValueError(f"word {i} is {got!r}, expected {expect!r}")
        return round(self.words[i]["start"] + off, 3)

    def scene(self, sid, t_in):
        self.scenes.append((sid, round(t_in, 3)))
        self.html[sid] = []
        return sid

    def s_in(self, sid):
        return dict(self.scenes)[sid]

    def s_out(self, sid):
        ids = [s for s, _ in self.scenes]
        k = ids.index(sid)
        return self.scenes[k + 1][1] if k + 1 < len(ids) else self.END

    # ---------------------------------------------------------- markup
    def raw(self, sc, h):
        (self.html[sc] if sc else self.fg_html).append(h)

    def txt(
        self,
        sc,
        id_,
        y,
        text,
        size,
        color,
        font="ab",
        x=80,
        w=920,
        align="center",
        extra="",
        show=False,
        cls="",
    ):
        fam, wt = FAM[font]
        op = "opacity:1;" if show else ""
        self.raw(
            sc,
            f'<div id="{id_}" class="t {cls}" style="left:{x}px;top:{y}px;width:{w}px;text-align:{align};'
            f'font-family:{fam};font-weight:{wt};font-size:{size}px;color:{color};{op}{extra}">{text}</div>',
        )

    def box(self, sc, id_, x, y, w, h, extra="", show=False, cls=""):
        op = "opacity:1;" if show else ""
        self.raw(
            sc,
            f'<div id="{id_}" class="t {cls}" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;{op}{extra}"></div>',
        )

    def svg(self, sc, id_, inner, show=True):
        op = "" if show else ' style="opacity:0"'
        self.raw(
            sc,
            f'<svg id="{id_}" class="g" width="{W}" height="{H}" viewBox="0 0 {W} {H}"{op}>{inner}</svg>',
        )

    # ---------------------------------------------------------- motion
    def tw(self, s):
        self.js.append(s)

    def fin(self, sel, at, dy=30, d=0.35):
        self.tw(
            f'tl.fromTo("{sel}",{{opacity:0,y:{dy}}},{{opacity:1,y:0,duration:{d},ease:"power3.out",immediateRender:false}},{at:.3f});'
        )

    def fx(self, sel, at, dx=-40, d=0.35):
        self.tw(
            f'tl.fromTo("{sel}",{{opacity:0,x:{dx}}},{{opacity:1,x:0,duration:{d},ease:"power3.out",immediateRender:false}},{at:.3f});'
        )

    def pop(self, sel, at, s=0.4, d=0.35):
        self.tw(
            f'tl.fromTo("{sel}",{{opacity:0,scale:{s},transformOrigin:"50% 50%"}},{{opacity:1,scale:1,duration:{d},ease:"back.out(2)",immediateRender:false}},{at:.3f});'
        )

    def slam(self, sel, at, s=1.7):
        self.tw(
            f'tl.fromTo("{sel}",{{opacity:0,scale:{s}}},{{opacity:1,scale:1,duration:0.3,ease:"power4.out",immediateRender:false}},{at:.3f});'
        )

    def stamp(self, sel, at, rot=-6):
        self.tw(
            f'tl.fromTo("{sel}",{{opacity:0,scale:1.9,rotation:{rot - 8}}},{{opacity:1,scale:1,rotation:{rot},duration:0.3,ease:"back.out(1.6)",immediateRender:false}},{at:.3f});'
        )

    def draw(self, sel, at, d=0.6):
        self.tw(
            f'tl.fromTo("{sel}",{{strokeDashoffset:1}},{{strokeDashoffset:0,duration:{d},ease:"power2.inOut",immediateRender:false}},{at:.3f});'
        )

    def fade(self, sel, at, d=0.3, to=1):
        self.tw(
            f'tl.fromTo("{sel}",{{opacity:0}},{{opacity:{to},duration:{d},immediateRender:false}},{at:.3f});'
        )

    def out(self, sel, at, d=0.25):
        self.tw(f"tl.to({json.dumps(sel)},{{opacity:0,duration:{d}}},{at:.3f});")

    def type_on(self, sel, at, d=0.6, steps=14):
        self.tw(
            f'tl.fromTo("{sel}",{{opacity:1,clipPath:"inset(0 100% 0 0)"}},{{opacity:1,clipPath:"inset(0 0% 0 0)",duration:{d},ease:"steps({steps})",immediateRender:false}},{at:.3f});'
        )

    def shake(self, sel, at, amp=12, n=7):
        self.tw(
            f'tl.fromTo("{sel}",{{x:0}},{{x:{amp},duration:0.05,repeat:{n},yoyo:true,immediateRender:false}},{at:.3f});'
        )

    def count(self, el_id, at, v0, v1, d, fmt="int", ease="power2.out"):
        """Tween a number into an element's text. fmt: int | comma | a JS expression of o.v."""
        expr = {"int": "Math.round(o.v)", "comma": "Math.round(o.v).toLocaleString('en-US')"}.get(
            fmt, fmt
        )
        self.tw(
            f'{{const o={{v:{v0}}};tl.fromTo(o,{{v:{v0}}},{{v:{v1},duration:{d},ease:"{ease}",immediateRender:false,'
            f'onUpdate:()=>{{document.getElementById("{el_id}").textContent={expr};}}}},{at:.3f});}}'
        )

    # ---------------------------------------------------------- output
    def _scene_transitions(self):
        timeline = self.js.copy()
        for k, (sid, tin) in enumerate(self.scenes):
            if k > 0:
                if self.cut == "cut":
                    timeline.append(
                        f'tl.fromTo("#{sid}",{{opacity:0}},{{opacity:1,duration:0.01,immediateRender:false}},{tin:.3f});'
                    )
                else:
                    timeline.append(
                        f'tl.fromTo("#{sid}",{{opacity:0}},{{opacity:1,duration:0.2,immediateRender:false}},{tin:.3f});'
                    )
            if k + 1 < len(self.scenes):
                to = self.scenes[k + 1][1]
                if self.cut == "cut":
                    timeline.append(f'tl.to("#{sid}",{{opacity:0,duration:0.01}},{to:.3f});')
                elif self.cut == "drop":
                    timeline.append(
                        f'tl.to("#{sid}",{{opacity:0,y:260,duration:0.3,ease:"power2.in"}},{to - 0.3:.3f});'
                    )
                else:
                    timeline.append(
                        f'tl.to("#{sid}",{{opacity:0,y:-40,duration:0.22,ease:"power2.in"}},{to - 0.22:.3f});'
                    )
        return timeline

    def write(self, css, comp_id="film"):
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", comp_id) or not self.scenes:
            raise ValueError("Provide a valid composition ID and at least one scene")
        for name in ("assets/gsap.min.js", "assets/audio/voice.wav"):
            if not local(self.root, name).is_file():
                raise ValueError(f"Missing film asset: {name}")
        timeline = self._scene_transitions()
        first = self.scenes[0][0]
        base = f"""
#root{{position:absolute;inset:0;overflow:hidden;background:{self.bg}}}
#root .scene{{position:absolute;left:0;top:0;width:{W}px;height:{H}px;opacity:0}}
#root #{first}{{opacity:1}}
#root .t{{position:absolute;line-height:1.08;opacity:0}}
#root .g{{position:absolute;left:0;top:0;overflow:visible}}
#root .dr{{stroke-dasharray:1;stroke-dashoffset:1}}
"""
        scenes = "".join(
            f'<div id="{sid}" class="scene">{"".join(self.html[sid])}</div>'
            for sid, _ in self.scenes
        )
        film = f"""<template>
<style>{base}{css}</style>
<div id="root" data-composition-id="{comp_id}" data-width="{W}" data-height="{H}" data-layout-allow-overlap data-layout-allow-overflow>
{"".join(self.bg_html)}
{scenes}
{"".join(self.fg_html)}
</div>
<script>
const tl = gsap.timeline({{paused:true}});
{chr(10).join(timeline)}
tl.set({{}},{{}},{self.END});
window.__timelines["{comp_id}"] = tl;
</script>
</template>
"""
        save(local(self.root, f"compositions/{comp_id}.html"), film)
        save(
            local(self.root, "components.json"),
            {"reel": self.version, "style": "film", "cut": self.cut},
        )
        save(
            local(self.root, "index.html"),
            f"""<!doctype html>
<html lang="en" data-resolution="portrait">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width={W}, height={H}" />
    <script src="assets/gsap.min.js"></script>
    <style>
      * {{ margin: 0; padding: 0; box-sizing: border-box; }}
      html, body {{ margin: 0; width: {W}px; height: {H}px; overflow: hidden; background: {self.bg}; }}
      #root {{ width: 100%; height: 100%; background: {self.bg}; }}
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-start="0" data-duration="{self.END:.2f}" data-width="{W}" data-height="{H}">
      <div id="{comp_id}" class="clip" data-composition-id="{comp_id}" data-composition-src="compositions/{comp_id}.html" data-start="0" data-duration="{self.END:.2f}" data-track-index="1" data-track-kind="graphics" data-width="{W}" data-height="{H}"></div>
      <audio id="voice" class="clip" src="assets/audio/voice.wav" data-start="0" data-duration="{self.END:.2f}" data-track-index="2" data-volume="1"></audio>
    </div>
    <script>
      window.__timelines = window.__timelines || {{}};
      window.__timelines["main"] = gsap.timeline({{ paused: true }});
    </script>
  </body>
</html>
""",
        )
