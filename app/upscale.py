"""한글 넣기 전 해상도 키우기 (옵션, 기본 끔).

지운 카드(cleared/)의 배경 스캔 그림이 TARGET_DPI보다 낮으면, 한글 넣기(⑥)가 쪽 사본에 글자를 넣기 직전에
배경 그림을 TARGET_DPI로 키운다. 원문 읽기·아이콘 찾기·지우기는 원본 해상도 그대로 한다 (읽기는 원본이 가장 정확하고,
아이콘 사전도 원본에서 잘라 둔 것이다).

- 쪽 크기(pt)와 그림이 놓인 자리는 바꾸지 않는다: 배경 그림 스트림만 같은 xref에 더 큰 그림으로 바꿔 넣는다
  (Page.replace_image). 그래서 영역·아이콘 상자·글자 자리(pt)가 그대로 맞는다.
- 지우기가 배경 위에 덮은 패치(무손실 조각)는 먼저 배경 픽셀에 합친 뒤 함께 키우고, 패치 그림은 투명하게 지운다
  (낮은 해상도 조각이 키운 배경 위에 남지 않게).
- 방법: lanczos — 망점 줄이기(약한 가우시안) → Lanczos → 약한 언샤프 (빠름, 없는 무늬를 만들지 않음).
        waifu2x — waifu2x 사진 모델(swin_unet photo, 잡음 줄이기 1단계, 2배)로 키운 뒤 목표 크기에 맞춘다
        (느림, 더 선명). 모델: models/waifu2x/ (MIT, nunif).

화면 라이브러리를 쓰지 않는다 (엔진). 설정은 app.settings (upscale_on·upscale_method·upscale_descreen).
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

import cv2
import numpy as np

TARGET_DPI = 300  # 키울 목표 해상도
UPSCALE_BELOW_DPI = 295  # 배경 그림이 이보다 낮을 때만 키운다 (거의 300인 그림을 1~2%만 키우지 않게)
ASK_BELOW_DPI = 250  # 파일 넣기에서 이보다 낮은 파일이 있으면 키우기를 켤지 묻는다
METHODS = ("lanczos", "waifu2x")
METHOD_LABELS = {
    "lanczos": "Lanczos (빠름 · 약하게 선명하게)",
    "waifu2x": "waifu2x 사진 모델 (느림 · 더 선명)",
}
MODEL_REL = Path("models") / "waifu2x" / "swin_unet_photo_noise1_scale2x.onnx"
MODEL_OFFSET = 8  # 모델이 입력 네 변에서 깎는 픽셀 (출력 = 2 × (입력 - 2 × 8))
MODEL_MULTIPLE = 4  # (입력 - 2 × MODEL_OFFSET)이 이 수의 배수여야 모델이 돈다 (아니면 onnxruntime이 Add 노드에서 실패)
TILE = 240  # 한 번에 모델에 넣는 조각 (네 변 여유 MODEL_OFFSET + TILE_MARGIN을 더해 넣는다)
TILE_MARGIN = 8  # 조각 경계가 보이지 않게 더 넣었다가 깎는 여유 (입력 픽셀)
DESCREEN_SIGMA = 0.6  # 망점 줄이기 가우시안 (300dpi 원본 픽셀 기준, 낮은 해상도는 그만큼 약하게)
UNSHARP_AMOUNT = 0.6  # 키운 뒤 약하게 선명하게
UNSHARP_SIGMA = 1.0  # (키운 픽셀, 2배보다 많이 키우면 배율에 맞춰 넓힌다)
JPEG_QUALITY = 92  # 원래 배경이 JPEG(DCT)면 키운 그림도 JPEG로 (무손실로 넣으면 카드마다 몇 MB씩 커진다)


# ---------------------------------------------------------------- 설정
def config_from_settings(s) -> dict | None:
    """app.settings.Settings -> 키우기 설정 dict (끔이면 None). 한글 넣기 재료 지문(compose_sig)에도 들어간다."""
    if not getattr(s, "upscale_on", False):
        return None
    method = getattr(s, "upscale_method", "lanczos")
    if method not in METHODS:
        method = "lanczos"
    if method == "waifu2x" and not model_available():  # 모델 파일이 없으면 Lanczos로 (한글 넣기가 멈추지 않게)
        method = "lanczos"
    cfg = {"method": method, "descreen": bool(getattr(s, "upscale_descreen", True)), "target_dpi": TARGET_DPI}
    if method == "waifu2x":
        cfg["model"] = MODEL_REL.name
    return cfg


def current_config() -> dict | None:
    """지금 앱 설정의 키우기 설정 (끔이면 None)."""
    from app import settings

    return config_from_settings(settings.load())


def needs_upscale(dpi: float | None) -> bool:
    """이 해상도의 배경 그림을 키우나 (모르면 키우지 않는다)."""
    return bool(dpi) and float(dpi) < UPSCALE_BELOW_DPI


def page_dpi(meta: dict) -> float | None:
    """지우기 메타의 배경 그림 해상도 (가로·세로 중 낮은 값). 벡터 쪽(배경 그림 없음)이면 None."""
    bgm = (meta or {}).get("background_image") or {}
    if bgm.get("virtual") or not bgm.get("dpi"):
        return None
    return float(min(bgm["dpi"]))


def config_for_page(cfg: dict | None, meta: dict) -> dict | None:
    """이 쪽에 쓸 키우기 설정: 키우기를 켰고 배경 그림이 낮은 해상도일 때만 (아니면 None)."""
    return cfg if cfg and needs_upscale(page_dpi(meta)) else None


# ---------------------------------------------------------------- 모델
def model_path() -> Path:
    """waifu2x 모델 파일 (exe는 묶음 폴더, 개발 중에는 저장소의 models/)."""
    from app import settings

    return settings.resource_root() / MODEL_REL


def model_available() -> bool:
    return model_path().is_file()


_SESSIONS: dict[str, object] = {}
_SESSION_LOCK = threading.Lock()


def _session(path: Path | None = None):
    """onnxruntime 세션 (프로세스마다 한 번 만든다)."""
    path = Path(path or model_path())
    key = str(path)
    with _SESSION_LOCK:
        if key not in _SESSIONS:
            if not path.is_file():
                raise FileNotFoundError(f"waifu2x 모델 파일이 없습니다: {path}")
            import multiprocessing

            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            if multiprocessing.current_process().name != "MainProcess":
                opts.intra_op_num_threads = 2  # 한글 넣기가 여러 프로세스로 돌 때 코어를 서로 빼앗지 않게
            _SESSIONS[key] = ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
        return _SESSIONS[key]


def waifu2x_2x(img: np.ndarray, session=None, tile: int = TILE, cancel=None) -> np.ndarray:
    """RGB uint8 그림을 waifu2x로 정확히 2배 키운다 (조각으로 나눠 돌리고 경계 여유는 깎는다).

    session: run(None, {"x": NCHW float32 0~1}) -> [NCHW] 이고 출력이 2 × (입력 - 2 × MODEL_OFFSET)인 것.
    """
    session = session or _session()
    h0, w0 = img.shape[:2]
    # 모델은 (입력 - 2 × MODEL_OFFSET)이 MODEL_MULTIPLE의 배수여야 돈다: 그림을 오른쪽·아래로 늘려 배수로 맞추고
    # 조각도 배수로 자른 뒤, 다 키우면 늘린 만큼 깎는다
    tile = max(MODEL_MULTIPLE, tile // MODEL_MULTIPLE * MODEL_MULTIPLE)
    h, w = -(-h0 // MODEL_MULTIPLE) * MODEL_MULTIPLE, -(-w0 // MODEL_MULTIPLE) * MODEL_MULTIPLE
    pad = MODEL_OFFSET + TILE_MARGIN
    src = cv2.copyMakeBorder(img, pad, pad + h - h0, pad, pad + w - w0, cv2.BORDER_REFLECT_101)
    out = np.empty((h * 2, w * 2, 3), np.uint8)
    for y0 in range(0, h, tile):
        for x0 in range(0, w, tile):
            if cancel is not None:
                cancel.check()
            th, tw = min(tile, h - y0), min(tile, w - x0)
            # 조각 + 네 변 여유(모델이 깎는 것 + 경계 여유). src 좌표는 pad만큼 밀려 있다
            crop = src[y0:y0 + th + 2 * pad, x0:x0 + tw + 2 * pad]
            x = np.ascontiguousarray(crop.transpose(2, 0, 1)[None].astype(np.float32) / 255.0)
            y = session.run(None, {"x": x})[0][0]  # (3, 2*(th+2*TILE_MARGIN), 2*(tw+2*TILE_MARGIN))
            m = 2 * TILE_MARGIN
            y = y[:, m:m + 2 * th, m:m + 2 * tw]
            out[2 * y0:2 * (y0 + th), 2 * x0:2 * (x0 + tw)] = np.clip(y.transpose(1, 2, 0) * 255.0 + 0.5, 0, 255
                                                                       ).astype(np.uint8)
    return out[:2 * h0, :2 * w0]


# ---------------------------------------------------------------- 그림 처리 (numpy만)
def descreen(img: np.ndarray, sigma: float = DESCREEN_SIGMA) -> np.ndarray:
    """인쇄 망점을 줄인다 (약한 가우시안). 글자를 이미 지운 배경에 쓰므로 작은 글자가 뭉개질 걱정은 없다."""
    return cv2.GaussianBlur(img, (0, 0), sigma) if sigma > 0 else img


def unsharp(img: np.ndarray, amount: float = UNSHARP_AMOUNT, sigma: float = UNSHARP_SIGMA) -> np.ndarray:
    if amount <= 0:
        return img
    blur = cv2.GaussianBlur(img, (0, 0), sigma)
    return cv2.addWeighted(img, 1.0 + amount, blur, -amount, 0)


def _resize(img: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    w, h = size
    if (img.shape[1], img.shape[0]) == (w, h):
        return img
    shrink = w < img.shape[1]
    return cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA if shrink else cv2.INTER_LANCZOS4)


def upscale_image(img: np.ndarray, size: tuple[int, int], method: str = "lanczos", descreen_on: bool = True,
                  session=None, cancel=None, src_dpi: float | None = None) -> np.ndarray:
    """RGB uint8 그림을 size(w, h)로 키운다. src_dpi: 원래 해상도 (망점 줄이기 세기를 정한다, 모르면 TARGET_DPI)."""
    if method not in METHODS:
        raise ValueError(f"모르는 키우기 방법: {method}")
    # 망점은 해상도가 높은 스캔에서만 보인다: 낮은 해상도(사진 등)는 망점이 이미 뭉개져 있어 흐리게만 된다
    dpi = float(src_dpi or TARGET_DPI)
    work = descreen(img, DESCREEN_SIGMA * min(1.0, dpi / TARGET_DPI)) if descreen_on else img
    if method == "lanczos":
        factor = size[0] / max(1, img.shape[1])
        return unsharp(_resize(work, size), UNSHARP_AMOUNT, UNSHARP_SIGMA * max(1.0, factor / 2))
    # waifu2x: 2배씩(최대 두 번) 키운 뒤 목표 크기에 맞춘다. 모델이 잡음 줄이기·선명하게를 하므로 언샤프는 하지 않는다
    for _ in range(2):
        if work.shape[1] >= size[0] and work.shape[0] >= size[1]:
            break
        work = waifu2x_2x(work, session, cancel=cancel)
    return _resize(work, size)


def target_size(size: tuple[int, int], dpi: float, target_dpi: int = TARGET_DPI) -> tuple[int, int]:
    f = target_dpi / float(dpi)
    return max(1, int(round(size[0] * f))), max(1, int(round(size[1] * f)))


# ---------------------------------------------------------------- PDF 쪽
def _image_px_box(info: dict, bg) -> tuple[float, float, float, float]:
    """쪽에 놓인 그림(get_image_info 한 개)의 네 모서리를 배경 그림 픽셀 좌표로 (감싸는 사각형)."""
    a, b, c, d, e, f = info["transform"]
    pts = []
    for s, t in ((0, 0), (1, 0), (0, 1), (1, 1)):
        x, y = s * a + t * c + e, s * b + t * d + f
        pts.append(bg.pt_point_to_px(x, y) if bg.transform is not None else
                   ((x - bg.bbox[0]) / (bg.bbox[2] - bg.bbox[0]) * bg.size[0],
                    (y - bg.bbox[1]) / (bg.bbox[3] - bg.bbox[1]) * bg.size[1]))
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


def _find_patch(infos: list, box_px, size_px, bg, used: set) -> dict | None:
    """지우기 메타의 패치(bbox_px·size_px)와 같은 자리·크기로 놓인 그림."""
    best, err = None, 0.75  # 픽셀 격자에 맞춰 놓았으므로 모서리가 1px 안쪽으로 맞아야 같은 패치
    for info in infos:
        if info["xref"] in used or (info["width"], info["height"]) != tuple(size_px):
            continue
        q = _image_px_box(info, bg)
        e = max(abs(u - v) for u, v in zip(q, box_px))
        if e < err:
            best, err = info, e
    return best


def _pixmap_rgb(doc, xref: int) -> np.ndarray:
    import pymupdf

    pix = pymupdf.Pixmap(doc, xref)
    if pix.alpha or pix.colorspace is None or pix.colorspace.n != 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)  # 패치는 RGB로 넣었다 (혹시 다르면 RGB로)
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, :3].copy()


def _keep_colorspace(doc, xref: int, kind: str, val: str) -> None:
    """바꿔 넣은 그림의 색 공간을 원래 값으로 (인쇄 색 관리에서 색이 바뀌지 않게). RGB 그대로인 것만 되돌린다:
    DeviceRGB 또는 3채널 ICCBased. Indexed 등은 MuPDF가 RGB로 풀어 넣었으므로 되돌리면 그림이 깨진다."""
    if kind == "name" and val == "/DeviceRGB":
        doc.xref_set_key(xref, "ColorSpace", val)
        return
    if kind != "xref":
        return
    try:
        obj = doc.xref_object(int(val.split()[0]), compressed=True)
    except (ValueError, IndexError, RuntimeError):
        return
    m = re.match(r"\s*\[\s*/ICCBased\s+(\d+)\s+0\s+R\s*\]", obj)
    if m and doc.xref_get_key(int(m.group(1)), "N")[1] == "3":
        doc.xref_set_key(xref, "ColorSpace", val)


def _patch_pixels(big: np.ndarray, box_px, scale: tuple[float, float], size: tuple[int, int]) -> np.ndarray:
    """키운 배경(big)에서 패치 자리(원래 격자의 box_px)를 size(w, h)로 뽑는다 (패치가 놓인 자리 그대로 다시 그리게)."""
    u0, v0, u1, v1 = box_px
    w, h = size
    ax, ay = (u1 - u0) * scale[0] / w, (v1 - v0) * scale[1] / h
    m = np.array([[ax, 0, u0 * scale[0] + 0.5 * ax - 0.5], [0, ay, v0 * scale[1] + 0.5 * ay - 0.5]], np.float64)
    return cv2.warpAffine(big, m, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_REPLICATE)


def _put_image(page, xref: int, pixels: np.ndarray, jpeg: bool) -> None:
    import pymupdf

    doc = page.parent
    kind, cs_val = doc.xref_get_key(xref, "ColorSpace")
    if jpeg:
        ok, enc = cv2.imencode(".jpg", cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if not ok:
            raise RuntimeError("키운 그림을 JPEG로 만들지 못함")
        page.replace_image(xref, stream=enc.tobytes())
    else:
        h, w = pixels.shape[:2]
        page.replace_image(xref, pixmap=pymupdf.Pixmap(pymupdf.csRGB, w, h, np.ascontiguousarray(pixels).tobytes(), 0))
    _keep_colorspace(doc, xref, kind, cs_val)


def upscale_page(page, meta: dict, cfg: dict, session=None, cancel=None) -> dict:
    """한글 넣기 직전의 지운 쪽 사본(page)의 배경 그림을 cfg대로 TARGET_DPI로 키운다. 기록 dict를 돌려준다.

    키우지 않으면 {"skipped": 이유}. 쪽 크기·그림 자리·벡터·글자 레이어·그리는 순서는 그대로 둔다:
    배경 그림과 지우기 패치마다 같은 xref에 더 촘촘한 그림을 바꿔 넣는다 (패치는 그 아래 남은 벡터를 계속 가린다).
    """
    from app.erase import find_background_image_or_none, load_image_rgb
    from app.progress import Cancelled

    bg = find_background_image_or_none(page)
    if bg is None:
        return {"skipped": "배경 스캔 그림이 없는 쪽"}
    dpi = min(bg.dpi)
    if not needs_upscale(dpi):
        return {"skipped": f"이미 {round(dpi)}dpi"}
    doc = page.parent
    if any(doc.xref_get_key(bg.xref, k)[0] != "null" for k in ("SMask", "Mask")):
        return {"skipped": "투명 마스크가 있는 배경 그림"}  # 바꿔 넣으면 마스크가 사라진다
    try:
        base = load_image_rgb(doc, bg.xref, bg.turns)
    except NotImplementedError as e:  # CMYK 등: 색을 바꾸지 않으려고 그대로 둔다
        return {"skipped": str(e)}
    if (base.shape[1], base.shape[0]) != tuple(bg.size):
        return {"skipped": "배경 그림 크기가 쪽 정보와 다름"}
    # 패치를 배경 픽셀에 합친다 (패치는 배경 픽셀 격자에 정확히 맞춰 놓았다): 키운 배경이 패치 자리에서도 지운 모습이게
    infos = [x for x in page.get_image_info(xrefs=True) if x.get("xref", 0) not in (0, bg.xref)]
    placed = {}
    for x in infos:
        placed[x["xref"]] = placed.get(x["xref"], 0) + 1
    used: set[int] = set()
    patches = []  # [(xref, bbox_px)]
    for pt in meta.get("patches") or []:
        box, psize = pt.get("bbox_px"), pt.get("size_px")
        if not box or not psize:
            continue
        info = _find_patch(infos, box, psize, bg, used)
        if info is None:  # 지운 조각을 못 찾으면 키우지 않는다 (키운 배경 위 패치가 어긋나 글자가 되살아나지 않게)
            return {"skipped": "지운 조각을 찾지 못함"}
        if placed[info["xref"]] > 1:  # 같은 그림을 여러 자리에 쓴 패치: 자리마다 다른 그림으로 바꿀 수 없다
            return {"skipped": "같은 지운 조각을 여러 자리에 씀"}
        used.add(info["xref"])
        u0, v0, u1, v1 = (int(round(v)) for v in box)
        px = _pixmap_rgb(doc, info["xref"])
        cu0, cv0, cu1, cv1 = max(u0, 0), max(v0, 0), min(u1, base.shape[1]), min(v1, base.shape[0])  # 밖은 자른다
        if cu1 > cu0 and cv1 > cv0:
            base[cv0:cv1, cu0:cu1] = px[cv0 - v0:cv1 - v0, cu0 - u0:cu1 - u0]
        patches.append((info["xref"], (u0, v0, u1, v1)))
    size = target_size(bg.size, dpi, int(cfg.get("target_dpi") or TARGET_DPI))
    method = cfg.get("method", "lanczos")
    rec: dict = {}
    try:
        big = upscale_image(base, size, method, bool(cfg.get("descreen", True)), session, cancel, src_dpi=dpi)
    except Cancelled:
        raise
    except Exception as e:  # noqa: BLE001 - 모델이 없거나 onnxruntime이 실패하면 Lanczos로 (한글 넣기는 계속)
        if method == "lanczos":
            raise
        from app.applog import log

        log.warning("waifu2x로 키우지 못해 Lanczos로 키움: %s", e, exc_info=True)
        rec["fallback"] = f"waifu2x 실패, Lanczos로: {e}"
        method = "lanczos"
        big = upscale_image(base, size, method, bool(cfg.get("descreen", True)), src_dpi=dpi)
    sx, sy = size[0] / bg.size[0], size[1] / bg.size[1]
    filt = doc.xref_get_key(bg.xref, "Filter")[1]
    # 같은 xref에 바꿔 넣는다: 쪽의 그리기 명령(cm)은 그대로라 같은 자리·크기에 더 촘촘한 그림이 그려진다
    _put_image(page, bg.xref, np.rot90(big, bg.turns), jpeg="DCT" in filt or "JPX" in filt)
    for xref, box in patches:  # 패치도 같은 자리에 키운 배경의 그 부분으로 (그리는 순서 그대로, 무손실)
        pw, ph = max(1, int(round((box[2] - box[0]) * sx))), max(1, int(round((box[3] - box[1]) * sy)))
        _put_image(page, xref, _patch_pixels(big, box, (sx, sy), (pw, ph)), jpeg=False)
    return {**rec, "method": method, "from_dpi": round(dpi, 1), "to_dpi": round(dpi * sx, 1), "size_px": list(size),
            "patches": len(patches), "descreen": bool(cfg.get("descreen", True))}


__all__ = ["ASK_BELOW_DPI", "METHODS", "METHOD_LABELS", "TARGET_DPI", "config_for_page", "config_from_settings",
           "current_config", "model_available", "model_path", "page_dpi", "upscale_image", "upscale_page",
           "waifu2x_2x"]
