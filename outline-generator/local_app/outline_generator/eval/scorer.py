"""Scorer (design doc Section 10, "Scoring method").

Aligns output items to gold items (label similarity, order kept, standard
sequence alignment), then counts units: item, label, limit, option, order,
condition, section, contact. Also checks whether each error is pinpointed by the
capture report's "Check these" list.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

COARSE = {
    "radio": "single_choice", "dropdown": "single_choice", "checkbox_group": "multi_choice",
    "long_text": "long_text", "short_text": "short", "number": "short", "currency": "short", "percent": "short", "date": "short",
    "email": "short", "phone": "short", "url": "short", "address": "short", "signature": "short",
    "contact": "contact", "table": "table", "file_upload": "upload", "single_checkbox": "single_checkbox", "display_only": "instruction",
}


def norm(s: Optional[str]) -> str:
    s = (s or "").lower().replace("’", "'")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def similar(a: str, b: str) -> bool:
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    if na == nb or na.replace(" ", "") == nb.replace(" ", ""):
        return True
    ta, tb = na.split(), nb.split()
    sa, sb = set(ta), set(tb)
    overlap = len(sa & sb) / max(len(sa), len(sb))
    return overlap >= 0.8


def sim_score(a: str, b: str) -> float:
    sa, sb = set(norm(a).split()), set(norm(b).split())
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / max(len(sa), len(sb))


def align(gold: list[dict], out: list[dict]) -> list[tuple[Optional[int], Optional[int]]]:
    """Needleman-Wunsch style alignment keeping order; matches only similar labels."""
    n, m = len(gold), len(out)
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    bt = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        bt[i][0] = "up"
    for j in range(1, m + 1):
        bt[0][j] = "left"
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best, move = dp[i - 1][j], "up"
            if dp[i][j - 1] > best:
                best, move = dp[i][j - 1], "left"
            if similar(gold[i - 1]["label"], out[j - 1]["label"]):
                v = dp[i - 1][j - 1] + 1 + sim_score(gold[i - 1]["label"], out[j - 1]["label"]) * 0.01
                if v > best:
                    best, move = v, "diag"
            dp[i][j], bt[i][j] = best, move
    pairs = []
    i, j = n, m
    while i > 0 or j > 0:
        mv = bt[i][j]
        if mv == "diag":
            pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif mv == "up":
            pairs.append((i - 1, None))
            i -= 1
        else:
            pairs.append((None, j - 1))
            j -= 1
    return list(reversed(pairs))


def _lis_members(seq: list[int]) -> set[int]:
    """Indices (into seq) that belong to one longest increasing subsequence."""
    import bisect

    tails, tails_idx, prev = [], [], [-1] * len(seq)
    for k, x in enumerate(seq):
        p = bisect.bisect_left(tails, x)
        if p == len(tails):
            tails.append(x)
            tails_idx.append(k)
        else:
            tails[p] = x
            tails_idx[p] = k
        prev[k] = tails_idx[p - 1] if p else -1
    out = set()
    k = tails_idx[-1] if tails_idx else -1
    while k >= 0:
        out.add(k)
        k = prev[k]
    return out


@dataclass
class Error:
    unit: str
    kind: str
    detail: str
    item_id: Optional[str] = None
    section_id: Optional[str] = None
    pinpointed: bool = False


@dataclass
class FormScore:
    case_id: str
    source_type: str
    units: int = 0
    correct: float = 0.0
    gold_items: int = 0
    found_items: int = 0
    invented_limits: int = 0
    errors: list[Error] = field(default_factory=list)
    house_style_ok: bool = True
    by_unit: dict = field(default_factory=dict)

    @property
    def accuracy(self) -> float:
        return self.correct / self.units if self.units else 1.0

    @property
    def recall(self) -> float:
        return self.found_items / self.gold_items if self.gold_items else 1.0

    def add(self, unit: str, ok: float, err: Optional[Error] = None):
        self.units += 1
        self.correct += ok
        u = self.by_unit.setdefault(unit, [0, 0.0])
        u[0] += 1
        u[1] += ok
        if err and ok < 1:
            self.errors.append(err)


def _lim_key(l: dict) -> tuple:
    return (l["unit"], None if l.get("min") is None else float(l["min"]), None if l.get("max") is None else float(l["max"]))


def score(case_id: str, source_type: str, gold: dict, out: dict, flagged_items: set[str], flagged_sections: set[str],
          house_style_ok: bool = True) -> FormScore:
    fs = FormScore(case_id=case_id, source_type=source_type, house_style_ok=house_style_ok)
    g_items = [dict(it, _sec=k) for k, s in enumerate(gold["sections"]) for it in s["items"]]
    o_items = [dict(it, _sec=k) for k, s in enumerate(out["sections"]) for it in s["items"]]
    pairs = align(g_items, o_items)
    fs.gold_items = len(g_items)
    o_sec_ids = [s.get("section_id") for s in out["sections"]]

    def pin(err: Error) -> Error:
        err.pinpointed = bool((err.item_id and err.item_id in flagged_items) or (err.section_id and err.section_id in flagged_sections))
        return err

    matched: list[tuple[dict, dict]] = []
    for gi, oi in pairs:
        if gi is not None and oi is not None:
            g, o = g_items[gi], o_items[oi]
            matched.append((g, o))
            fs.found_items += 1
            ok = COARSE.get(g["type"], g["type"]) == COARSE.get(o["type"], o["type"])
            fs.add("item", 1 if ok else 0, pin(Error("item", "wrong type", f'"{g["label"][:60]}": gold {g["type"]}, output {o["type"]}', o.get("item_id"))))
        elif gi is not None:
            g = g_items[gi]
            fs.add("item", 0, pin(Error("item", "missed item", f'"{g["label"][:80]}" not in output')))
        else:
            o = o_items[oi]
            fs.add("item", 0, pin(Error("item", "extra item", f'"{o["label"][:80]}" not in gold', o.get("item_id"))))

    for g, o in matched:
        iid = o.get("item_id")
        # label
        fs.add("label", 1 if norm(g["label"]) == norm(o["label"]) else 0,
               pin(Error("label", "wrong label", f'gold "{g["label"][:60]}" vs output "{o["label"][:60]}"', iid)))
        # limits
        gl = [_lim_key(l) for l in g.get("limits") or []]
        ol = [_lim_key(l) for l in o.get("limits") or []]
        for l in gl:
            if l in ol:
                fs.add("limit", 1)
            else:
                same_unit = [x for x in ol if x[0] == l[0]]
                fs.add("limit", 0, pin(Error("limit", "wrong limit" if same_unit else "missing limit", f'"{g["label"][:50]}": gold {l}, output {ol}', iid)))
        for l in ol:
            if l not in gl:
                if not [x for x in gl if x[0] == l[0]]:
                    fs.invented_limits += 1
                    fs.add("limit", 0, pin(Error("limit", "invented limit", f'"{g["label"][:50]}": output {l} not in gold', iid)))
        # options
        go, oo = g.get("options") or [], o.get("options") or []
        for k, opt in enumerate(go):
            if k < len(oo) and norm(oo[k]) == norm(opt):
                fs.add("option", 1)
            elif any(norm(x) == norm(opt) for x in oo):
                fs.add("option", 0, pin(Error("option", "option order", f'"{opt}" out of position in "{g["label"][:40]}"', iid)))
            else:
                fs.add("option", 0, pin(Error("option", "missing option", f'"{opt}" missing from "{g["label"][:40]}"', iid)))
        for opt in oo:
            if not any(norm(x) == norm(opt) for x in go):
                fs.add("option", 0, pin(Error("option", "extra option", f'"{opt}" extra in "{g["label"][:40]}"', iid)))
        # contact
        if g["type"] == "contact":
            ok = o["type"] == "contact" and [norm(x) for x in (o.get("contact_parts") or [])] == [norm(x) for x in (g.get("contact_parts") or [])]
            fs.add("contact", 1 if ok else 0, pin(Error("contact", "not expanded" if o["type"] != "contact" else "wrong subfields", f'"{g["label"]}"', iid)))

    # order: matched items in the longest run keeping gold order
    out_pos = [o_items.index(o) for _, o in matched]
    keep = _lis_members(out_pos)
    for k, (g, o) in enumerate(matched):
        fs.add("order", 1 if k in keep else 0, pin(Error("order", "order error", f'"{g["label"][:60]}" out of order', o.get("item_id"))))

    # conditions: each gold conditional item or section
    for k, s in enumerate(gold["sections"]):
        if not s.get("condition"):
            continue
        # find output section holding most of this section's items
        secs = [o["_sec"] for g, o in matched if g["_sec"] == k]
        osec = out["sections"][max(set(secs), key=secs.count)] if secs else None
        oc = osec.get("condition") if osec else None
        if oc is None:
            # also accept every item individually marked
            item_conds = [o.get("condition") for g, o in matched if g["_sec"] == k]
            oc = item_conds[0] if item_conds and all(item_conds) else None
        fs.add("condition", _cond_score(s["condition"], oc),
               pin(Error("condition", _cond_err(s["condition"], oc), f'section "{s["title"]}"', None, osec.get("section_id") if osec else None)))
    for g, o in matched:
        if g.get("condition"):
            sec = out["sections"][o["_sec"]]
            oc = o.get("condition") or sec.get("condition")
            fs.add("condition", _cond_score(g["condition"], oc), pin(Error("condition", _cond_err(g["condition"], oc), f'"{g["label"][:60]}"', o.get("item_id"))))

    # sections: same header text and same items under it
    for k, s in enumerate(gold["sections"]):
        osec_idx = None
        for j, os_ in enumerate(out["sections"]):
            if similar(s["title"], os_["title"]):
                osec_idx = j
                break
        if osec_idx is None:
            fs.add("section", 0, pin(Error("section", "missing section", f'"{s["title"]}"')))
            continue
        n_matched = sum(1 for g, o in matched if g["_sec"] == k)
        wrong = [g for g, o in matched if g["_sec"] == k and o["_sec"] != osec_idx]
        ok = not wrong and n_matched == len(s["items"])
        fs.add("section", 1 if ok else 0, pin(Error("section", "items under the wrong section", f'"{s["title"]}"', None, o_sec_ids[osec_idx])))
    return fs


def _cond_score(gc: dict, oc: Optional[dict]) -> float:
    if not oc:
        return 0.0
    if oc.get("trigger") is None:
        return 0.5 if oc.get("flagged") else 0.0
    if gc.get("trigger") is None:
        return 1.0  # gold only says "conditional"
    if similar(gc["trigger"], oc["trigger"]) and [norm(v) for v in gc.get("values") or []] == [norm(v) for v in oc.get("values") or []]:
        return 1.0
    return 0.0


def _cond_err(gc: dict, oc: Optional[dict]) -> str:
    if not oc:
        return "not marked"
    if oc.get("trigger") is None:
        return "trigger unknown"
    return "wrong trigger"
