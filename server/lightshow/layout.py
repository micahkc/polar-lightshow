"""Describe the drawn light layout in words and orderings (for the AI and the choreographer)."""
from __future__ import annotations

import math

from .models import Setup


def _where(x: float, y: float) -> str:
    """Zone in a 3x3 grid (x, y in 0..1)."""
    h = "left" if x < 0.36 else ("right" if x > 0.64 else "center")
    v = "top" if y < 0.36 else ("bottom" if y > 0.64 else "middle")
    return f"{v} {h}" if h != "center" or v != "middle" else "center"


def _direction(dx: float, dy: float) -> str:
    """Where B is seen from A, as on screen (dx right, dy down; aspect-corrected units)."""
    ang = math.degrees(math.atan2(-dy, dx)) % 360          # 0 = right, 90 = up
    names = ["right of", "above-right of", "above", "above-left of", "left of", "below-left of", "below",
             "below-right of"]
    return names[int(((ang + 22.5) % 360) // 45)]


def _placed(pts: list[list[float]]) -> bool:
    """False if the light was never put on the photo (all nodes at the corner / off the picture)."""
    return any(0.005 < x < 0.995 or 0.005 < y < 0.995 for x, y in pts) and \
        all(-0.05 <= x <= 1.05 and -0.05 <= y <= 1.05 for x, y in pts)


def describe_layout(setup: Setup) -> dict:
    """Turn the drawn layout into something a language model can reason about spatially.

    Everything comes from where each light is drawn on the house photo, never from its name.
    Two frames of reference are given: the screen (the photo as displayed: x 0=left..1=right,
    y 0=top..1=bottom) and the display (the box around all placed lights, so "upper"/"lower"
    mean the upper/lower part of your lights even if they only fill a band of the photo).
    Distances and shapes are corrected for the photo's aspect ratio.
    """
    aspect = setup.preview_aspect or 16 / 9
    raw = {}
    for p in setup.props:
        pts = p.points or [[0.5, 0.5]]
        raw[p.id] = (p, pts, _placed(pts))
    placed = [i for i, (_, _, ok) in raw.items() if ok]
    # bounding box of the whole display (all placed lights)
    all_x = [q[0] for i in placed for q in raw[i][1]] or [0.0, 1.0]
    all_y = [q[1] for i in placed for q in raw[i][1]] or [0.0, 1.0]
    bx0, bx1, by0, by1 = min(all_x), max(all_x), min(all_y), max(all_y)
    bw, bh = max(bx1 - bx0, 1e-6), max(by1 - by0, 1e-6)

    props, info, size = [], {}, {}
    for pid, (p, pts, ok) in raw.items():
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
        w, h = (max(xs) - min(xs)) * aspect, max(ys) - min(ys)          # true proportions on screen
        length = sum(math.dist((pts[i][0] * aspect, pts[i][1]), (pts[i + 1][0] * aspect, pts[i + 1][1]))
                     for i in range(len(pts) - 1))
        if len(pts) == 1:
            shape = "single light"
        elif w > 2.5 * h:
            shape = "horizontal line" if len(pts) == 2 else "mostly horizontal path (e.g. roofline/gutter)"
        elif h > 2.5 * w:
            shape = "vertical line (e.g. column/tree/post)"
        else:
            shape = "outline/diagonal path (e.g. roof peak, window, arch)"
        d = {"id": p.id, "name": p.name, "kind": p.kind,
             "type": {"rgb": "RGB LED (any colour, can fade)",
                      "relay": (f"basic on/off light, multi-colour bulbs {p.colors} (all on/off together)"
                                if len(p.colors) > 1 else f"basic on/off light, fixed colour {p.color}"),
                      "pixels": f"addressable pixels x{p.pixel_count}", "dimmer": f"dimmable fixed colour {p.color}"}[p.kind]}
        if not ok:
            d["position"] = "unknown (not placed on the house photo)"
            props.append(d)
            continue
        rx, ry = (cx - bx0) / bw, (cy - by0) / bh
        d.update({"position": _where(cx, cy), "position_in_display": _where(rx, ry),
                  "center": [round(cx, 2), round(cy, 2)],
                  "extent": {"x": [round(min(xs), 2), round(max(xs), 2)], "y": [round(min(ys), 2), round(max(ys), 2)]},
                  "shape": shape, "size": round(length, 2) if length else "point"})
        props.append(d)
        info[pid] = (cx, cy, rx, ry)
        size[pid] = length

    ids = list(info)
    # neighbours: the closest lights and which way they are, as seen on screen
    for d in props:
        if d["id"] not in info:
            continue
        cx, cy = info[d["id"]][:2]
        near = sorted((math.dist((cx * aspect, cy), (info[j][0] * aspect, info[j][1])), j) for j in ids if j != d["id"])[:3]
        d["neighbours"] = [f"{_direction((info[j][0] - cx) * aspect, info[j][1] - cy)} this: {j}"
                           for _, j in near]
    by_height = sorted(ids, key=lambda i: info[i][1])
    for d in props:
        if d["id"] in info:
            d["height_rank"] = f"{by_height.index(d['id']) + 1} of {len(ids)} (1 = highest)"

    lr = sorted(ids, key=lambda i: (info[i][0], info[i][1]))
    tb = sorted(ids, key=lambda i: (info[i][1], info[i][0]))
    co = sorted(ids, key=lambda i: abs(info[i][2] - 0.5))       # from the middle of the display outwards
    orderings = {"left_to_right": lr, "right_to_left": lr[::-1], "top_to_bottom": tb,
                 "bottom_to_top": tb[::-1], "center_out": co, "outside_in": co[::-1]}
    # regions relative to the display, so they are never empty just because the lights fill a band of the photo
    regions = {
        "left_side": [i for i in lr if info[i][2] < 0.4], "right_side": [i for i in lr if info[i][2] > 0.6],
        "middle": [i for i in lr if 0.33 <= info[i][2] <= 0.67],
        "upper": [i for i in lr if info[i][3] < 0.45], "lower": [i for i in lr if info[i][3] > 0.55],
    }
    for kind, label in (("relay", "basic"), ("rgb", "rgb")):
        k_ids = [i for i in lr if setup.prop(i).kind == kind]
        if len(k_ids) > 1:
            orderings[f"{label}_left_to_right"] = k_ids
            orderings[f"{label}_right_to_left"] = k_ids[::-1]
    # mirrored pairs: similar height, opposite sides of the display's middle
    pairs = []
    for i in ids:
        for j in ids:
            if i < j and abs(info[i][3] - info[j][3]) < 0.12 and abs((info[i][2] - 0.5) + (info[j][2] - 0.5)) < 0.08 \
                    and abs(info[i][2] - 0.5) > 0.1 and setup.prop(i).kind == setup.prop(j).kind:
                pairs.append([i, j])
    # focal candidates: big, central and high on the display
    biggest = max(size.values(), default=0) or 1
    focal = sorted(ids, key=lambda i: -(0.5 * size[i] / biggest + 0.3 * (1 - 2 * abs(info[i][2] - 0.5))
                                        + 0.2 * (1 - info[i][3])))[:2]
    notes = ["Positions come from where each light is drawn on the house photo. Light NAMES are just labels the "
             "user typed: never guess a light's position, size or role from its name.",
             "position = zone on screen (x 0=left..1=right, y 0=top..1=bottom of the photo); position_in_display = "
             "zone within the area all the lights cover. Regions (upper/lower/left_side/...) use the display.",
             "Use the orderings as targets for chases/wipes so movement travels across the house."]
    if focal:
        notes.append(f"Focal point candidates (largest, most central, highest): {focal}")
    if pairs:
        notes.append(f"Mirrored pairs (treat symmetrically): {pairs}")
    unplaced = [d["id"] for d in props if d["id"] not in info]
    if unplaced:
        notes.append(f"Not placed on the photo, position unknown (keep them simple, e.g. join all-house moments): {unplaced}")
    return {"props": props, "orderings": orderings, "regions": {k: v for k, v in regions.items() if v}, "notes": notes}


def target_groups(setup: Setup, layout: dict | None = None) -> dict[str, list[str]]:
    """Named groups of prop ids (all_relays, left_to_right, upper, ...) that plans and effects may target."""
    layout = layout or describe_layout(setup)
    return {
        "all_color": [p.id for p in setup.props if p.kind in ("rgb", "pixels")],
        "all_relays": [p.id for p in setup.props if p.kind == "relay"],
        "all_basic": [p.id for p in setup.props if p.kind == "relay"],
        "all_dimmers": [p.id for p in setup.props if p.kind == "dimmer"],
        "all": [p.id for p in setup.props],
        **layout["orderings"],
        **layout["regions"],
    }


def resolve_targets(setup: Setup, groups: dict[str, list[str]], names) -> list[str]:
    """Group names, prop ids or prop names -> prop ids (in the given order, no duplicates)."""
    if isinstance(names, str):
        names = [names]
    ids: list[str] = []
    valid = {p.id for p in setup.props}
    by_name = {p.name.lower(): p.id for p in setup.props}
    for n in names or []:
        if n in groups:
            ids += groups[n]
        elif n in valid:
            ids.append(n)
        elif str(n).lower() in by_name:
            ids.append(by_name[str(n).lower()])
    seen: set[str] = set()
    return [i for i in ids if not (i in seen or seen.add(i))]
