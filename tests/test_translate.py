"""5단계 초벌 번역과 용어집 '원문 상태' 표시 (가짜 모델 응답, 실제 호출 없음)."""

from __future__ import annotations

import json
from pathlib import Path

from app import glossary, service, workspace
from app.extract_cc import ClaudeCodeClient
from app.translate import check, load_cache, save_cache, terms_in
from tests.test_extract import FakeRunner
from tests.test_glossary import _assess_reply, _pdf_and_regions

GL = [{"source": "炎", "ko": "불꽃", "variants": []}, {"source": "判定", "ko": "판정", "variants": []},
      {"source": "魔", "ko": "마족", "variants": []}, {"source": "生命の雫", "ko": "생명의 물방울", "variants": []}]


def _reply(items):
    return (0, json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.01,
                           "modelUsage": {"claude-sonnet-5-5": {}},
                           "structured_output": {"items": [{"id": str(i), "ko": k} for i, k in enumerate(items)]}}), "")


def _write_extract(fd: Path, page: int, text: str, uncertain=False, readings=None):
    d = fd / "extract" / "pages"
    d.mkdir(parents=True, exist_ok=True)
    reg = {"source": text, "uncertain": uncertain, "note": ""}
    if readings:
        reg["readings"] = readings
    (d / f"page-{page:03d}.json").write_text(json.dumps({"page": page, "model": "claude-sonnet-5-5",
                                                         "regions": {"이름": reg}}, ensure_ascii=False),
                                             encoding="utf-8")


def _project(tmp_path, texts, status="glossary_confirmed", terms=GL):
    pdf, regions = _pdf_and_regions(tmp_path)
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    workspace.add_files(info, [pdf], "카드", new_group=True, regions_from=regions)
    fd = workspace.file_dirs(info)[0]
    for i, t in enumerate(texts, start=1):
        _write_extract(fd, i, t)
    glossary.confirm(info, terms)
    workspace.set_status(info, status)
    return info, fd


def test_single_char_terms_only_match_whole_or_bracketed():
    assert [t["source"] for t in terms_in("悪魔の判定", GL)] == ["判定"]  # 悪魔의 魔는 용어가 아님
    assert "魔" in [t["source"] for t in terms_in("[魔]を持つ", GL)]
    assert check("[炎]の判定", "[불꽃]의 판정", GL) == ([], [])
    st, missing = check("[炎]の判定", "[화염]의 판정", GL)
    assert st == ["용어 불일치"] and missing == ["炎 → 불꽃"]
    assert check("[[coin]]を得る", "얻는다", [])[0] == ["아이콘 불일치"]


def test_translate_blocked_until_glossary_confirmed(tmp_path):
    info, _ = _project(tmp_path, ["[炎]の判定", "生命の雫"], status="glossary_review")
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=FakeRunner([])))
    assert r.state == "blocked" and "용어집" in r.reason


def test_translate_uses_glossary_retries_mismatch_and_resumes(tmp_path):
    info, fd = _project(tmp_path, ["[炎]の判定", "生命の雫"])
    run = FakeRunner([
        _reply(["[화염]의 판정"]),        # 1차: 용어 어김
        _reply(["[불꽃]의 판정"]),        # 다시 요청 -> 고침
    ])
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and r.from_glossary == 1 and r.translated == 1 and not r.term_mismatch
    assert "Previous attempt broke" in run.inputs[1] and "炎 → 불꽃" in run.inputs[1]
    assert '"炎": "불꽃"' in run.inputs[0]  # 그 묶음에 나오는 용어를 함께 줌
    cache = load_cache(info.dir)
    assert cache["生命の雫"]["ko"] == "생명의 물방울" and cache["生命の雫"]["by"] == "glossary"
    assert cache["[炎]の判定"]["ko"] == "[불꽃]의 판정" and cache["[炎]の判定"]["retried"]
    assert workspace.load_project_info(info.dir).status == "translated"

    # 다시 돌리면 아무것도 다시 번역하지 않는다
    run2 = FakeRunner([])
    r2 = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run2))
    assert r2.cached == 2 and run2.calls == []

    # 용어집에서 炎의 번역이 바뀌면 그 용어가 든 칸만 다시
    glossary.confirm(info, [dict(t, ko="화염") if t["source"] == "炎" else t for t in GL])
    run3 = FakeRunner([_reply(["[화염]의 판정"])])
    r3 = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run3))
    assert r3.translated == 1 and r3.cached == 1


def test_translate_pause_keeps_finished_batches(tmp_path, monkeypatch):
    monkeypatch.setattr("app.translate.BATCH_CELLS", 1)
    info, _ = _project(tmp_path, ["[炎]の判定", "判定する"])
    limit = (1, json.dumps({"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429,
                            "result": "You've hit your 5-hour limit · resets 3pm"}), "")
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=FakeRunner(
        [_reply(["[불꽃]의 판정"]), limit])))
    assert r.state == "paused" and r.retry_after
    run = FakeRunner([_reply(["판정한다"])])
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and len(run.calls) == 1


def test_excel_shows_draft_terms_and_checks_human_edits(tmp_path):
    from openpyxl import load_workbook

    from app.excel_io import import_translation
    from app.project import load_project

    info, fd = _project(tmp_path, ["[炎]の判定", "生命の雫"])
    service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=FakeRunner(
        [_reply(["[불꽃]의 판정"])])))
    [x] = service.export_project_excel(info.dir)
    wb = load_workbook(x)
    ws = wb["카드"]  # 게임 검수 엑셀: 그룹마다 시트
    head = [c.value for c in ws[1]]
    row = [c.value for c in ws[2]]
    assert row[head.index("초벌 번역")] == "[불꽃]의 판정" and row[head.index("번역")] == "[불꽃]의 판정"
    assert row[head.index("사용한 용어")] == "判定 → 판정, 炎 → 불꽃"
    ws.cell(2, head.index("번역") + 1).value = "[화염]의 판정"  # 사람이 용어를 어기게 고침
    wb.save(x)
    res = import_translation(load_project(fd), x)
    assert any("용어 불일치" in i and "炎 → 불꽃" in i for i in res.issues)


def test_glossary_review_marks_terms_only_from_unresolved_cells(tmp_path):
    from openpyxl import load_workbook

    pdf, regions = _pdf_and_regions(tmp_path)
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    workspace.add_files(info, [pdf], "카드", new_group=True, regions_from=regions)
    fd = workspace.file_dirs(info)[0]
    _write_extract(fd, 1, "盗賊フェレット", uncertain=True,
                   readings=[{"model": "a", "source": "盗賊フェレット"}, {"model": "b", "source": "盗賊フェレット"}])
    _write_extract(fd, 2, "[炎]の判定")
    terms_reply = (0, json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0,
                                  "modelUsage": {}, "structured_output": {"terms": [
                                      {"term": "盗賊フェレット", "category": "카드 이름", "suggested_ko": "도적 페럿",
                                       "reason": ""},
                                      {"term": "判定", "category": "행동", "suggested_ko": "판정", "reason": ""}]}}), "")
    r = service.finish_extraction(info.dir, accept_issues=True,
                                  client=ClaudeCodeClient(exe="claude", runner=FakeRunner([terms_reply, _assess_reply()])))
    ws = load_workbook(r.review_xlsx)["용어집"]
    head = [c.value for c in ws[1]]
    col = head.index("원문 상태")
    rows = {ws.cell(i, 1).value: ws.cell(i, col + 1).value for i in range(2, ws.max_row + 1) if ws.cell(i, 1).value}
    assert rows["盗賊フェレット"] == "결론 못 냄" and rows["判定"] == "확실" and rows["炎"] == "확실"
    note = ws.cell([ws.cell(i, 1).value for i in range(1, ws.max_row + 1)].index("盗賊フェレット") + 1, 1).comment
    assert "틀렸을 수 있습니다" in note.text


def test_korean_inflection_counts_as_using_the_term():
    from app.translate import ko_term_used

    assert ko_term_used("버리기", "이 카드를 버린다.")
    assert ko_term_used("버리기", "카드를 버려야 한다")
    assert ko_term_used("회복하다", "HP를 2 회복한다")
    assert ko_term_used("판정", "모든 판정에")
    assert not ko_term_used("버리기", "이 카드를 파기한다")
    assert not ko_term_used("불꽃", "[화염] 카드")
    gl = [{"source": "破棄", "ko": "버리기", "variants": []}]
    assert check("このカードを破棄する", "이 카드를 버린다", gl) == ([], [])


def test_terms_in_skips_term_covered_by_longer_term():
    from app.translate import terms_in

    gl = [{"source": "トラップ", "ko": "함정", "category": "분류어·태그"},
          {"source": "ガストラップドア", "ko": "가스 트랩도어", "category": "카드 이름"},
          {"source": "判定", "ko": "판정", "category": "기타"},
          {"source": "すべての判定にボーナスがもらえる", "ko": "모든 판정에 보너스를 받는다", "category": "문구"}]
    assert [t["source"] for t in terms_in("ガストラップドア", gl)] == ["ガストラップドア"]
    assert {t["source"] for t in terms_in("最悪のトラップだ", gl)} == {"トラップ"}
    # 문구는 검사하지 않으므로 그 안의 용어(判定)는 그대로 검사 대상
    assert {t["source"] for t in terms_in("すべての判定にボーナスがもらえる", gl)} == {
        "判定", "すべての判定にボーナスがもらえる"}


def test_leftover_japanese_is_flagged_and_retranslated_once(tmp_path):
    assert check("一挙手一投足が", "一挙手一投足이", [])[0] == ["원문 글자 남음"]
    assert check("[[coin]]を得る", "[[coin]]을 얻는다", [])[0] == []
    info, _ = _project(tmp_path, ["一挙手一投足が引き金"])
    run = FakeRunner([_reply(["一挙手一投足이 방아쇠"]), _reply(["일거수일투족이 방아쇠"])])
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and not r.leftover
    assert "translate every Japanese word" in run.inputs[1]
    assert load_cache(info.dir)["一挙手一投足が引き金"]["ko"] == "일거수일투족이 방아쇠"

    # 예전 캐시에 일본어가 남아 있으면 한 번만 다시 번역한다
    cache = load_cache(info.dir)
    cache["一挙手一投足が引き金"].update(ko="一挙手이 방아쇠", status=[])
    cache["一挙手一投足が引き金"].pop("retried_leftover", None)

    save_cache(info.dir, cache)
    run2 = FakeRunner([_reply(["일거수일투족이 방아쇠"])])
    r2 = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run2))
    assert r2.translated == 1 and len(run2.calls) == 1


def test_keep_brackets_restores_corner_brackets():
    from app.translate import SYSTEM_PROMPT, keep_brackets

    src = "プレイ時効果\n「5+生活[[house]]タグ+商売[[coin_bag]]タグ」の\n[[coin]]を得る"
    ko = "플레이 시 효과\n“5+생활[[house]]태그+상업[[coin_bag]]태그”의\n[[coin]]을 얻는다"
    assert keep_brackets(src, ko) == ko.replace("“", "「").replace("”", "」")
    assert keep_brackets("『本』を読む", "‘책’을 읽는다") == "『책』을 읽는다"
    # 원문에 괄호가 없으면 따옴표는 그대로, 이미 「」면 그대로, 수가 안 맞으면 건드리지 않는다
    assert keep_brackets("彼は言った", "“좋아”라고 했다") == "“좋아”라고 했다"
    assert keep_brackets("「A」", "「가」") == "「가」"
    assert keep_brackets("「A」「B」", "“가와 나”") == "“가와 나”"
    assert "「」" in SYSTEM_PROMPT and "become Korean" not in SYSTEM_PROMPT


def test_brackets_that_are_not_in_the_source_are_dropped():
    from app.translate import _judge_new, drop_added_brackets

    gl = [{"source": "炎の塔", "ko": "불꽃 탑"}, {"source": "炎", "ko": "불꽃"}, {"source": "札", "ko": "패"},
          {"source": "裏返す", "ko": "뒤집다"}]

    def drop(src, ko):
        return drop_added_brackets(src, ko, gl)

    # 원문에 괄호가 없으면 모두 뗀다. 아이콘 [[ ]]은 붙어 있어도 그대로
    assert drop("札を[[coin]]裏返す", "[패]를[[coin]][뒤집다]") == "패를[[coin]]뒤집다"
    assert drop("札[[coin]]", "[패 [[coin]]]") == "패 [[coin]]"
    # 원문에 있는 괄호는 그 말의 번역만 남긴다 (전각 괄호·서식 태그·순서가 달라도)
    assert drop("［炎］の札を裏返す", "[패]를 [불꽃]으로 [뒤집다]") == "패를 [불꽃]으로 뒤집다"
    assert drop("【<b>炎</b>】札", "[패] [<b>불꽃</b>]") == "패 [<b>불꽃</b>]"
    assert drop("［炎］と炎の塔", "[불꽃 탑]과 [불꽃]") == "불꽃 탑과 [불꽃]"
    assert drop("［大きな炎］の札", "[패]의 [큰 불꽃]") == "패의 [큰 불꽃]"
    # 수가 맞으면 그대로, 남길 것을 찾지 못하면 건드리지 않는다
    assert drop("［炎］の札", "[화염]의 패") == "[화염]의 패"
    assert drop("［水］の札", "[물]의 [패]") == "[물]의 [패]"
    assert _judge_new("札", "[패]", gl, None)["ko"] == "패"
    # 아이콘으로 시작하는 괄호, 이름 모르는 아이콘, 전각 괄호
    assert drop("[[[coin]]炎]", "[불꽃 [[coin]]]") == "[불꽃 [[coin]]]"
    assert drop("[[?]]札", "[[[?]] 패]") == "[[?]] 패"
    assert drop("札", "［패］") == "패"
    # 확정 번역에 본래 괄호가 있으면 떼지 않는다
    assert drop_added_brackets("札を引く", "[패]를 뽑는다", [{"source": "札を", "ko": "[패]"}]) == "[패]를 뽑는다"


def test_saved_translation_loses_added_brackets_without_asking_again(tmp_path, monkeypatch):
    """저장된 번역은 모델을 부르지 않고 고치고, 결과 보기에서 고친 칸과 검수 엑셀도 새 번역을 따른다."""
    from openpyxl import load_workbook

    from app import card_edits

    info, fd = _project(tmp_path, ["金貨を得る", "金貨を失う"], terms=JOSA_GL)
    save_cache(info.dir, {s: {"ko": ko, "status": [], "by": "local:x", "terms_used": {"金貨": "금화"}}
                          for s, ko in (("金貨を得る", "[금화]를 얻는다"), ("金貨を失う", "[금화]를 잃는다"))})
    [x] = service.export_project_excel(info.dir)
    wb = load_workbook(x)  # 번역은 그대로 두고 메모만 적은 행도 새 번역을 따라야 한다
    for i in (2, 3):
        wb["카드"].cell(i, [c.value for c in wb["카드"][1]].index("메모") + 1).value = "확인함"
    wb.save(x)
    card_edits.set_text(fd, 1, "이름", "금화를 챙긴다", "[금화]를 얻는다", [1])
    run = FakeRunner([])
    with monkeypatch.context() as m:  # 엑셀이 열려 있으면 이번에는 두고 다음 실행에 바로잡는다
        m.setattr("app.service._translate_erase._can_write", lambda p: False)
        r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
        assert r.clean_waiting == 2 and "엑셀을 닫고" in r.excel_note
        assert not r.cleaned and load_cache(info.dir)["金貨を失う"]["ko"] == "[금화]를 잃는다"
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and run.calls == [] and (r.cached, len(r.cleaned)) == (2, 2)
    assert load_cache(info.dir)["金貨を失う"]["ko"] == "금화를 잃는다"
    e = card_edits.edit_for(card_edits.load(fd), 1, "이름", "금화를 얻는다")
    assert (e["ko"], e["paragraph_breaks"]) == ("금화를 챙긴다", [1])
    ws = load_workbook(x)["카드"]
    col = [c.value for c in ws[1]].index("번역") + 1
    assert [ws.cell(i, col).value for i in (2, 3)] == ["금화를 챙긴다", "금화를 잃는다"]


def test_doubled_particles_are_resolved_in_new_and_saved_translations(tmp_path):
    """‘을/를’: 새 번역도 저장된 번역도 하나로 고른다. 앞 아이콘의 뜻을 모르면 받침 없는 쪽으로 고르고, 뜻을 적으면 다시 맞춘다."""
    from app.translate import _judge_new, ko_term_used, save_cache

    card, coin = "[[card]]を得る", "[[coin]]を得る"
    terms = [*JOSA_GL, {"source": "を得る", "ko": "을/를 얻는다", "variants": [], "category": "동작"}]
    info, _fd = _project(tmp_path, [card, coin], terms=terms)
    _icon_dictionary(info, card="カード２枚", coin="")
    save_cache(info.dir, {s: {"ko": s.replace("を得る", "을/를 얻는다"), "status": [], "by": "local:x",
                              "terms_used": {"を得る": "을/를 얻는다"}} for s in (card, coin)})
    run = FakeRunner([])
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and run.calls == []
    cache = load_cache(info.dir)
    assert [cache[s]["ko"] for s in (card, coin)] == ["[[card]]을 얻는다", "[[coin]]를 얻는다"]
    assert cache[card]["status"] == ["조사 보정"]
    assert cache[card]["josa_fixed"] == ["[[card]]을/를 → [[card]]을"]
    assert cache[coin]["status"] == ["조사 보정"] and r.josa_wrong == []
    assert r.josa_fixed == list(r.cleaned) == [card, coin]
    _icon_dictionary(info, card="カード２枚", coin="코인")  # 아이콘 뜻을 적으면 다음 번역 때 다시 맞춘다
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert run.calls == [] and load_cache(info.dir)[coin]["ko"] == "[[coin]]을 얻는다"
    assert r.josa_fixed == [coin] and load_cache(info.dir)[coin]["status"] == ["조사 보정"]
    assert not ko_term_used("을/를 얻는다", "금화를 잃는다")
    new = _judge_new("金貨を得る", "금화을/를 얻는다", terms, {})  # ‘용어 불일치’로 다시 묻지 않는다
    assert (new["ko"], new["status"]) == ("금화를 얻는다", ["조사 보정"])


def test_workbook_that_was_open_is_rebuilt_on_the_next_run(tmp_path, monkeypatch):
    """번역 도중 엑셀이 열려 다시 만들지 못했으면, 다음 실행은 새 번역이 없어도 엑셀을 다시 만든다."""
    from openpyxl import load_workbook

    from app.service import _translate_erase as te

    info, _fd = _project(tmp_path, ["金貨を得る"], terms=JOSA_GL)
    [x] = service.export_project_excel(info.dir)
    run = FakeRunner([_reply(["금화를 얻는다"])])

    def locked(*_a, **_k):
        raise PermissionError("열려 있음")

    with monkeypatch.context() as m:
        m.setattr("app.excel_io.export_game", locked)
        r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
        assert r.translated == 1 and "다시 만들지 못했습니다" in r.excel_note and te._excel_pending(info.dir).exists()
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.translated == 0 and len(run.calls) == 1 and not r.excel_note
    ws = load_workbook(x)["카드"]
    assert ws.cell(2, [c.value for c in ws[1]].index("번역") + 1).value == "금화를 얻는다"
    assert not te._excel_pending(info.dir).exists()
    before = x.stat().st_mtime_ns
    service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert x.stat().st_mtime_ns == before  # 할 일이 없으면 다시 만들지 않는다


def test_edit_of_a_tag_cell_follows_the_cleaned_labels(tmp_path, monkeypatch):
    from app import card_edits

    store = {}
    monkeypatch.setattr(workspace, "file_settings", lambda fd: store)
    monkeypatch.setattr(workspace, "write_file_settings", lambda fd, data: None)
    card_edits.set_text(tmp_path, 1, "태그", ["불", "숲"], ["[불꽃]", "나무"])
    card_edits.set_text(tmp_path, 2, "본문", "다른 글", "[불꽃]")  # 번역은 같지만 원문에 괄호가 있어 바뀌지 않은 칸
    sources = {1: ["炎", "木"], 2: "［炎］"}
    assert card_edits.rebase(tmp_path, {"炎": ("[불꽃]", "불꽃")}, lambda p, _r: sources[p]) == 1
    edits = card_edits.load(tmp_path)
    assert card_edits.edit_for(edits, 1, "태그", ["불꽃", "나무"])["ko"] == ["불", "숲"]
    assert card_edits.edit_for(edits, 2, "본문", "[불꽃]")["ko"] == "다른 글"


def test_translate_batches_run_concurrently_and_pause_keeps_sent_batches(tmp_path, monkeypatch):
    """묶음 여러 개를 동시에 보내고, 한도에 걸리면 이미 보낸 묶음은 받아 저장한 뒤 멈춘다."""
    import threading
    import time as _t

    monkeypatch.setattr("app.translate.BATCH_CELLS", 1)
    monkeypatch.setenv("CARDTRANSLATER_EXTRACT_WORKERS", "3")
    from tests.test_service import make_project

    texts = ["一", "二", "三", "四", "五", "六"]
    src = make_project(tmp_path / "src", pages=len(texts))
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    workspace.add_files(info, [src / "source" / "cards.pdf"], "카드", new_group=True, regions_from=src / "regions.json")
    fd = workspace.file_dirs(info)[0]
    for i, t in enumerate(texts, start=1):
        _write_extract(fd, i, t)
    glossary.confirm(info, [])
    workspace.set_status(info, "glossary_confirmed")
    lock, state = threading.Lock(), {"now": 0, "peak": 0}
    limit = json.dumps({"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429,
                        "result": "rate limit"})

    def runner(args, cwd, timeout, input_text=None):
        src = json.loads(input_text.split("Items (JSON lines):\n")[1].splitlines()[0])["source"]
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        try:
            if src == "二":
                return 0, limit, ""  # 한도: 바로
            _t.sleep(0.3)
            return _reply([f"번역{src}"])
        finally:
            with lock:
                state["now"] -= 1

    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=runner))
    assert r.state == "paused"
    cache = load_cache(info.dir)
    assert set(cache) == {"一", "三"} and cache["三"]["ko"] == "번역三"  # 함께 보낸 1·3번은 저장, 그 뒤로는 보내지 않음
    assert state["peak"] >= 2


def _reply_ids(pairs):
    return (0, json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.01,
                           "modelUsage": {"claude-sonnet-5-5": {}},
                           "structured_output": {"items": [{"id": i, "ko": k} for i, k in pairs]}}), "")


def test_retry_with_bad_id_keeps_first_translation(tmp_path):
    """다시 물은 답의 id가 범위 밖·숫자 아님이어도 첫 번역(이미 돈을 낸 결과)은 캐시에 남는다."""
    info, _ = _project(tmp_path, ["[炎]の判定", "魔の判定"])
    run = FakeRunner([
        _reply(["[화염]의 판정", "마족의 판정"]),                    # 1차: 첫 칸 용어 어김
        _reply_ids([("5", "[불꽃]의 판정"), ("x", "?"), ("²", "?"), (None, "?"), ("0", None),
                    ("0", "[불꽃]의 판정")]),  # 다시 요청: 이상한 id·빈 ko 섞임
    ])
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and r.translated == 2
    cache = load_cache(info.dir)
    assert cache["[炎]の判定"]["ko"] == "[불꽃]의 판정"  # 맞는 id의 답은 쓴다
    assert cache["魔の判定"]["ko"] == "마족의 판정"


JOSA_GL = [{"source": "金貨", "ko": "금화", "variants": []}, {"source": "体力", "ko": "체력", "variants": []}]


def _icon_dictionary(info, **meanings):
    from app import icons

    icons.save_dictionary(info, {"game": info.game, "icons": {k: {"file": f"{k}.png", "meaning": m}
                                                              for k, m in meanings.items()}})


def test_wrong_particle_is_fixed_without_asking_again_and_stays_marked(tmp_path):
    """새 번역의 틀린 조사: 모델을 다시 부르지 않고 고치고 ‘조사 보정’을 남긴다 (다시 실행해도 남음)."""
    from openpyxl import load_workbook

    from app.excel_io import import_translation
    from app.project import load_project

    info, fd = _project(tmp_path, ["金貨を得る", "[[heart]]を失う"], terms=JOSA_GL)
    _icon_dictionary(info, heart="体力")
    run = FakeRunner([_reply(["금화을 얻는다", "[[heart]]를 잃는다"])])
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and len(run.calls) == 1
    assert sorted(r.josa_fixed) == sorted(["金貨を得る", "[[heart]]を失う"]) and r.josa_wrong == []
    cache = load_cache(info.dir)
    assert cache["金貨を得る"]["ko"] == "금화를 얻는다" and cache["金貨を得る"]["status"] == ["조사 보정"]
    assert cache["金貨を得る"]["josa_fixed"] == ["금화을 → 금화를"]
    assert cache["[[heart]]を失う"]["ko"] == "[[heart]]을 잃는다"

    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=FakeRunner([])))
    assert r.cached == 2 and r.josa_fixed == []  # 이번에 고친 것은 없음
    assert load_cache(info.dir)["金貨を得る"]["status"] == ["조사 보정"]

    row = next(x for x in service.review_rows(info.dir)["rows"] if x["page"] == 1)
    assert row["status"] == ["조사 보정"] and row["level"] == "ok" and row["josa_fixed"] == ["금화을 → 금화를"]
    chk = service.check_review_text(fd, 1, "이름", "금화을 얻는다")  # 사람이 틀리게 고침: 보정 표시는 사라지고 확인
    assert chk["status"] == ["조사 확인"] and chk["level"] == "look" and chk["josa"] == ["금화을 → 금화를"]

    # 검수 엑셀: 보정은 연두, 사람이 쓴 번역은 그대로 두고 알리기만
    [x] = service.export_project_excel(info.dir)
    wb = load_workbook(x)
    ws = wb["카드"]
    head = [c.value for c in ws[1]]
    st = ws.cell(2, head.index("상태") + 1)
    assert st.value == "조사 보정" and st.fill.fgColor.rgb.endswith("D9EAD3")
    key = ws.cell(2, head.index("key") + 1).value
    ws.cell(2, head.index("번역") + 1).value = "금화을 챙긴다"
    wb.save(x)
    res = import_translation(load_project(fd), x)
    assert f"조사 확인(기록만): {key}: 금화을 → 금화를" in res.issues
    assert res.cards[1]["이름"]["ko"] == "금화을 챙긴다"


def test_old_cache_particles_are_flagged_not_fixed(tmp_path):
    from openpyxl import load_workbook


    info, _fd = _project(tmp_path, ["金貨を得る"], terms=JOSA_GL)
    save_cache(info.dir, {"金貨を得る": {"ko": "금화을 얻는다", "status": [], "by": "m", "terms_used": {"金貨": "금화"}}})
    run = FakeRunner([])
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and run.calls == [] and r.josa_wrong == ["金貨を得る"] and r.josa_fixed == []
    e = load_cache(info.dir)["金貨を得る"]
    assert e["ko"] == "금화을 얻는다" and e["status"] == ["조사 확인"]
    [x] = service.export_project_excel(info.dir)
    ws = load_workbook(x)["카드"]
    st = ws.cell(2, [c.value for c in ws[1]].index("상태") + 1)
    assert st.value == "조사 확인" and st.fill.fgColor.rgb.endswith("FFE066")


def test_term_mismatch_still_asks_again_and_the_new_answer_is_fixed_too(tmp_path):
    info, _ = _project(tmp_path, ["金貨を得る"], terms=JOSA_GL)
    run = FakeRunner([_reply(["골드를 얻는다"]), _reply(["금화을 얻는다"])])
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    e = load_cache(info.dir)["金貨を得る"]
    assert len(run.calls) == 2 and not r.term_mismatch
    assert e["ko"] == "금화를 얻는다" and e["retried"] and e["status"] == ["조사 보정"]


def test_particle_statuses_do_not_stop_korean_text():
    from app.runlog import COMPOSE_PROBLEMS

    assert not {"조사 확인", "조사 보정"} & set(COMPOSE_PROBLEMS)


def test_translated_counts_only_cells_answered_this_run(tmp_path):
    """다시 보낸 칸(예전 캐시에 있던 칸)을 모델이 빠뜨리면 ‘새로 번역’으로 세지 않는다."""
    info, _ = _project(tmp_path, ["一挙手一投足が引き金", "魔の判定"])
    run = FakeRunner([_reply(["一挙手一投足が 방아쇠", "마족의 판정"]), _reply([])])  # 1차: 첫 칸 일본어 남음
    service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    cache = load_cache(info.dir)
    assert cache["一挙手一投足が引き金"].get("retried_leftover") is not True  # 아직 다시 번역한 적 없음
    run2 = FakeRunner([_reply_ids([])])  # 다시 번역: 모델이 그 칸을 빠뜨림
    r2 = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run2))
    assert r2.translated == 0


def test_cancel_after_cleaning_keeps_the_hand_edit_and_the_rebuild_mark(tmp_path):
    """저장된 ‘을/를’을 고친 뒤 AI에 묻다가 취소해도, 결과 보기에서 고친 번역이 이어지고 검수 엑셀은 다음에 다시 만든다."""
    import pytest

    from app import card_edits
    from app.progress import Cancelled
    from app.service import _translate_erase as te

    info, fd = _project(tmp_path, ["金貨を得る", "体力を失う"], terms=JOSA_GL)
    cache = load_cache(info.dir)
    cache["金貨を得る"] = {"ko": "금화을/를 얻는다", "status": [], "terms_used": {"金貨": "금화"}, "by": "x"}
    save_cache(info.dir, cache)
    region = json.loads(next((fd / "extract").rglob("page-001.json")).read_text(encoding="utf-8"))["regions"]
    name = next(k for k, v in region.items() if v.get("source") == "金貨を得る")
    card_edits.set_text(fd, 1, name, "금화를 챙긴다", "금화을/를 얻는다")
    service.export_project_excel(info.dir)

    def cancelled(*_a, **_k):
        raise Cancelled()

    with pytest.raises(Cancelled):
        service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=cancelled))
    assert load_cache(info.dir)["金貨を得る"]["ko"] == "금화를 얻는다"
    assert card_edits.edit_for(card_edits.load(fd), 1, name, "금화를 얻는다")["ko"] == "금화를 챙긴다"
    assert te._excel_pending(info.dir).exists()


def test_whole_cell_term_with_a_doubled_particle_gets_one(tmp_path):
    terms = [{"source": "金貨を得る", "ko": "금화을/를 얻는다", "variants": []}]
    info, _fd = _project(tmp_path, ["金貨を得る"], terms=terms)
    service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=FakeRunner([])))
    assert load_cache(info.dir)["金貨を得る"]["ko"] == "금화를 얻는다"
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=FakeRunner([])))
    assert r.from_glossary == 0 and r.cached == 1
    # 예전 버전이 저장해 둔 것도 다시 번역을 누르면 고쳐진다
    cache = load_cache(info.dir)
    cache["金貨を得る"]["ko"] = "금화을/를 얻는다"
    save_cache(info.dir, cache)
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=FakeRunner([])))
    assert load_cache(info.dir)["金貨を得る"]["ko"] == "금화를 얻는다" and "金貨を得る" in r.cleaned


def test_phrase_cell_with_another_term_inside_is_filled_once(tmp_path):
    """칸 전체가 ‘문구’이고 안에 다른 용어가 들었어도 다음 번역에서는 저장된 것을 쓴다. 용어집이 바뀌면 다시 채운다."""
    phrase = "金貨を得る"
    terms = [{"source": phrase, "ko": "금화를 얻는다", "variants": [], "category": "문구"},
             {"source": "金貨", "ko": "금화", "variants": []}]
    info, _fd = _project(tmp_path, [phrase], terms=terms)

    def translate():
        run = FakeRunner([])
        r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
        assert r.state == "done" and run.calls == []
        return r.from_glossary, r.cached

    assert translate() == (1, 0)
    assert translate() == (0, 1)
    glossary.confirm(info, [{**terms[0], "ko": "금화를 받는다"}, terms[1]])
    assert translate() == (1, 0) and load_cache(info.dir)[phrase]["ko"] == "금화를 받는다"
    assert translate() == (0, 1)


def test_whole_cell_term_with_japanese_left_is_reported(tmp_path):
    """용어집 번역에 일본어가 섞였으면 모델을 부르지 않고 알린다. 예전 버전이 표시 없이 저장한 것은 엑셀도 다시 만든다."""
    import openpyxl

    name = "ケット・シー"
    info, _fd = _project(tmp_path, [name], terms=[{"source": name, "ko": "케ット 시", "variants": []}])

    def translate():
        run = FakeRunner([])
        r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
        assert r.state == "done" and run.calls == []
        return r

    def marked():
        wb = openpyxl.load_workbook(info.game_dir / "번역_검수.xlsx")
        return any(c.value == "원문 글자 남음" for ws in wb for row in ws.iter_rows() for c in row)

    r = translate()
    assert r.leftover == [name] and load_cache(info.dir)[name]["status"] == ["원문 글자 남음"]
    cache = load_cache(info.dir)
    cache[name]["status"] = []  # 1.61.0까지 저장된 모양
    save_cache(info.dir, cache)
    service.export_project_excel(info.dir, force=True)
    assert not marked()
    r = translate()
    assert r.leftover == [name] and r.restated == 1 and marked()
    assert translate().restated == 0

    glossary.confirm(info, [{"source": name, "ko": "케트 시", "variants": []}])  # 용어집에서 고치면 사라진다
    assert translate().leftover == [] and load_cache(info.dir)[name]["ko"] == "케트 시" and not marked()
