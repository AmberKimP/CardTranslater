"""0F 글꼴 단위(0F-C06)의 기본: 새로 그린 글자 영역은 ‘문단마다 글꼴 지정’, 예전 영역은 저장된 그대로."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QRectF

from app import service
from tests.test_qt import _no_modal_boxes, _project, qapp  # noqa: F401


def test_new_text_region_defaults_to_paragraph_fonts(qapp, tmp_path, _no_modal_boxes):
    from app.qt import ui_codes
    from app.qt.region_editor import RegionEditor, RegionItem

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    gdir = Path(g["dir"])
    (gdir / "regions.json").write_text(json.dumps({"regions": [
        {"name": "옛 본문", "kind": "text", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}, "style": {}}],
        "protect_rects": []}, ensure_ascii=False), encoding="utf-8")
    ed = RegionEditor(gdir, [Path(f["dir"]) for f in g["files"]])
    assert ui_codes.field_code(ed.f_font_mode) == "0F-C06"
    old = ed.items()[0]
    old.setSelected(True)
    assert ed.f_font_mode.currentData() == "cell"  # 예전 영역(값 없음)은 그대로 한 칸 같은 글꼴
    old.setSelected(False)
    pr = ed.scene.page_rect
    item = RegionItem(QRectF(pr.width() * 0.1, pr.height() * 0.6, pr.width() * 0.5, pr.height() * 0.2),
                      {"name": "", "kind": "text"})
    ed.scene.addItem(item)
    ed.scene.created_item.emit(item)
    item.setSelected(True)
    assert ed.f_font_mode.currentData() == "sentence"
    assert ed.save()
    saved = {r["name"]: r for r in json.loads((gdir / "regions.json").read_text(encoding="utf-8"))["regions"]}
    assert saved[item.name]["style"].get("font_mode") == "sentence"
    assert "font_mode" not in saved["옛 본문"].get("style", {})
    ed.close()
