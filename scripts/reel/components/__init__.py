"""Versioned portable scene components used by the episode compiler."""

from html import escape

VERSION = "1.0.0"
COMPONENTS = {"1.0.0": {"card"}, "1.1.0": {"card", "flow"}}


def flow(nodes, accent, ink):
    if (
        not isinstance(nodes, list)
        or not 2 <= len(nodes) <= 4
        or any(not isinstance(n, str) or not 1 <= len(n) <= 12 for n in nodes)
    ):
        raise ValueError("flow.nodes: supply 2–4 labels, each up to 12 characters")
    width = 900 / len(nodes)
    items = []
    for i, label in enumerate(nodes):
        x = i * width
        items.append(
            f'<rect x="{x + 12}" y="16" width="{width - 24}" height="96" rx="14" stroke="{accent}" stroke-width="3" fill="none"/>'
        )
        items.append(
            f'<text x="{x + width / 2}" y="73" text-anchor="middle" font-size="{min(32, (width - 40) / len(label) * 1.4)}" fill="{ink}">{escape(label)}</text>'
        )
        if i:
            items.append(
                f'<path d="M{x - 12} 64h24m-8 -7l8 7 -8 7" fill="none" stroke="{accent}" stroke-width="3"/>'
            )
    return (
        '<svg viewBox="0 0 900 128" style="width:100%;margin-top:3%">' + "".join(items) + "</svg>"
    )


def card(s, i, count, style, dimensions, insets, delay, length):
    w, h = dimensions
    size = min(w, h)
    sid = "scene-" + s["id"]
    title = escape(s["title"], quote=True)
    top, right, bottom, left = insets
    accent, ink, bg = style["accent"], style["ink"], style["background"]
    diagram = flow(s.get("nodes"), accent, ink) if s.get("component") == "flow" else ""
    return f"""<template>
<div data-composition-id="{sid}" data-width="{w}" data-height="{h}" style="position:absolute;inset:0;background:{bg};color:{ink};font-family:Episode,sans-serif">
<section style="position:absolute;inset:{top * 100}% {right * 100}% {bottom * 100 + 9}% {left * 100}%;display:flex;flex-direction:column;justify-content:center;border-left:6px solid {accent};border-radius:{int(style["radius"])}px;padding:3%;overflow-wrap:anywhere">
<span style="font-size:{size * 0.035}px;color:{accent}">{i + 1:02} / {count:02}</span>
<h1 id="title-{sid}" style="font-size:{size * (0.062 if len(title) > 24 else 0.086)}px;line-height:1.04;margin:.4em 0">{title}</h1>
<p style="font-size:{size * 0.039}px;line-height:1.25">{escape(s.get("body", ""))}</p>{diagram}
</section>
</div>
<script>
const tl=gsap.timeline({{paused:true}});
tl.fromTo("#title-{sid}",{{opacity:0,y:20}},{{opacity:1,y:0,duration:{float(style["motion"])}}},{delay});
tl.set({{}},{{}},{length});
window.__timelines["{sid}"]=tl;
</script>
</template>
"""
