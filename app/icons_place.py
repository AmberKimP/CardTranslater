"""사람이 아이콘 자리 잡기: 카드 보기의 손으로 잡기·아이콘 아님·세트·되돌리기·흡수·나누기 (app.icons에서 나눔)."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from app import formats
from app import workspace
from app import icons as _ic

if TYPE_CHECKING:
    from app.icons import Occurrence, ScanResult


# ---------------------------------------------------------------- 사람이 아이콘 자리 잡기 (카드 보기)
def next_occ_id(res: "ScanResult", work: Path | None = None) -> str:
    """새 자리 id: 지금 자리와 잘라 둔 그림(o012.png·o012_m1.png — 빠진 자리 포함)의 번호보다 큰 수
    (빠진 자리 번호를 다시 쓰면 모양 이름 s-oNNN이 다른 줄과 겹친다)."""
    nums = [int(m.group(1)) for x in res.occurrences if (m := re.match(r"^o(\d+)$", x.id))]
    if work is not None and (Path(work) / "crops").exists():
        nums += [int(m.group(1)) for p in (Path(work) / "crops").glob("o*.png") if (m := re.match(r"^o(\d+)", p.stem))]
    return f"o{max(nums, default=0) + 1:03d}"


def _occ_picture(info, o: Occurrence) -> tuple[np.ndarray, bytes]:
    """그 자리가 있는 영역의 (그림, PNG). 그림은 여럿이 함께 쓰므로 읽기만 한다 (icons.source_region)."""
    from app.project import load_project

    fd = _ic.occ_dir(info, o.file)
    reg = next(r for r in load_project(fd).template.regions_for(o.page) if r.name == o.region)
    return _ic.source_region(next((fd / "source").glob("*.pdf")), o.page, reg)


def _occ_region(info, o: Occurrence) -> tuple[Path, np.ndarray, str]:
    """그 자리의 (파일 폴더, 영역 이미지, 지금 원문)."""
    from app.extract import load_extracted

    fd = _ic.occ_dir(info, o.file)
    img = _occ_picture(info, o)[0].copy()
    src = (load_extracted(fd).get(o.page, {}).get(o.region) or {}).get("source")
    return fd, img, src if isinstance(src, str) else ""


def cell_occurrences(res: "ScanResult", o: "Occurrence", text: str) -> dict[int, "Occurrence"]:
    """그 칸의 [[…]] 토큰 순번(ti) -> 자리. [[?]]는 지금 원문의 j번째 [[?]] = index j인 자리,
    이름이 있는 토큰은 ti와 이름이 맞는 자리(named)."""
    toks = list(_ic.TOKEN_RE.finditer(text))
    ph = [ti for ti, t in enumerate(toks) if t.group(1) == "?"]
    same = [x for x in res.occurrences if (x.file, x.page, x.region) == (o.file, o.page, o.region)]
    out: dict[int, Occurrence] = {}
    for x in same:
        if x.named:
            if 0 <= x.ti < len(toks) and toks[x.ti].group(1) == x.named:
                out[x.ti] = x
        elif 0 <= x.index < len(ph):
            out.setdefault(ph[x.index], x)
    return out


def place_info(info, work: Path, occ_id: str) -> dict:
    """카드 보기에서 자리를 잡는 데 필요한 것: {"image": RGB, "png": 그 그림의 PNG, "box": 지금 자리 | None, "guess": 예상 자리 | None,
    "marks": [{"box", "name" | "group", "occ"}], "items": 목록 줄} (같은 칸의 다른 아이콘 = 이미 찾은 것). 좌표는 image px.
    이름이 있는 아이콘의 자리(named)도 자리 id가 있어 목록에서 고르고 고칠 수 있다 (표시에는 "named": 이름)."""
    res = _ic.load_scan(work)
    o = next(x for x in res.occurrences if x.id == occ_id)
    _fd, img, text = _occ_region(info, o)
    toks = list(_ic.TOKEN_RE.finditer(text))
    by_ti = cell_occurrences(res, o, text)
    out = {"image": img, "png": _occ_picture(info, o)[1], "box": None, "guess": None, "marks": [], "items": []}
    for ti, t in enumerate(toks):
        x = by_ti.get(ti)
        if t.group(1) != "?" and x is None:  # 자리가 없는 확정 아이콘 (예전 찾기 결과): 이름만 보여 준다
            box = _ic.locate(img, text, ti)[0]
            if box is None:  # 줄 배치로 못 찾으면 사전 그림으로 칸 안을 찾는다
                box = match_known(info, img, t.group(1), text)
            guess = False
            if box is None:
                box, guess = _ic.estimate(img, text, ti), True
            if box is not None:
                out["marks"].append({"box": list(box), "name": t.group(1), "ti": ti,
                                     **({"guess": True} if guess else {})})
            e = _ic.load_dictionary(info)["icons"].get(t.group(1)) or {}
            pth = _ic.icons_dir(info) / e.get("file", f"{t.group(1)}.png")
            out["items"].append({"occ": "", "group": "", "name": t.group(1), "state": "named", "ti": ti,
                                 "box": list(box) if box is not None else None, "guess": guess,
                                 "png": str(pth) if pth.exists() else ""})
            continue
        if x is None:  # 찾기 뒤에 원문이 바뀌어 짝이 없는 [[?]]: 예상 자리만
            g = _ic.estimate(img, text, ti)
            if g is not None:
                out["marks"].append({"box": list(g), "group": "", "occ": "", "guess": True})
            continue
        box = x.box or (list(_ic.locate(img, text, ti)[0] or []) if x.png else [])
        item = _place_item(res, x, box)
        item["ti"] = ti
        item["row"] = row = text[:t.start()].count("\n")  # 지금 원문의 줄 (겹친 아이콘 흡수가 위아래 줄을 넣지 않게)
        if x.named:
            item["prev"] = x.named
            if item["state"] in ("found", "manual", "lost"):
                item["state"] = "named"
            item["png"] = x.png
        out["items"].append(item)
        if x.id == o.id:
            out["box"] = box or None
            if not box:
                out["guess"] = _ic.estimate(img, text, ti)
            continue
        if x.set_of:  # 세트의 나머지 자리는 첫 자리 상자와 같다
            continue
        gi = res.groups.get(x.group, {})
        # 아이콘 아님·옆 아이콘에 포함으로 정한 자리는 상자가 있어도 회색 (일반 아이콘과 헷갈리지 않게)
        settled = "absorbed" if gi.get("absorbed") else "not_icon" if gi.get("not_icon") else ""
        extra = {**({"not_icon": True} if gi.get("not_icon") else {}), **({"settled": settled} if settled else {}),
                 **({"named": x.named, "ti": ti} if x.named else {}), "row": row}
        if box:
            out["marks"].append({"box": box, "group": x.group, "occ": x.id, **extra})
        else:  # 위치를 못 찾은 다른 자리도 예상 자리에 보여 준다 (빠뜨리지 않게).
            # 아이콘 아님·옆 아이콘에 합친 자리는 화면이 ‘위치 못 찾음’(주황)과 다르게 회색으로 그린다
            g = _ic.estimate(img, text, ti)
            if g is not None:
                out["marks"].append({"box": list(g), "group": x.group, "occ": x.id, "guess": True, **extra})
    return out


def _place_item(res: "ScanResult", x: "Occurrence", box) -> dict:
    """카드 보기 목록의 한 줄: {"occ", "group", "name": "", "state", "box", "host"}.
    state: found(찾음) | manual(직접 잡음) | lost(위치 못 찾음) | not_icon | absorbed(host 자리에 포함) | set(찾기가 합친 세트)
    | named(이미 이름이 있는 아이콘, place_info가 바꿔 넣음)."""
    gi = res.groups.get(x.group, {})
    host = gi.get("absorbed") or x.set_of or ""
    if x.set_of or (gi.get("absorbed") and gi.get("auto")):
        state = "set"
    elif gi.get("absorbed"):
        state = "absorbed"
    elif gi.get("not_icon"):
        state = "not_icon"
    elif not x.png:
        state = "lost"
    else:
        state = "manual" if x.manual else "found"
    return {"occ": x.id, "group": x.group, "name": "", "state": state, "box": list(box) if box else None,
            "host": host}


def match_known(info, img: np.ndarray, name: str, text: str) -> tuple[int, int, int, int] | None:
    """사전 아이콘 그림(name)을 칸 그림 안에서 찾는다 (여러 크기로 맞춰 봄). (x0, y0, x1, y1) 또는 None.
    크기는 글 줄 높이의 0.6~2.4배 사이에서 본다 (글 속 아이콘·아이콘만 있는 줄)."""
    import cv2

    e = _ic.load_dictionary(info)["icons"].get(name)
    if not e:
        return None
    pth = _ic.icons_dir(info) / e.get("file", f"{name}.png")
    if not pth.exists():
        return None
    tpl = _ic.load_png(pth)
    if tpl.ndim == 3 and tpl.shape[2] == 4:  # 투명한 곳은 칸 바탕(중간 회색)으로
        a = tpl[..., 3:4].astype(np.float32) / 255.0
        tpl = (tpl[..., :3].astype(np.float32) * a + 200.0 * (1 - a)).astype(np.uint8)
    g_img = cv2.cvtColor(np.ascontiguousarray(img[..., :3]), cv2.COLOR_RGB2GRAY)
    g_tpl = cv2.cvtColor(np.ascontiguousarray(tpl[..., :3]), cv2.COLOR_RGB2GRAY)
    n_lines = max(1, len([ln for ln in text.split("\n") if ln.strip()]))
    line_h = img.shape[0] / n_lines
    best, best_box = _ic.MATCH_KNOWN_MIN, None
    for f in np.linspace(0.6, 2.4, 13):
        h = int(round(line_h * f))
        w = int(round(g_tpl.shape[1] * h / max(1, g_tpl.shape[0])))
        if h < 8 or w < 8 or h > g_img.shape[0] or w > g_img.shape[1]:
            continue
        t = cv2.resize(g_tpl, (w, h), interpolation=cv2.INTER_AREA)
        if float(t.std()) < 4:
            continue
        r = cv2.matchTemplate(g_img, t, cv2.TM_CCOEFF_NORMED)
        _mn, mx, _l, loc = cv2.minMaxLoc(r)
        if mx > best:
            best, best_box = mx, (loc[0], loc[1], loc[0] + w, loc[1] + h)
    return best_box






def legacy_hint(sh, known: dict, occ_num: str) -> str:
    """모양이 같은 예전 사전 항목(number 키 없음) 이름: 자동으로 바꾸지 않고 ② 검토에 제안만 한다.
    옆 숫자가 있는 자리에는 제안하지 않는다 (예전 그림에 숫자가 들어 있는지 몰라 확정을 막으므로, _number_conflicts)."""
    if occ_num:
        return ""
    cand = [(nm, _ic.same_icon(sh, ks)) for nm, (ks, en) in known.items() if en is None]
    nm, s = max(cand, key=lambda t: t[1], default=("", 0.0))
    return nm if s >= _ic.SAME_SHAPE else ""


def set_manual_box(info, work: Path, occ_id: str, box: tuple[int, int, int, int]) -> dict:
    """사람이 잡은 자리로 그림을 다시 자른다. 줄(묶음)은 그대로이고 모양(shape)·사전 이름 제안(dict)만 다시 정한다.
    이름이 있는 아이콘의 자리면 먼저 원문의 그 토큰을 [[?]]로 연다 (open_named: 확정할 때 다시 이름이 들어간다).
    {"group", "old"(= group), "old_gone": False, "new_group": 그림이 없던 줄이 처음 그림을 얻음, "dict": 사전 이름, "box"}"""
    work = Path(work)
    res = _ic.load_scan(work)
    o = next(x for x in res.occurrences if x.id == occ_id)
    if o.named:
        open_named(info, res, o)
        _ic.save_scan(work, res)
    _fd, img, _text = _occ_region(info, o)
    H, W = img.shape[:2]
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    x0, x1 = sorted((max(0, min(W, x0)), max(0, min(W, x1))))
    y0, y1 = sorted((max(0, min(H, y0)), max(0, min(H, y1))))
    if x1 - x0 < 4 or y1 - y0 < 4:
        raise ValueError("잡은 자리가 너무 작습니다")
    rgba = _ic.cut_out(img, (x0, y0, x1, y1))
    n = 1
    while (work / "crops" / f"{o.id}_m{n}.png").exists():  # 화면이 예전 그림을 들고 있지 않게 새 이름
        n += 1
    png = work / "crops" / f"{o.id}_m{n}.png"
    png.parent.mkdir(parents=True, exist_ok=True)
    _ic.save_png(rgba, png)
    had_picture = bool(o.png)
    moved = bool(o.box) and len(o.box) == 4 and _iou(o.box, [x0, y0, x1, y1]) < MOVED_IOU
    o.png, o.box, o.manual, o.reason = str(png), [x0, y0, x1, y1], True, ""
    o.number = _boxed_number(img, _text, o, (x0, y0, x1, y1)) or {k: v for k, v in (o.number or {}).items()
                                                                  if k != "boxed"}
    o.set_of, o.set_name = "", ""  # 사람이 따로 잡았으면 이 자리는 더는 다른 아이콘의 세트 조각이 아니다
    for x in res.occurrences:  # 이 자리를 다시 잡으면 합친 세트를 푼다 (합칠지는 저장할 때 다시 묻는다)
        if x.set_of == o.id:
            res.groups.pop(x.group, None)
            x.set_of, x.set_name, x.box, x.group = "", "", [], f"위치 못 찾음 {x.id}"
            x.reason = "세트로 합쳤던 자리 (앞 아이콘을 다시 잡아 풀었음)"
            res.groups[x.group] = {"rep": "", "count": 1}
        elif x.id != o.id and res.groups.get(x.group, {}).get("absorbed") == o.id:  # 손으로 합친 자리
            for k in ("absorbed", "not_icon", "auto"):
                res.groups[x.group].pop(k, None)
    g = o.group
    gi = res.groups.setdefault(g, {"count": 1})
    if moved:  # 전혀 다른 곳을 잡았다: 예전 그림에 대한 모델 이름 제안은 맞지 않는다 (6쪽: 사람 자리에 coin_3 제안이 남음)
        for k in SUGGEST_KEYS:
            gi.pop(k, None)
    for k in ("absorbed", "auto"):  # 세트 조각이었던 줄: 이제 따로 있는 아이콘
        if gi.pop(k, None) is not None:
            gi.pop("not_icon", None)
    gi.update(rep=o.id, count=1)
    sh = _ic.shape_pair(rgba)
    gi["shape"] = _ic.shape_of_row(res, o, sh)
    known = _ic._known_shapes(info)
    best = "" if o.unique else _ic.best_known(sh, known, o.num)[0]
    legacy = "" if (o.unique or best) else legacy_hint(sh, known, o.num)
    match = best or legacy  # 제안만 (이름 칸에 미리 채움)
    # 숫자만 다른 사전 아이콘: 숫자만 바꾼 이름 (2coinup → 5_coinup). 그림은 이 자리의 그림
    o.variant = "" if (o.unique or match) else _ic.number_variant(sh, known, o.num)
    if match:
        gi["dict"], gi["dict_how"] = match, ("same" if best else "legacy")
    elif o.variant:
        gi["dict"], gi["dict_how"] = o.variant, "variant"
        match = o.variant
    elif gi.get("dict_how") in ("same", "legacy", "variant"):  # 예전 자리의 사전 이름은 새 그림과 맞지 않는다
        gi.pop("dict", None)
        gi.pop("dict_how", None)
    _ic.save_scan(work, res)
    return {"group": g, "old": g, "old_gone": False, "new_group": not had_picture, "dict": match,
            "order_conflict": order_conflicts(res, o),
            "box": [x0, y0, x1, y1],
            # 상자가 감싼 옆 숫자 (확정할 때 원문에서 뺀다): 화면이 알린다
            "boxed_number": (o.number or {}).get("text", "") if (o.number or {}).get("boxed") else ""}


ORDER_TOL = 2  # 상자 순서를 볼 때 겹침으로 봐 주는 px


def order_conflicts(res: "ScanResult", o: "Occurrence") -> list[str]:
    """같은 칸의 다른 자리 중 o와 상자 순서가 원문 순서와 어긋나는 자리 id들.
    원문에서 o가 앞 줄인데 상자는 그 자리보다 완전히 아래(또는 같은 줄에서 앞인데 완전히 오른쪽)면 어긋남.
    위아래로 붙은 두 아이콘을 따로 잡을 때 줄을 바꿔 골라 그림과 이름이 엇갈리던 것 (5쪽 톱니·코인)."""
    if not o.box or len(o.box) != 4 or not o.line:
        return []
    out = []
    for x in res.occurrences:
        if x is o or (x.file, x.page, x.region) != (o.file, o.page, o.region) or not x.box or len(x.box) != 4:
            continue
        gi = res.groups.get(x.group, {})
        if not x.line or x.set_of or gi.get("not_icon") or gi.get("absorbed"):
            continue
        a, b = (o, x) if (o.line, o.order) < (x.line, x.order) else (x, o)  # a가 원문에서 앞
        if (a.line, a.order) == (b.line, b.order):
            continue
        if a.line != b.line:
            bad = a.box[1] >= b.box[3] - ORDER_TOL  # 앞 줄 아이콘의 상자가 뒤 줄 아이콘의 상자보다 완전히 아래
        else:
            bad = a.box[0] >= b.box[2] - ORDER_TOL  # 같은 줄: 앞 아이콘의 상자가 완전히 오른쪽
        if bad:
            out.append(x.id)
    return out


SUGGEST_KEYS = ("suggest", "meaning")  # 줄(그림)에 붙은 모델 이름 제안
MOVED_IOU = 0.3  # 다시 잡은 상자가 예전 상자와 이만큼도 안 겹치면 다른 그림으로 본다


def swap_boxes(info, work: Path, a_id: str, b_id: str) -> dict:
    """같은 칸의 두 자리의 상자(그림)를 서로 바꾼다. 확정 전 이름(staged)과 모델 이름 제안도 그림을 따라 바꾼다
    (이름은 그림의 이름이다: 제안을 남기면 6쪽처럼 같은 이름이 두 번 들어갔다).
    돌려줌 {"a": set_manual_box 결과, "b": 결과}."""
    work = Path(work)
    res = _ic.load_scan(work)
    a = next(x for x in res.occurrences if x.id == a_id)
    b = next(x for x in res.occurrences if x.id == b_id)
    if (a.file, a.page, a.region) != (b.file, b.page, b.region):
        raise ValueError("같은 영역의 아이콘끼리만 자리를 바꿀 수 있습니다")
    if not a.box or not b.box:
        raise ValueError("두 아이콘 모두 자리가 있어야 바꿀 수 있습니다")
    box_a, box_b = list(a.box), list(b.box)
    keys = ("staged", *SUGGEST_KEYS)
    st_a = {k: (res.groups.get(a.group) or {}).get(k) for k in keys}
    st_b = {k: (res.groups.get(b.group) or {}).get(k) for k in keys}
    ra = set_manual_box(info, work, a_id, box_b)
    rb = set_manual_box(info, work, b_id, box_a)
    res = _ic.load_scan(work)
    ga = next(x for x in res.occurrences if x.id == a_id).group
    gb = next(x for x in res.occurrences if x.id == b_id).group
    for g, st in ((ga, st_b), (gb, st_a)):
        gi = res.groups.setdefault(g, {"count": 1})
        for k, v in st.items():
            if v:
                gi[k] = v
            else:
                gi.pop(k, None)
    _ic.save_scan(work, res)
    return {"a": ra, "b": rb}


def _occ_token(text: str, o: "Occurrence"):
    """그 자리의 원문 토큰 (re.Match | None). 이름이 정해진 자리는 ti, 이름 없는 자리는 index(몇째 [[?]])가 기준
    (_insert_token도 index로 ti를 다시 정한다)."""
    toks = list(_ic.TOKEN_RE.finditer(text or ""))
    if o.named:
        return toks[o.ti] if 0 <= o.ti < len(toks) and toks[o.ti].group(1) == o.named else None
    ph = [m for m in toks if m.group(1) == "?"]
    t = ph[o.index] if 0 <= o.index < len(ph) else None
    if t is None and 0 <= o.ti < len(toks) and toks[o.ti].group(1) == "?":
        t = toks[o.ti]
    return t


def _boxed_number(img: np.ndarray, text: str, o: "Occurrence", box) -> dict | None:
    """손으로 잡은 상자가 토큰 옆 숫자까지 감쌌으면 {"text", "side", "boxed": True} (확정할 때 원문에서 뺀다), 아니면 None.
    예: 원문 ‘2 [[?]]’에서 2가 아이콘 그림 안에 인쇄돼 있어 사람이 2까지 감쌈."""
    t = _occ_token(text, o)
    if t is None:
        return None
    num = _ic.number_near(text, t.start(), t.end())
    if num is None:
        return None
    try:
        inside = _ic.number_in_box(img, tuple(int(v) for v in box), num[0], num[2] - num[1])
    except Exception:  # noqa: BLE001 - 검사를 못 하면 숫자는 원문에 남긴다
        return None
    return {"text": text[num[1]:num[2]], "side": num[0], "boxed": True} if inside else None


def recheck_boxed_numbers(info, work: Path) -> int:
    """손으로 잡은 상자 중 아직 검사하지 않은 것: 상자가 옆 숫자까지 감쌌으면 숫자를 아이콘 그림으로 본다.
    이름 없는 자리는 확정할 때 원문에서 빼게 적어 두고, 이미 확정한 자리는 지금 원문에서 빼고 icon_numbers에 적는다
    (숫자 검사가 고쳐지기 전에 확정한 3쪽 ‘5 [[coin_up]]’처럼 숫자가 원문에도 남은 것). 자리마다 한 번만 본다.
    돌려줌: 원문을 고친 칸 수."""
    from app import workspace

    work = Path(work)
    res = _ic.load_scan(work)
    todo = [o for o in res.occurrences if o.manual and o.box and len(o.box) == 4
            and int(o.num_checked or 0) < _ic.NUM_CHECK_VERSION]
    if not todo:
        return 0
    fixed = 0
    for o in todo:
        if (o.number or {}).get("boxed"):
            o.num_checked = _ic.NUM_CHECK_VERSION
            continue
        try:
            fd, img, text = _occ_region(info, o)
        except Exception:  # noqa: BLE001 - 그림·원문을 못 읽으면 다음에 다시 본다
            continue
        o.num_checked = _ic.NUM_CHECK_VERSION
        num = _boxed_number(img, text, o, tuple(o.box))
        if num is None:
            continue
        o.number = num
        if not o.named:
            continue  # 확정할 때 뺀다 (_icon_entries의 strip)
        t = _occ_token(text, o)
        hit = _ic.number_near(text, t.start(), t.end()) if t is not None else None
        if hit is None:
            continue
        sep = _ic.num_sep(text[hit[2]:t.start()] if hit[0] == "before" else text[t.end():hit[1]])
        new_src = _ic.strip_spans(text, [(hit[1], hit[2])])
        entry = {"index": o.ti, "name": o.named, "text": text[hit[1]:hit[2]], "side": hit[0], "sep": sep}
        for f in _ic.extract_files(fd, o.page):
            rec = formats.read_page(f)
            r = rec["regions"].get(o.region)
            if not r or r.get("source") != text:
                continue
            if any(isinstance(e, dict) and e.get("index") == o.ti for e in r.get("icon_numbers") or []):
                continue  # 그 아이콘에 이미 넣은 숫자가 있다 (반대쪽 숫자): 덮어쓰지 않는다
            r["source"] = new_src
            nums = [e for e in r.get("icon_numbers") or [] if isinstance(e, dict) and e.get("index") != o.ti]
            r["icon_numbers"] = sorted(nums + [entry], key=lambda e: e["index"])
            note = "아이콘 그림 속 숫자를 원문에서 뺌"
            if note not in (r.get("note") or ""):
                r["note"] = " / ".join([x for x in (r.get("note") or "").split(" / ") if x] + [note])
            formats.write_page(f, rec)
            fixed += 1
    _ic.save_scan(work, res)
    return fixed


def open_named(info, res: "ScanResult", o: "Occurrence") -> None:
    """이름이 있는 아이콘의 자리(named)를 보통 자리로: 원문의 그 토큰을 [[?]]로 바꾸고(아이콘에 넣었던 숫자는 제자리에
    되살림), 같은 칸 다른 자리의 [[?]] 순번을 맞춘다. res만 고친다 (저장은 부른 쪽이). 줄의 이름 칸에는 예전 이름이
    미리 채워진다 (dict_how="prev"). 토큰을 원문에서 찾지 못하면 ValueError."""
    from app.extract import load_extracted

    fd = _ic.occ_dir(info, o.file)
    src = (load_extracted(fd).get(o.page, {}).get(o.region) or {}).get("source")
    src = src if isinstance(src, str) else ""
    toks = list(_ic.TOKEN_RE.finditer(src))
    if not (0 <= o.ti < len(toks)) or toks[o.ti].group(1) != o.named:
        raise ValueError(f"원문에서 [[{o.named}]]을 찾지 못했습니다 (원문이 바뀌었으면 ② 원문 확인을 다시 누르세요)")
    new_src, rep = _reopen_token(fd, o.page, o.region, src, o.ti, "② 원문 확인에서 고치려고 열었음")
    t = toks[o.ti]
    at = t.start() + rep.index(_ic.PLACEHOLDER)
    idx = sum(1 for m in _ic.TOKEN_RE.finditer(new_src) if m.group(1) == "?" and m.start() < at)
    for x in res.occurrences:
        if (x.file, x.page, x.region) != (o.file, o.page, o.region):
            continue
        if x is not o and not x.named and x.index >= idx:
            x.index += 1
        x.context = new_src.replace("\n", " / ")
    if rep != _ic.PLACEHOLDER:  # 되살린 숫자: 그 숫자가 사전 그림에 들어 있으면 확정할 때 다시 뺀다
        m = re.match(r"^(.*?)([ 　]*)\[\[\?\]\]$", rep) if rep.endswith(_ic.PLACEHOLDER) else None
        if m:
            o.number = {"text": m.group(1), "side": "before"}
        else:
            m2 = re.match(r"^\[\[\?\]\]([ 　]*)(.*)$", rep)
            if m2:
                o.number = {"text": m2.group(2), "side": "after"}
    o.index, o.prev, o.named = idx, o.named, ""
    gi = res.groups.get(o.group)
    if gi is not None:
        gi.pop("named", None)
        if gi.get("dict_how") == "named":
            gi["dict_how"] = "prev"


def _reopen_token(fd: Path, page: int, region: str, src: str, ti: int, note: str) -> tuple[str, str]:
    """원문 src(그 칸의 지금 원문)의 ti번째 토큰 [[이름]]을 [[?]]로 바꿔 추출 결과 파일에 쓴다. 아이콘에 넣으며 뺀
    숫자(icon_numbers)는 제자리에 되살린다. 돌려줌 (새 원문, 그 토큰 자리에 넣은 글자)."""
    t = list(_ic.TOKEN_RE.finditer(src))[ti]
    name = t.group(1)
    rep = _ic.PLACEHOLDER
    for f in _ic.extract_files(fd, page):
        rec = formats.read_page(f)
        r = (rec.get("regions") or {}).get(region)
        if r is None or r.get("source") != src:
            continue
        nums = [e for e in (r.get("icon_numbers") or []) if isinstance(e, dict)]
        e = next((e for e in nums if e.get("index") == ti and e.get("name") == name), None)
        if e and e.get("text"):  # 아이콘에 넣었던 숫자를 제자리에 (그림을 다시 자르면 다시 정한다)
            sep = e.get("sep", "")
            rep = f"{e['text']}{sep}{_ic.PLACEHOLDER}" if e.get("side") == "before" else f"{_ic.PLACEHOLDER}{sep}{e['text']}"
        if e is not None:
            nums = [x for x in nums if x is not e]
        r["source"] = src[:t.start()] + rep + src[t.end():]
        if nums:
            r["icon_numbers"] = nums
        else:
            r.pop("icon_numbers", None)
        r["icon_note"] = f"[[{name}]]: {note}"
        formats.write_page(f, rec)
    return src[:t.start()] + rep + src[t.end():], rep


def set_not_icon(info, work: Path, occ_id: str) -> dict:
    """한 자리만 ‘아이콘 아님’: 그 자리를 묶음에서 빼 ‘아이콘 아님’으로 표시한 새 묶음(혼자)으로 옮긴다.
    (같은 묶음의 다른 자리는 아이콘인데 이 자리만 글자·장식을 잘못 잡은 경우. 묶음 줄의 ‘아이콘 아님’은 묶음 전체.)
    이미 혼자인 묶음이면 그 묶음을 ‘아이콘 아님’으로 표시만 한다. {"group", "old", "old_gone", "new_group"}"""
    work = Path(work)
    res = _ic.load_scan(work)
    o = next(x for x in res.occurrences if x.id == occ_id)
    old = o.group
    gi = res.groups.get(old, {})
    if gi.get("count", 1) <= 1:  # 혼자인 묶음: 옮길 것 없이 표시만
        gi["not_icon"] = True
        gi.pop("by_keep", None)  # 사람이 다시 정함: 원본 그대로를 꺼도 되돌리지 않는다 (원본 그대로가 부르면 다시 붙인다)
        res.groups[old] = gi
        _ic.save_scan(work, res)
        return {"group": old, "old": old, "old_gone": False, "new_group": False}
    gi["count"] -= 1
    if gi.get("rep") == o.id:
        rest = [x for x in res.occurrences if x.group == old and x.id != o.id and x.png]
        gi["rep"] = max(rest, key=lambda x: _ic._area(x.png)).id if rest else ""
    nums = [int(k[1:]) for k in res.groups if re.fullmatch(r"g\d+", k)]
    g = f"g{max(nums, default=0) + 1:02d}"
    res.groups[g] = {"rep": o.id if o.png else "", "count": 1, "not_icon": True}
    o.group = g
    _ic.save_scan(work, res)
    return {"group": g, "old": old, "old_gone": False, "new_group": True}


SET_ASPECT_PER_ICON = 0.8  # 세트로 볼 덩어리: 가로/세로가 아이콘 수 × 이 값 이상 (아이콘이 옆으로 늘어선 모양)


def set_box_fits(box, n: int) -> bool:
    """붙어 있는 [[?]] n개를 한 덩어리로 찾았을 때, 그 덩어리가 아이콘 n개가 옆으로 늘어선 모양인가.
    (아이콘 하나 크기인 덩어리에 이웃 [[?]]가 잘못 붙은 것은 세트가 아니다: 건물·상자 아이콘이 같은 자리로 잡힌 경우)"""
    w, h = box[2] - box[0], box[3] - box[1]
    return h > 0 and w / h >= SET_ASPECT_PER_ICON * n


SHARED_BOX_REASON = "다른 아이콘과 같은 자리로 잡혀 위치를 못 찾음"
SHARED_BOX_IOU = 0.5  # 두 자리가 이만큼 겹치면 같은 자리로 본다


def _iou(a, b) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def shared_boxes(boxes: list, runs: list) -> set[int]:
    """같은 칸의 [[?]]들(순번 k) 중 글자를 사이에 둔 다른 [[?]]와 같은(거의 겹치는) 자리로 잡힌 것들의 순번.
    인쇄된 아이콘은 서로 다른 자리에 있으므로 이런 자리는 적어도 하나가 잘못 찾은 것인데 어느 쪽인지 모른다:
    모두 ‘위치 못 찾음’으로 돌려 사람이 ② 카드 보기에서 잡게 한다 (자동으로 사전 이름을 넣지 않는다).
    붙어 있는 [[?]](같은 덩어리 runs[k])끼리 같은 자리는 세트일 수 있어 여기서 보지 않는다 (scan이 따로 가린다)."""
    out: set[int] = set()
    for i, a in enumerate(boxes):
        if a is None:
            continue
        for j in range(i + 1, len(boxes)):
            b = boxes[j]
            if b is not None and runs[i] != runs[j] and _iou(a, b) >= SHARED_BOX_IOU:
                out.update((i, j))
    return out


def placeholder_runs(text: str, same_line: bool = False) -> list[list[int]]:
    """[[?]]가 글자 없이 바로 붙어 있는 덩어리들. 각 덩어리는 [[?]] 순번(= 자리의 index) 목록.
    예: "[[?]][[?]][[?]]の山札" -> [[0, 1, 2]] (문양 셋이 붙은 아이콘을 모델이 셋으로 읽은 경우가 많다).
    same_line: 줄이 바뀌면 다른 덩어리 (위아래로 이어진 아이콘은 자동으로 한 세트로 합치지 않는다 — 좌우로 붙은 것만)."""
    runs: list[list[int]] = []
    j, prev_end = -1, None
    for t in _ic.TOKEN_RE.finditer(text or ""):
        if t.group(1) != "?":
            prev_end = None
            continue
        j += 1
        gap = text[prev_end:t.start()] if prev_end is not None else ""
        if runs and prev_end is not None and not gap.strip() and not (same_line and "\n" in gap):
            runs[-1].append(j)
        else:
            runs.append([j])
        prev_end = t.end()
    return runs


def run_partners(info, work: Path, occ_id: str) -> dict:
    """그 자리와 글자 없이 붙어 있는 다른 [[?]] 자리: {"boxed": [그림이 있는 자리 id], "unfound": [위치 못 찾은 자리 id],
    "boxed_line": boxed 중 같은 줄인 것, "other_line": 다른 줄(위아래)인 자리 id}.
    ‘아이콘 아님’으로 이미 뺀 자리는 넣지 않는다. 다른 줄(위아래)의 자리는 위치를 못 찾았으면 넣지 않는다:
    위아래로 이어진 아이콘은 사람이 상자로 함께 감싸고(찾은 자리가 그 상자 안) ‘한 세트로’ 질문에 예라고 할 때만 합친다.
    (‘옆 아이콘에 포함됨’ 제안은 boxed_line만 쓴다: 위아래 아이콘을 자동으로 포함하는 길은 없다)"""
    from app.extract import load_extracted

    res = _ic.load_scan(Path(work))
    o = next(x for x in res.occurrences if x.id == occ_id)
    src = (load_extracted(_ic.occ_dir(info, o.file)).get(o.page, {}).get(o.region) or {}).get("source")
    run = next((r for r in placeholder_runs(src if isinstance(src, str) else "") if o.index in r), [])
    out = {"boxed": [], "unfound": [], "boxed_line": [], "other_line": []}
    for x in res.occurrences:
        if (x.file, x.page, x.region) != (o.file, o.page, o.region) or x.id == o.id or x.index not in run:
            continue
        if res.groups.get(x.group, {}).get("not_icon"):
            continue
        if not x.png and x.line != o.line:
            continue
        out["boxed" if x.png else "unfound"].append(x.id)
        if x.png and x.line == o.line:
            out["boxed_line"].append(x.id)
        if x.line != o.line:
            out["other_line"].append(x.id)
    return out


def reopen_icon(info, work: Path, anchor_occ: str, ti: int) -> dict:
    """카드 보기: 이미 이름을 정한 아이콘([[이름]], 그 칸 모든 토큰 중 ti번째)을 다시 고칠 수 있게 [[?]] 자리로 연다.
    anchor_occ = 같은 칸의 아무 자리 (파일·쪽·영역을 알려고). 그 토큰만 [[?]]로 (아이콘에 넣었던 숫자는 되살린다),
    새 자리를 만들어 사전 그림 자리(찾을 수 있으면)를 잘라 두고, 2A에는 그 사전 이름을 ‘같은 아이콘’으로 미리 고른다.
    {"occ": 새 자리 id, "group": 묶음}. 그 토큰이 이름 있는 아이콘이 아니면 ValueError."""
    work = Path(work)
    res = _ic.load_scan(work)
    a = next(x for x in res.occurrences if x.id == anchor_occ)
    fd, img, src = _occ_region(info, a)
    toks = list(_ic.TOKEN_RE.finditer(src))
    if not (0 <= ti < len(toks)) or toks[ti].group(1) == "?":
        raise ValueError("다시 열 아이콘을 원문에서 찾지 못했습니다 (원문이 바뀌었으면 ② 원문 확인을 다시 누르세요)")
    mine = cell_occurrences(res, a, src).get(ti)
    if mine is not None and mine.named:  # 그 토큰의 자리가 이미 있다 (2A의 한 줄): 그 자리를 연다
        open_named(info, res, mine)
        _ic.save_scan(work, res)
        return {"occ": mine.id, "group": mine.group}
    t = toks[ti]
    name = t.group(1)
    _new, rep = _reopen_token(fd, a.page, a.region, src, ti, "카드 보기에서 다시 고치려고 열었음")
    new_src = src[:t.start()] + rep + src[t.end():]
    ph = [m for m in _ic.TOKEN_RE.finditer(new_src) if m.group(1) == "?"]
    new_ti = next(i for i, m in enumerate(_ic.TOKEN_RE.finditer(new_src)) if m.start() == t.start() + rep.index(_ic.PLACEHOLDER))
    idx = next(i for i, m in enumerate(ph) if m.start() == t.start() + rep.index(_ic.PLACEHOLDER))
    same = [x for x in res.occurrences if (x.file, x.page, x.region) == (a.file, a.page, a.region)]
    for x in same:  # 같은 칸의 뒤 [[?]] 자리들은 순번이 하나씩 밀린다
        if x.index >= idx:
            x.index += 1
        x.context = new_src.replace("\n", " / ")
    nums_ = [int(x.id[1:]) for x in res.occurrences if re.fullmatch(r"o\d+", x.id)]
    oid = f"o{max(nums_, default=0) + 1:03d}"
    line, order, _nm = _ic.tokens_in(new_src)[new_ti]
    o = _ic.Occurrence(oid, a.file, a.file_key, a.page, a.region, idx, new_src.replace("\n", " / "), line=line, order=order,
                       unique=a.unique, ti=new_ti, prev=name)
    box = _ic.locate(img, new_src, new_ti)[0] or match_known(info, img, name, new_src)
    e = _ic.load_dictionary(info)["icons"].get(name) or {}
    restored_num = rep != _ic.PLACEHOLDER
    if box is not None:
        tk = [m for m in _ic.TOKEN_RE.finditer(new_src)][new_ti]
        num = _ic.number_near(new_src, tk.start(), tk.end())
        if num is not None:  # 되살린 숫자는 scan처럼 그림에 다시 넣는다 (사전 항목의 숫자와 맞아야 확정이 막히지 않는다)
            nb = _ic.absorb_number(img, box, num[0], num[2] - num[1], sign=new_src[num[1]])
            if nb is not None:
                box = nb
                o.number = {"text": new_src[num[1]:num[2]], "side": num[0]}
        o.box = [int(v) for v in box]
        png = work / "crops" / f"{oid}.png"
        png.parent.mkdir(parents=True, exist_ok=True)
        _ic.save_png(_ic.cut_out(img, tuple(o.box)), png)
        o.png = str(png)
        nums_g = [int(k[1:]) for k in res.groups if re.fullmatch(r"g\d+", k)]
        o.group = f"g{max(nums_g, default=0) + 1:02d}"
        res.groups[o.group] = {"rep": oid, "count": 1}
    else:
        o.group, o.reason = f"위치 못 찾음 {oid}", "다시 연 확정 아이콘 (자리를 찾지 못함)"
        res.groups[o.group] = {"rep": "", "count": 1}
    en = _ic.entry_number(e)
    # 사전 항목과 숫자가 맞을 때만 그 이름을 쓴다 (예전 항목은 자리에 숫자가 없을 때만): 맞지 않으면 확정이 막힌다
    fits = not (restored_num and not o.number) and (en == o.num if en is not None else o.num == "")
    res.groups[o.group].update(suggest=name if fits else "", meaning=e.get("meaning", ""))
    if fits:
        # 사전의 그 아이콘으로 미리 고른다. 숫자를 되살렸는데 그림에 넣지 못했으면 고르지 않는다 (숫자가 달라 확정이 막힘)
        res.groups[o.group]["dict"] = name
        res.groups[o.group]["dict_how"] = "prev"
    if o.png:
        res.groups[o.group]["shape"] = _ic.shape_of_row(res, o, _ic.shape_pair(_ic.load_png(Path(o.png))))
    pos = max((res.occurrences.index(x) for x in same), default=len(res.occurrences) - 1)
    res.occurrences.insert(pos + 1, o)
    _ic.save_scan(work, res)
    return {"occ": oid, "group": o.group}


def restore_icon(info, work: Path, occ_id: str) -> dict:
    """카드 보기에서 ‘아이콘 아님’·옆 아이콘에 포함으로 정한 자리를 다시 아이콘 자리로 (그 자리만).
    찾기가 스스로 합친 세트의 나머지 자리(auto)는 되돌리지 않는다. {"group"}. 되돌릴 것이 없으면 ValueError."""
    work = Path(work)
    res = _ic.load_scan(work)
    o = next(x for x in res.occurrences if x.id == occ_id)
    gi = res.groups.get(o.group, {})
    if o.set_of or gi.get("auto") or not (gi.get("not_icon") or gi.get("absorbed")):
        raise ValueError("되돌릴 것이 없는 자리입니다 (아이콘 아님·포함으로 정한 자리만 되돌립니다)")
    if gi.get("count", 1) > 1:  # 묶음 전체를 아이콘 아님으로 한 경우: 이 자리만 빼서 새 묶음으로 (다른 카드는 그대로)
        gi["count"] -= 1
        if gi.get("rep") == o.id:
            rest = [x for x in res.occurrences if x.group == o.group and x.id != o.id and x.png]
            gi["rep"] = max(rest, key=lambda x: _ic._area(x.png)).id if rest else ""
        if o.png:
            nums = [int(k[1:]) for k in res.groups if re.fullmatch(r"g\d+", k)]
            o.group = f"g{max(nums, default=0) + 1:02d}"
            res.groups[o.group] = {"rep": o.id, "count": 1}
        else:
            o.group = f"위치 못 찾음 {o.id}"
            res.groups[o.group] = {"rep": "", "count": 1}
    else:
        gi.pop("not_icon", None)
        gi.pop("absorbed", None)
        gi.pop("by_keep", None)
        if not o.png and not o.group.startswith("위치 못 찾음"):  # 그림이 없으면 ‘위치 못 찾음’ 줄로
            del res.groups[o.group]
            o.group = f"위치 못 찾음 {o.id}"
            gi = res.groups.setdefault(o.group, {"rep": "", "count": 1})
            gi.pop("not_icon", None)
    _ic.save_scan(work, res)
    return {"group": o.group}


def absorb_into(info, work: Path, host_id: str, occ_ids: list[str]) -> list[str]:
    """붙어 있는 자리들을 host 아이콘 하나에 포함: 그 자리들은 ‘아이콘 아님’(뜻 비움 = 원문에서 뺌)으로 옮기고
    어느 아이콘에 들어갔는지 적어 둔다. 사람이 상자 하나로 문양 여러 개를 감싼 경우. 옮긴 묶음 목록."""
    work = Path(work)
    groups = []
    for oid in occ_ids:
        r = set_not_icon(info, work, oid)
        groups.append(r["group"])
    res = _ic.load_scan(work)
    host = next((o for o in res.occurrences if o.id == host_id), None)
    inside = _box_reach(info, host) if host is not None else ""
    by_group = {o.group: o for o in res.occurrences}
    for g in groups:
        res.groups[g]["absorbed"] = host_id
        x = by_group.get(g)
        # 따로 찾은 자리는 상자가 실제로 덮었을 때만, 못 찾은 자리는 사람이 합쳤으므로 상자 안으로 본다
        covered = x is not None and (not x.box or (host is not None and host.box
                                                   and _overlap_ratio(host.box, x.box) >= OVERLAP_MIN))
        res.groups[g].pop("inside", None)
        if inside and covered:
            res.groups[g]["inside"] = inside
    _ic.save_scan(work, res)
    return groups


def _box_reach(info, host: "Occurrence") -> str:
    """손으로 잡은 상자가 그 줄들을 어디까지 감쌌나: "all" = 상자 높이 안에서 좌우 바깥에 글자가 없음, "mid" = 바깥에도
    글자가 있음 (줄 앞뒤 숫자는 상자 밖일 수 있다), "" = 손으로 잡은 상자가 아님."""
    import cv2

    if not (host.manual and host.box and len(host.box) == 4):
        return ""
    try:
        img = _occ_picture(info, host)[0]
    except Exception:  # noqa: BLE001 - 그림을 못 읽으면 줄 앞뒤 것은 원문에 남긴다
        return "mid"
    H, W = img.shape[:2]
    x0, y0, x1, y1 = (int(v) for v in host.box)
    y0, y1 = max(0, y0), min(H, y1)
    if y1 - y0 < 4:
        return "mid"
    least = max(8, 0.02 * (y1 - y0))  # 큰 아이콘 옆의 작은 숫자까지. 종이 얼룩은 크기가 비슷해 아래에서 진하기로 가른다
    # 상자 안의 진한 아이콘이 바로 옆 바탕 밝기까지 바꿔 밝은 바탕의 흰 숫자가 묻힌다: 상자 안을 바탕색으로 덮고 잰다
    out = np.ones((H, W), bool)
    out[y0:y1, max(0, x0):max(0, x1)] = False
    if not out[y0:y1].any():
        return "all"  # 상자가 영역의 폭을 모두 덮는다
    paper = np.median(img[y0:y1][out[y0:y1]], axis=0)
    img = np.where(out[..., None], img, paper.astype(img.dtype))
    for pic in (img, 255 - img):  # 어두운 숫자와 밝은 숫자
        ink = _ic._ink(pic, max(8, (y1 - y0) / 4)).astype(np.uint8)
        n, lab, st, _c = cv2.connectedComponentsWithStats(ink, connectivity=8)
        for i in range(1, n):
            x, y, w, h, _a = (int(v) for v in st[i])
            if (x < x1 and x + w > x0) or h < least:
                continue
            here = np.s_[y:y + h, x:x + w]
            off = np.abs(pic[here][lab[here] == i].astype(np.float32) - (paper if pic is img else 255 - paper))
            if float(np.median(off.max(axis=-1))) < 40:  # 종이 얼룩은 바탕과 20 안으로만 다르다 (숫자는 65부터)
                continue
            if (x <= 1 or x + w >= W - 1) and (y <= 1 or y + h >= H - 1):  # 영역 귀퉁이의 테두리 곡선·장식
                continue
            if h >= 1.5 * (y1 - y0):  # 상자보다 훨씬 긴 세로줄
                continue
            if (x <= 1 or x + w >= W - 1) and w < max(5, 0.2 * h):  # 카드 테두리는 가늘다. 폭이 있으면 영역 끝에서 잘린 숫자다
                continue
            if h >= least and min(y + h, y1) - max(y, y0) >= min(least, 0.3 * h):  # 상자 끝에 걸친 숫자도 센다
                return "mid"
    return "all"


def merged_members(res: "ScanResult", cell: tuple) -> list[dict]:
    """칸 (파일, 쪽, 영역)에서 사람이 상자 하나로 합친 자리들 (icons.merged_spans의 merged)."""
    by_id = {o.id: o for o in res.occurrences}
    out = []
    for o in res.occurrences:
        gi = res.groups.get(o.group, {})
        host = by_id.get(gi.get("absorbed") or "")
        if (o.file, o.page, o.region) != cell or host is None or gi.get("auto") or not gi.get("inside") or o.named:
            continue
        out.append({"host": (bool(host.named), host.ti if host.named else host.index), "index": o.index,
                    "inside": gi["inside"]})
    return out


OVERLAP_MIN = 0.4  # 겹친 넓이가 작은 쪽 상자의 이만큼이면 ‘겹친 아이콘’ (흡수 후보)


def _overlap_ratio(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return ix * iy / small if small > 0 else 0.0


def overlapping_occ(marks: list[dict], box, exclude: str = "", row: int | None = None) -> list[str]:
    """카드 보기 표시(place_info의 marks) 중 box와 겹친 다른 [[?]] 자리 id (이미 이름이 있는 [[이름]]은 빼고).
    한 아이콘을 두 [[?]]로 읽어 두 자리가 같은 그림을 가리키면, 한쪽에 흡수시켜 다른 쪽을 원문에서 뺀다.
    row(지금 자리의 원문 줄)를 주면 다른 줄(위아래)의 자리는 넣지 않는다 (위아래 아이콘을 흡수 후보로 내놓지 않음)."""
    if not box:
        return []
    return [m["occ"] for m in marks
            if m.get("occ") and m["occ"] != exclude and m.get("box") and not m.get("not_icon") and not m.get("guess")
            and not m.get("named") and (row is None or m.get("row") is None or m["row"] == row)
            and _overlap_ratio(box, m["box"]) >= OVERLAP_MIN]


def split_icon(info, work: Path, occ_id: str, part_box) -> dict:
    """한 자리로 잡힌 상자 안에 아이콘이 둘이면 둘로 나눈다. part_box: 사람이 감싼 그중 하나.
    지금 상자에서 part_box를 뺀 나머지가 다른 하나다 (나란히: 가로로, 위아래: 세로로 가른다).
    원문에는 그 [[?]] 바로 뒤에 [[?]]를 하나 더 넣고 (읽는 순서: 왼쪽·위가 먼저), 새 자리를 만든다.
    돌려줌 {"first": 앞 자리 id, "second": 새 자리 id, "groups": [앞 묶음, 뒤 묶음]}. 나눌 수 없으면 ValueError."""
    from app.extract import load_extracted

    work = Path(work)
    res = _ic.load_scan(work)
    o = next((x for x in res.occurrences if x.id == occ_id), None)
    if o is None:
        raise ValueError("그 아이콘 자리를 찾지 못했습니다: ② 원문 확인을 다시 눌러 찾은 뒤 하세요")
    if not o.box:
        raise ValueError("이 아이콘은 아직 자리가 없습니다: 먼저 아이콘 둘을 함께 감싸 ‘이 자리로 저장’을 하세요")
    bx0, by0, bx1, by1 = o.box
    px0, py0, px1, py1 = (float(v) for v in part_box)
    # 지금 상자 밖으로 끈 부분은 잘라 낸다 (나중에 그림 끝에서 잘려 한쪽이 없어지지 않게: 원문을 바꾸기 전에 확인)
    px0, px1 = sorted((min(max(px0, bx0), bx1), min(max(px1, bx0), bx1)))
    py0, py1 = sorted((min(max(py0, by0), by1), min(max(py1, by0), by1)))
    pcx, pcy = (px0 + px1) / 2, (py0 + py1) / 2
    bcx, bcy = (bx0 + bx1) / 2, (by0 + by1) / 2
    # 감싼 상자가 지금 상자의 폭을 덜 차지하면 좌우로, 높이를 덜 차지하면 위아래로 가른다
    horizontal = (px1 - px0) / max(1, bx1 - bx0) <= (py1 - py0) / max(1, by1 - by0)
    if horizontal:
        part_first = pcx < bcx
        cut = px1 if part_first else px0
        a, b = ([bx0, by0, cut, by1], [cut, by0, bx1, by1])
    else:
        part_first = pcy < bcy
        cut = py1 if part_first else py0
        a, b = ([bx0, by0, bx1, cut], [bx0, cut, bx1, by1])
    if part_first:
        a = [px0, py0, px1, py1]
    else:
        b = [px0, py0, px1, py1]
    if min(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1]) < 4:
        raise ValueError("나눈 한쪽이 너무 작습니다: 아이콘 하나만 감싸 주세요 (지금 상자 안에서)")
    if o.named:  # 이름이 있는 아이콘: 먼저 [[?]]로 연다 (둘 다 새로 이름을 정한다)
        open_named(info, res, o)
    # 원문: 그 [[?]] 뒤에 [[?]] 하나 더
    fd = _ic.occ_dir(info, o.file)
    src = (load_extracted(fd).get(o.page, {}).get(o.region) or {}).get("source")
    if not isinstance(src, str):
        raise ValueError("이 칸의 원문을 찾지 못했습니다")
    ph = [t for t in _ic.TOKEN_RE.finditer(src) if t.group(1) == "?"]
    if o.index >= len(ph):
        raise ValueError("원문의 [[?]] 자리가 바뀌었습니다: ② 원문 확인을 다시 눌러 찾은 뒤 하세요")
    new_src, new_ti, new_idx = _insert_token(info, res, o, src, ph[o.index].end(), "카드 보기에서 아이콘 하나를 둘로 나눔")
    new_id = next_occ_id(res, work)
    g = f"위치 못 찾음 {new_id}"
    line, order, _nm = _ic.tokens_in(new_src)[new_ti]
    res.occurrences.insert(res.occurrences.index(o) + 1, _ic.Occurrence(
        new_id, o.file, o.file_key, o.page, o.region, new_idx, new_src.replace("\n", " / "),
        group=g, line=line, order=order, reason="카드 보기에서 나눈 자리", unique=o.unique, ti=new_ti))
    res.groups[g] = {"rep": "", "count": 1}
    _ic.save_scan(work, res)
    r1 = set_manual_box(info, work, o.id, a)  # 두 자리 모두 그 상자로 다시 잘라 같은 모양끼리 다시 묶는다
    r2 = set_manual_box(info, work, new_id, b)
    return {"first": o.id, "second": new_id, "groups": [r1["group"], r2["group"]]}


def _shift_line_marks(r: dict, src: str, at: int) -> None:
    """원문 src의 at에 새 줄 하나를 넣었다: 줄 번호로 적어 둔 문단 나눔과 ‘아이콘 문단만 원본 그대로’의 번호를 하나씩 민다.
    문단이 시작하는 줄 바로 앞에 넣은 줄은 앞 문단에 붙는다."""
    from app.extract import KEEP_PARAGRAPHS, PARAGRAPH_BREAKS

    above = src[:at].rstrip("\n").split("\n") if src[:at].strip("\n") else []
    n_text = sum(1 for ln in above if ln.strip())  # 문단 나눔은 빈 줄을 뺀 번호
    br = r.get(PARAGRAPH_BREAKS)
    if isinstance(br, list):
        r[PARAGRAPH_BREAKS] = [i + 1 if isinstance(i, int) and i >= n_text else i for i in br]
    kp = r.get(KEEP_PARAGRAPHS)
    if isinstance(kp, dict) and kp.get("n") == len(src.split("\n")):
        row = src[:at].count("\n") if at < len(src.rstrip("\n")) else src[:at].count("\n") + 1  # 빈 줄을 넣은 번호
        kp["n"] += 1
        kp["lines"] = [i + 1 if isinstance(i, int) and i >= row else i for i in kp.get("lines") or []]


def _insert_token(info, res: "ScanResult", cell_occ: "Occurrence", src: str, at: int, note: str,
                  spaced: bool = False, around: tuple[str, str] | None = None) -> tuple[str, int, int]:
    """그 칸 원문 src의 글자 위치 at에 [[?]]를 넣어 추출 결과 파일에 쓰고, 같은 칸 자리들의 순번(index·ti·줄·순서)과
    icon_numbers 순번을 맞춘다 (res만 고침, 저장은 부른 쪽이). around: [[?]] 앞뒤에 붙일 글 (새 줄로 넣을 때 줄바꿈). 돌려줌 (새 원문, 새 토큰의 ti, 새 [[?]]의 index)."""
    fd = _ic.occ_dir(info, cell_occ.file)
    toks = list(_ic.TOKEN_RE.finditer(src))
    ph_old = [ti for ti, t in enumerate(toks) if t.group(1) == "?"]
    new_ti = sum(1 for t in toks if t.start() < at)
    new_idx = sum(1 for t in toks if t.group(1) == "?" and t.start() < at)
    if around is not None:
        token = around[0] + _ic.PLACEHOLDER + around[1]
    else:
        token = spaced_placeholder(src, at) if spaced else _ic.PLACEHOLDER
    new_src = src[:at] + token + src[at:]
    for f in _ic.extract_files(fd, cell_occ.page):
        rec = formats.read_page(f)
        r = (rec.get("regions") or {}).get(cell_occ.region)
        if r is not None and r.get("source") == src:
            r["source"] = new_src
            r["icon_note"] = note
            for e in r.get("icon_numbers") or []:  # 아이콘에 넣은 숫자의 자리: 뒤 아이콘들은 하나씩 밀린다
                if isinstance(e, dict) and isinstance(e.get("index"), int) and e["index"] >= new_ti:
                    e["index"] += 1
            if around is not None:
                _shift_line_marks(r, src, at)
            formats.write_page(f, rec)
    rows = _ic.tokens_in(new_src)
    for x in res.occurrences:
        if (x.file, x.page, x.region) != (cell_occ.file, cell_occ.page, cell_occ.region):
            continue
        ti = x.ti if (x.named or not (0 <= x.index < len(ph_old))) else ph_old[x.index]
        if ti >= new_ti:
            ti += 1
        if not x.named and x.index >= new_idx:
            x.index += 1
        x.ti = ti
        if 0 <= ti < len(rows):
            x.line, x.order = rows[ti][0], rows[ti][1]
        x.context = new_src.replace("\n", " / ")
    return new_src, new_ti, new_idx


def insert_at(text: str, box, token_boxes: dict, size: tuple[int, int], bands: list | None = None,
              span: tuple[float, float] | None = None, line_bands: dict | None = None) -> int:
    """원문에 없던 아이콘을 그림에서 새로 잡았을 때 [[?]]를 넣을 글자 위치 (카드 보기 ‘아이콘 추가’).
    1) 줄 고르기: 같은 줄(세로로 상자 높이의 절반 이상 겹침)에 자리를 아는 아이콘 토큰이 있으면 그 토큰의 줄. 없으면 상자
       가운데 높이로 고른다 (글 줄 띠 bands 수가 원문의 글 줄 수와 같으면 그 띠, 아니면 높이 비율).
    2) 줄 안 자리: 새 상자 왼쪽의 가장 가까운 토큰(없으면 줄 왼쪽 끝 span[0])과 오른쪽의 가장 가까운 토큰(없으면 줄 오른쪽
       끝 span[1]) 사이의 글자들에, 상자 가운데의 가로 비율만큼 들어간 글자 경계 (글자 폭: 전각 1, 반각 0.5, 토큰 1).
       토큰 안에는 넣지 않는다. 예: ‘AB●CD’에서 CD 오른쪽을 감싸면 ‘AB[[?]]CD[[?]]’.
    글자 사이의 자리는 짐작이다: 그 칸은 확정한 뒤 ② 원문 확인에서 다시 읽어 확인한다 (‘아이콘을 추가함’).
    token_boxes: {토큰 순번 ti: 상자}, size: (그림 폭, 높이), span: 그 줄 잉크의 (왼쪽, 오른쪽) x (없으면 그림 폭 전체)."""
    toks = list(_ic.TOKEN_RE.finditer(text))
    x0, y0, x1, y1 = (float(v) for v in box)
    cx, cy, h = (x0 + x1) / 2, (y0 + y1) / 2, max(1.0, y1 - y0)
    W, H = size
    lines = text.split("\n")
    starts, pos = [], 0
    for ln in lines:
        starts.append(pos)
        pos += len(ln) + 1

    def line_of(at: int) -> int:
        return max(i for i, st in enumerate(starts) if st <= at)

    same = []
    for ti, b in token_boxes.items():
        if not b or not (0 <= ti < len(toks)):
            continue
        ov = min(y1, b[3]) - max(y0, b[1])
        if ov >= 0.5 * min(h, max(1.0, b[3] - b[1])):
            same.append(ti)
    if same:
        li = max(set(line_of(toks[ti].start()) for ti in same), key=lambda k: sum(
            1 for ti in same if line_of(toks[ti].start()) == k))
    else:
        filled = [i for i, ln in enumerate(lines) if ln.strip()] or [0]
        # line_bands {글 줄 순번(빈 줄 뺌): 그 줄의 글자 높이 띠}: 원문 줄과 그림 줄을 짝지은 결과 (icons.line_pairing).
        # 이름표 줄(常時効果)처럼 그림 글 줄로 잡히지 않는 줄이 있어도 상자가 든 띠의 원문 줄을 고른다 (5쪽: 높이 비율로는
        # 동전 줄 대신 위 톱니 줄에 [[?]]가 들어갔다)
        hit = [k for k, v in (line_bands or {}).items()
               if 0 <= k < len(filled) and v[0] - 0.3 * (v[1] - v[0]) <= cy <= v[1] + 0.3 * (v[1] - v[0])]
        if hit:
            k = min(hit, key=lambda k: abs(cy - (line_bands[k][0] + line_bands[k][1]) / 2))
            li = filled[k]
            v = line_bands[k]
            if len(v) >= 4:  # 그 줄 글자 폭
                span = (float(v[2]), float(v[3]))
        elif bands and len(bands) == len(filled):
            k = min(range(len(bands)), key=lambda i: 0 if bands[i][0] <= cy <= bands[i][1]
                    else min(abs(cy - bands[i][0]), abs(cy - bands[i][1])))
        else:
            k = min(len(filled) - 1, max(0, int(cy / max(1, H) * len(filled))))
        li = filled[k]
    s0 = starts[li]
    s1 = s0 + len(lines[li].rstrip())
    s0 += len(lines[li]) - len(lines[li].lstrip())
    on_line = sorted(((token_boxes[ti][0] + token_boxes[ti][2]) / 2, ti) for ti in same
                     if line_of(toks[ti].start()) == li)
    left = [t for t in on_line if t[0] < cx]
    right = [t for t in on_line if t[0] >= cx]
    sx0, sx1 = span if span else (0.0, float(W))
    a, xa = (toks[left[-1][1]].end(), float(token_boxes[left[-1][1]][2])) if left else (s0, float(sx0))
    b, xb = (toks[right[0][1]].start(), float(token_boxes[right[0][1]][0])) if right else (s1, float(sx1))
    if b <= a:
        return a
    # 글자 칸 (토큰은 한 칸): [(시작, 끝, 폭)]
    cells, i = [], a
    seg_toks = {t.start(): t.end() for t in toks if a <= t.start() < b}
    while i < b:
        if i in seg_toks:
            cells.append((i, seg_toks[i], 1.0))
            i = seg_toks[i]
        else:
            cells.append((i, i + 1, _ic._units(text[i])))
            i += 1
    total = sum(c[2] for c in cells) or 1.0
    f = min(1.0, max(0.0, (cx - xa) / (xb - xa))) if xb > xa else (0.0 if cx <= xa else 1.0)
    want = f * total
    # 띄어 쓰는 영어 줄에서는 라틴 글자 둘 사이(낱말 한가운데)에는 넣지 않는다 (영문 카드 1쪽: ‘Trust ▸ Identify’의 ▸를
    # 감싸자 ‘Identi[[arrow]]fy’가 되었다). 숫자·문장 부호 옆은 그대로 된다 (‘Gain 2[[coin]].’)
    spaced = latin_spaced(lines[li])

    def word_edge(p: int) -> bool:
        return not (0 < p < len(text) and _LATIN.match(text[p - 1]) and _LATIN.match(text[p]))
    best, best_d, acc = a, abs(want), 0.0
    for c0, c1, wdt in cells:
        acc += wdt
        if spaced and not word_edge(c1):
            continue
        if abs(acc - want) < best_d:
            best, best_d = c1, abs(acc - want)
    return best


_LATIN = re.compile(r"[A-Za-z]")
_CJK = re.compile(r"[ぁ-んァ-ヶ一-龯々가-힣]")


def latin_spaced(line: str) -> bool:
    """띄어 쓰는 영어(라틴 글자) 줄인가: 아이콘 토큰을 뺀 글에 라틴 글자 2자 이상인 낱말이 빈칸으로 나뉘어 둘 이상 있고
    일본어·한국어 글자가 없다. 빈칸이 하나 섞인 일본어 줄(‘それをした場合 [[coin]] +2’)은 아니다."""
    t = _ic.TOKEN_RE.sub("", line)  # 토큰은 빼고 본다 (붙여 적은 ‘AB[[?]]CD’는 한 낱말)
    return not _CJK.search(t) and sum(1 for w in t.split() if len(_LATIN.findall(w)) >= 2) >= 2


def spaced_placeholder(src: str, at: int) -> str:
    """at에 넣을 [[?]] (띄어 쓰는 영어 줄이면 앞뒤 라틴 글자 낱말과 빈칸 하나로 떨어지게: ‘Trust Identify’ →
    ‘Trust [[?]] Identify’). 숫자·문장 부호·빈칸·아이콘 토큰 옆은 붙인 그대로 (‘2[[crate]]’, ‘[[coin]].’), 일본어 줄도 그대로."""
    st = src.rfind("\n", 0, at) + 1
    en = src.find("\n", at)
    end = en if en >= 0 else len(src)
    if not latin_spaced(src[st:end]):
        return _ic.PLACEHOLDER
    pre = " " if at > st and _LATIN.match(src[at - 1]) else ""
    post = " " if at < end and _LATIN.match(src[at]) else ""
    return pre + _ic.PLACEHOLDER + post


def add_icon(info, work: Path, anchor_occ: str, box) -> dict:
    """카드 보기 ‘아이콘 추가’: 원문에 없던 아이콘을 사람이 그림에서 감쌌다. 그 칸 원문에 [[?]]를 넣고(insert_at 규칙)
    새 자리(줄)를 만들어 그 상자로 그림을 자른다. anchor_occ = 같은 칸의 아무 자리.
    {"occ": 새 자리 id, "group": 새 줄, "line": 원문 줄, "order": 그 줄에서 몇째}. 상자가 너무 작으면 ValueError."""
    work = Path(work)
    res = _ic.load_scan(work)
    a = next(x for x in res.occurrences if x.id == anchor_occ)
    return _add_icon_at(info, work, res, a, box)


def add_icon_in_region(info, work: Path, file_dir: Path, page: int, region: str, box) -> dict:
    """아이콘이 하나도 없는 칸(영역)에 ‘아이콘 추가’: add_icon과 같지만 같은 칸의 자리 대신 칸(파일·쪽·영역)으로 정한다.
    찾기 결과(scan)가 아직 없으면 새로 만든다. ‘글자만’ 영역·원문이 없는 칸이면 ValueError."""
    from app.workspace import data_root, game_file_key

    work = Path(work)
    if (work / "scan.json").exists():
        res = _ic.load_scan(work)
    else:
        (work / "crops").mkdir(parents=True, exist_ok=True)
        res = _ic.ScanResult()
    fd = Path(file_dir)
    if _ic.text_only_cells(fd)(int(page), region):
        raise ValueError("‘글자만’ 영역에는 아이콘을 넣지 않습니다")
    try:
        rel = str(fd.relative_to(data_root(info)))
    except ValueError:
        rel = str(fd.relative_to(info.dir))
    a = _ic.Occurrence("", rel, game_file_key(fd), int(page), region, -1, "")
    a.unique = _ic.PictureCells(fd)(int(page), region)
    return _add_icon_at(info, work, res, a, box)


_ROWS_CACHE: OrderedDict = OrderedDict()  # (그림 내용 해시, 모양) -> 글 줄 배치. 원문과는 상관없다
_ROWS_CACHE_MAX = 8
_ROWS_LOCK = threading.Lock()


def _found_rows(img) -> tuple[list[dict], list[dict]]:
    """그림에서 찾은 글 줄 (줄들, 얇아서 따로 준 줄들). 한 장에 1초쯤 걸리는데 상자를 저장하고 다시 읽을 때마다 되풀이했다:
    그림 내용이 같으면 전에 찾은 것을 준다. 줄은 읽기만 한다."""
    from app.erase_text import text_layout, text_mask

    a = np.ascontiguousarray(img)
    key = (hashlib.blake2b(a.data, digest_size=16).digest(), a.shape, a.dtype.str)
    with _ROWS_LOCK:
        if key in _ROWS_CACHE:
            _ROWS_CACHE.move_to_end(key)
            return _ROWS_CACHE[key]
    H, W = img.shape[:2]
    lay = text_layout(img, text_mask(img, (0, 0, W, H)), (0, 0, W, H))
    got = (lay.get("lines") or [], lay.get("small") or [])
    with _ROWS_LOCK:
        _ROWS_CACHE[key] = got
        while len(_ROWS_CACHE) > _ROWS_CACHE_MAX:
            _ROWS_CACHE.popitem(last=False)
    return got


def sure_text_rows(img, lines: list[str]) -> dict[int, list]:
    """지우기와 같은 방법으로 찾은 글 줄 {원문 줄 순번: [x0, y0, x1, y1]}. 폭이 글자 수 × 글자 크기와 확실히 맞을 때만, 아니면 {}
    (문양·테두리가 글 줄과 붙는 큰 영역은 _bands_text_first로 줄을 찾지 못한다). 아이콘이 든 줄·숫자만 있는 줄은 넣지 않는다."""
    from app.erase_text import _CJK, _clear_lines, is_icon_line

    plain = [i for i, t in enumerate(lines) if not is_icon_line(t) and not _ic.TOKEN_RE.search(t)]
    if len(plain) < 2:
        return {}
    (found, small), body = _found_rows(img), [lines[i] for i in plain]
    kept = _clear_lines(found, body)
    if kept is None and small:  # 큰 그림에 견줘 얇아서 따로 준 줄(괄호 각주)까지 있어야 맞는 칸
        # 얇은 줄에는 카드 번호도 있다: 짧은 영문 줄(‘FREE’)은 그것과 맞을 수 있어 넣지 않는다 (match_source_lines와 같다)
        plain = [i for i in plain if _CJK.search(lines[i])]
        kept = _clear_lines(sorted(found + small, key=lambda ln: ln["bbox"][1]), [lines[i] for i in plain])
    return {i: ln["bbox"] for i, ln in zip(plain, kept or [])}


def _sure_gap(img, lines: list[str], y0: float, y1: float, token_boxes: dict) -> int | None:
    """상자(y0~y1)를 몇째 원문 줄 앞에 넣을지: 확실한 글 줄(sure_text_rows)과의 위아래로. 그 두 글 줄 사이에 이미 있는 아이콘 줄은
    아는 자리(token_boxes)로 차례를 정한다. 확실하지 않으면 None."""
    rows = sure_text_rows(img, lines)
    if not rows:
        return None
    mid = (y0 + y1) / 2
    above = [i for i, b in rows.items() if (b[1] + b[3]) / 2 < mid]
    below = [i for i, b in rows.items() if (b[1] + b[3]) / 2 >= mid]
    at = max(above) + 1 if above else 0
    if not below:
        rest = lines[at:]
        # 마지막 글 줄 아래: 뒤에 다른 줄(쪽 번호 등)이 있으면 그것과의 차례를 모른다
        return at if not rest else None
    ti = sum(len(_ic.TOKEN_RE.findall(t)) for t in lines[:at])
    for i in range(at, min(below)):
        n = len(_ic.TOKEN_RE.findall(lines[i]))
        known = [token_boxes.get(k) for k in range(ti, ti + n)]
        ti += n
        if not known or not all(known):
            return None
        if sum((b[1] + b[3]) / 2 for b in known) / n >= mid:
            return i
        at = i + 1
    return at


def own_line_gap(img, src: str, box, token_boxes: dict) -> int | None:
    """감싼 상자가 글 줄 속이 아니라 혼자 한 줄을 차지하는 아이콘(줄)이면 몇째 글 줄 앞에 새 줄로 넣을지 (빈 줄 뺀 순번,
    맨 뒤면 글 줄 수). 글 줄 속 아이콘이거나 그 높이에 이미 아는 아이콘이 있으면 None (insert_at이 정한다).
    큰 아이콘 줄(‘4 [tile] [potion]’)을 읽지 못한 칸에서 감싸면 가까운 글 줄 한가운데에 끼었다 (‘プレイ[[…]]時効果’)."""
    H = img.shape[0]
    x0, y0, x1, y1 = (float(v) for v in box)
    h = y1 - y0
    lines = [ln for ln in src.split("\n") if ln.strip()]
    if not lines:
        return None
    for b in token_boxes.values():
        if b and min(y1, b[3]) - max(y0, b[1]) >= 0.5 * min(h, max(1.0, b[3] - b[1])):
            return None
    comps, rules = _ic._text_components(_ic._ink(img, H / len(lines) * 0.6))
    # 상자 옆(같은 높이)의 글자 폭: 숫자 하나(‘4’)쯤이면 아이콘 줄, 더 많으면 글 줄 속 아이콘
    beside = [c for c in comps if y0 <= c[1] + c[3] / 2 <= y1 and (c[0] + c[2] <= x0 + 2 or c[0] >= x1 - 2)
              and c[3] >= 0.15 * h and c[4] >= 0.12 * c[2] * c[3]]
    if sum(c[2] for c in beside) > 0.6 * h:
        return None
    rest = [c for c in comps if c[1] + c[3] <= y0 + 0.2 * h or c[1] >= y1 - 0.2 * h]
    tf = [b for b in _ic._bands_text_first(rest, rules) if b[1] <= y0 + 0.2 * h or b[0] >= y1 - 0.2 * h]
    pairing, cost = _ic.line_pairing(lines, tf, rest)
    # 문양·테두리 조각이 여러 줄로 잡히는 큰 영역: 글자 크기까지 확실히 맞는 줄들로 정한다. 높이 비율로 어림하면 글 위에 있는
    # 아이콘이 첫 줄과 둘째 줄 사이로 들어갔다
    sure = _sure_gap(img, lines, y0, y1, token_boxes)
    if sure is not None:
        return sure
    if pairing and cost < 0.35:
        below = [j for j, b in pairing.items() if tf[b][0] >= y1 - 0.2 * h]
        above = [j for j, b in pairing.items() if tf[b][1] <= y0 + 0.2 * h]
        if below:
            return min(below)
        if above:
            return max(above) + 1
    return min(len(lines), max(0, round((y0 + y1) / 2 / max(1, H) * len(lines))))


def _add_icon_at(info, work: Path, res: "ScanResult", a: "Occurrence", box) -> dict:
    """add_icon·add_icon_in_region의 몸통: a = 그 칸을 가리키는 자리 (파일·쪽·영역·그림 배경 여부만 쓴다)."""
    _fd, img, src = _occ_region(info, a)
    H, W = img.shape[:2]
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    x0, x1 = sorted((max(0, min(W, x0)), max(0, min(W, x1))))
    y0, y1 = sorted((max(0, min(H, y0)), max(0, min(H, y1))))
    if x1 - x0 < 4 or y1 - y0 < 4:
        raise ValueError("잡은 자리가 너무 작습니다")
    token_boxes = {ti: x.box for ti, x in cell_occurrences(res, a, src).items() if x.box}
    for ti, t in enumerate(_ic.TOKEN_RE.finditer(src)):  # 자리가 없는 토큰은 줄 배치로 찾아 본다
        if ti not in token_boxes:
            b = _ic.locate(img, src, ti)[0]
            if b is not None:
                token_boxes[ti] = list(b)
    bands, span, line_bands = None, None, None
    try:
        ink = _ic._ink(img, _ic.text_em(img, src))
        bands = _ic._bands(ink)
        cols = np.where(ink[y0:y1].any(axis=0))[0]  # 새 상자 높이의 잉크 (그 줄의 왼쪽·오른쪽 끝)
        if len(cols):
            span = (float(cols[0]), float(cols[-1]))
        # 원문 글 줄 ↔ 글자 높이 띠 짝 (이름표 줄·원문에 없는 아이콘 줄이 있어도): 상자가 든 띠의 원문 줄에 넣는다
        filled_lines = [ln for ln in src.split("\n") if ln.strip()]
        ink_l = _ic._ink(img, H / max(1, len(filled_lines)) * 0.6)  # locate와 같은 잉크 (줄 띠를 같게 잡게)
        comps, rules = _ic._text_components(ink_l)
        tf = _ic._bands_text_first(comps, rules)
        pairing, cost = _ic.line_pairing(filled_lines, tf, comps)
        if pairing and cost < 0.35:
            line_bands = {}
            for j, b in pairing.items():
                b0, b1 = tf[b]
                # 그 줄의 글자 덩어리 (새 상자와 가로로 겹치는 것은 아이콘 조각이라 뺀다)
                xs = [(c[0], c[0] + c[2]) for c in comps if b0 <= c[1] + c[3] / 2 <= b1 and c[4] >= 30
                      and 0.6 * (b1 - b0) <= c[3] <= 1.4 * (b1 - b0)  # 글자 높이 띠라 띠 높이 = 글자 높이
                      and (c[0] + c[2] <= x0 or c[0] >= x1)]
                # (띠 위, 아래, 그 줄 글자의 왼쪽 끝, 오른쪽 끝): 줄 안 자리를 그 줄 글자 폭으로 잰다 (색 판 테두리 말고).
                # 상자가 글자들 왼쪽이면 줄 맨 앞, 오른쪽이면 줄 끝 (insert_at이 비율을 0~1로 자른다)
                line_bands[j] = (b0, b1, min(x for x, _ in xs), max(x for _, x in xs)) if xs else (b0, b1)
    except Exception:  # noqa: BLE001 - 띠를 못 찾으면 높이 비율·그림 폭으로
        pass
    try:
        gap = own_line_gap(img, src, (x0, y0, x1, y1), token_boxes)
    except Exception:  # noqa: BLE001 - 줄을 가르지 못하면 글 줄 속 자리로
        gap = None
    if gap is not None:
        starts = [m.start() for m in re.finditer(r"[^\n]+", src) if m.group(0).strip()]
        at, around = (starts[gap], ("", "\n")) if gap < len(starts) else (len(src.rstrip("\n")), ("\n", ""))
    else:
        at, around = insert_at(src, (x0, y0, x1, y1), token_boxes, (W, H), bands, span, line_bands), None
    new_src, new_ti, new_idx = _insert_token(info, res, a, src, at, "카드 보기에서 원문에 없던 아이콘을 넣음",
                                             spaced=True, around=around)
    new_id = next_occ_id(res, work)
    g = f"위치 못 찾음 {new_id}"
    line, order, _nm = _ic.tokens_in(new_src)[new_ti]
    same = [k for k, x in enumerate(res.occurrences) if (x.file, x.page, x.region) == (a.file, a.page, a.region)]
    if not same:  # 아이콘이 없던 칸: 같은 카드(쪽)의 다른 칸 뒤에, 없으면 맨 뒤에
        same = [k for k, x in enumerate(res.occurrences) if (x.file, x.page) == (a.file, a.page)] or [
            len(res.occurrences) - 1]
    res.occurrences.insert(max(same) + 1, _ic.Occurrence(
        new_id, a.file, a.file_key, a.page, a.region, new_idx, new_src.replace("\n", " / "),
        group=g, line=line, order=order, reason="카드 보기에서 새로 넣은 자리", unique=a.unique, ti=new_ti, added=True))
    res.groups[g] = {"rep": "", "count": 1}
    _ic.save_scan(work, res)
    r = set_manual_box(info, work, new_id, (x0, y0, x1, y1))
    return {"occ": new_id, "group": r["group"], "line": line, "order": order, "dict": r.get("dict", "")}


def resolve_suggested_name(info, res: "ScanResult", group: str) -> str:
    """제안 받은 이름이 이미 있는 이름과 겹칠 때: 그림이 같으면 같은 아이콘으로(사전 아이콘이면 group["dict"]),
    다르면 뒤에 _2, _3 …을 붙여 다른 이름으로 바꾼다. 결과: "same_dict" | "same_row" | "renamed" | ""."""
    gi = res.groups.get(group) or {}
    name = (gi.get("suggest") or "").strip()
    by_id = {o.id: o for o in res.occurrences}
    rep = by_id.get(gi.get("rep") or "")
    if not name or rep is None or not rep.png:
        return ""
    sh = _ic.shape_pair(_ic.load_png(Path(rep.png)))
    known = _ic._known_shapes(info)
    taken = set(_ic.load_dictionary(info)["icons"])
    if rep.unique:  # 그림 배경 칸의 아이콘: 그림이 같아 보여도 같은 아이콘으로 보지 않고 겹치면 다른 이름
        for g, o_gi in res.groups.items():
            if g != group and not o_gi.get("not_icon"):
                taken.add(o_gi.get("suggest") or "")
        if name not in taken:
            return ""
        gi["suggest"] = free_name(name, taken)
        return "renamed"
    if name in known and _ic.number_allows(known[name][1], rep.num) and _ic.same_icon(sh, known[name][0]) >= _ic.SAME_SHAPE:
        gi["dict"], gi["dict_how"] = name, "same"  # 사전의 그 아이콘과 같음: 같은 아이콘으로 등록
        return "same_dict"
    for g, o_gi in res.groups.items():
        if g == group or o_gi.get("not_icon"):
            continue
        if gi.get("shape") and o_gi.get("shape") == gi.get("shape"):
            continue  # 모양이 같은 줄: 같은 이름이 맞다 (확정할 때 한 아이콘이 된다)
        o_name = o_gi.get("suggest") or ""
        taken.add(o_name)
        if o_name == name and name not in known:
            o_rep = by_id.get(o_gi.get("rep") or "")
            if (o_rep is not None and o_rep.png and o_rep.num == rep.num
                    and _ic.same_icon(sh, _ic.shape_pair(_ic.load_png(Path(o_rep.png)))) >= _ic.SAME_SHAPE):
                return "same_row"  # 다른 줄과 같은 그림: 같은 이름 그대로 (확정할 때 한 아이콘이 된다)
    if name not in taken:
        return ""
    gi["suggest"] = free_name(name, taken)  # 그림이 다른 아이콘: 다른 이름
    return "renamed"


def free_name(name: str, taken: set) -> str:
    """name이 이미 있을 때 쓸 다른 이름.
    coin·coin_2가 있으면 coin_2 -> coin_3 처럼 이미 있는 번호만 이어 간다 (coin, coin_2, …, coin_N이 빠짐없이 있을 때만).
    그 밖에는 숫자에 뜻이 있는 이름으로 보고 떼지 않는다: dice·dice_6만 있으면 dice_6_2, gold_2만 있으면 gold_2_2
    (이름 제안은 gold_2처럼 그림의 숫자를 이름에 넣으므로, 번호를 바꾸면 다른 값이 된다)."""
    m = re.fullmatch(r"(.+)_(\d+)", name)
    copies = bool(m) and m.group(1) in taken and all(f"{m.group(1)}_{i}" in taken for i in range(2, int(m.group(2))))
    base = m.group(1) if copies else name
    k = 2
    while f"{base}_{k}" in taken:
        k += 1
    return f"{base}_{k}"
