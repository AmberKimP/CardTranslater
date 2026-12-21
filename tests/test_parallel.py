"""글자 지우기·⑥ 한글 넣기 쪽 나눠 동시 처리: 결과가 한 프로세스와 같고, 작업 프로세스를 못 띄우면 한 프로세스로 한다."""

from __future__ import annotations

import json

import pymupdf
import pytest

from app import parallel, service


def test_worker_count_and_split(monkeypatch):
    monkeypatch.delenv(parallel.ENV, raising=False)
    assert parallel.worker_count(3) == 1  # 쪽이 적으면 나누지 않는다
    monkeypatch.setattr("os.cpu_count", lambda: 12)
    monkeypatch.setattr(parallel, "_memory_cap", lambda: 99)
    assert parallel.worker_count(20) == parallel.MAX_WORKERS
    monkeypatch.setattr(parallel, "_memory_cap", lambda: 2)  # 메모리가 적으면 줄인다
    assert parallel.worker_count(20) == 2
    monkeypatch.setattr(parallel, "_memory_cap", lambda: 99)
    assert parallel.worker_count(6) == 3  # 쪽 수의 절반까지
    monkeypatch.setattr("os.cpu_count", lambda: 2)
    assert parallel.worker_count(50) == 1  # 코어가 적으면 화면이 쓸 몫을 남긴다
    assert parallel.worker_count(50, requested=3) == 3 and parallel.worker_count(2, requested=8) == 2
    monkeypatch.setenv(parallel.ENV, "1")
    assert parallel.worker_count(50) == 1
    assert parallel.split([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4, 5]]
    assert parallel.split([1, 2], 4) == [[1], [2]]  # 빈 묶음 없이


def _pixels(pdf):
    with pymupdf.open(pdf) as d:
        return [p.get_pixmap(dpi=72).samples for p in d]


def test_parallel_erase_and_compose_match_single_process(tmp_path):
    """실제로 프로세스 2개를 띄워 지우고 넣은 결과가 한 프로세스 결과와 픽셀까지 같다 (쪽 순서·메타 번호 포함)."""
    from tests.test_qt import _translated_project

    info, fd = _translated_project(tmp_path)
    r1 = service.erase(fd, "1-2", test=True, out_root=tmp_path / "e1", workers=1)
    r2 = service.erase(fd, "1-2", test=True, out_root=tmp_path / "e2", workers=2)
    assert r1.ok and r2.ok
    assert _pixels(r1.output_dir / "erased.pdf") == _pixels(r2.output_dir / "erased.pdf")
    for pno in (1, 2):
        m1 = json.loads((r1.output_dir / "meta" / f"page-{pno:03d}.json").read_text(encoding="utf-8"))
        m2 = json.loads((r2.output_dir / "meta" / f"page-{pno:03d}.json").read_text(encoding="utf-8"))
        assert m2["output_page_index"] == m1["output_page_index"] == pno - 1
        assert m2["output_pdf"] == "erased.pdf" and m2["background_image"]["stream_untouched"]
    assert not list(r2.output_dir.glob(".part-*"))
    assert sorted(p.name for p in (r1.output_dir / "compare").glob("*.png")) == \
        sorted(p.name for p in (r2.output_dir / "compare").glob("*.png"))

    from app.typeset_compose import run_compose

    service.erase_project(info.dir)  # 한글 넣기는 지운 결과(cleared/)가 있어야 한다
    cards = service._review._translation_cards(fd)
    d1, _ = run_compose(fd, fd / "cleared", None, tmp_path / "c1", cards=cards, workers=1)
    d2, _ = run_compose(fd, fd / "cleared", None, tmp_path / "c2", cards=cards, workers=2)
    assert _pixels(d1 / "composed.pdf") == _pixels(d2 / "composed.pdf")
    rep1 = json.loads((d1 / "report.json").read_text(encoding="utf-8"))
    rep2 = json.loads((d2 / "report.json").read_text(encoding="utf-8"))
    assert [p["regions"] for p in rep1["pages_detail"]] == [p["regions"] for p in rep2["pages_detail"]]
    assert rep1["status_summary"] == rep2["status_summary"] and not list(d2.glob(".part-*"))


def test_falls_back_to_single_process_when_workers_fail(tmp_path, monkeypatch):
    """작업 프로세스를 띄우지 못하면(WorkersFailed) 멈추지 않고 한 프로세스로 끝낸다."""
    from tests.test_qt import _translated_project

    info, fd = _translated_project(tmp_path)

    def broken(*_a, **_k):
        raise parallel.WorkersFailed("못 띄움")
    monkeypatch.setattr(parallel, "run_parts", broken)
    r = service.erase(fd, "1-2", test=True, out_root=tmp_path / "e", workers=2)
    assert r.ok and len(_pixels(r.output_dir / "erased.pdf")) == 2


def test_cancel_stops_parallel_erase(tmp_path):
    """취소하면 남은 묶음을 시작하지 않고 Cancelled. 프로젝트의 cleared/는 바뀌지 않는다."""
    from tests.test_qt import _translated_project

    _info, fd = _translated_project(tmp_path)
    tok = service.CancelToken()
    tok.cancel()
    with pytest.raises(service.Cancelled):
        service.erase(fd, "1-2", workers=2, cancel=tok)
    assert not (fd / "cleared").exists() and not list(fd.glob(".cleared-*"))  # 작업 폴더도 치운다


# ---------------------------------------------------------------- 작업 프로세스 안 함수 (spawn이 이 모듈을 읽어 부른다)
def _busy_until_cancel(part, _k):
    """진행 알림을 아주 많이 보내고(파이프를 채움), 취소될 때까지 쪽을 도는 척."""
    import time

    tick = parallel.tick_progress()
    cancel = parallel.worker_cancel()
    for _ in range(5000):
        tick(type("E", (), {"stage": "erase"})())
    for _ in range(600):
        cancel.check()
        time.sleep(0.05)
    return part


def _die_after_work(part, k):
    import os

    parallel.tick_progress()(type("E", (), {"stage": "erase"})())
    if k == 1:
        os._exit(3)  # 일하던 중에 죽음 (MuPDF 오류·메모리 부족 흉내)
    return part


def _die_at_start(part, _k):
    import os

    os._exit(3)


def test_cancel_returns_quickly_even_with_full_progress_pipe():
    """취소하면 작업 프로세스도 다음 쪽에서 멈추고, 알림 파이프가 가득 차도 멈춰 서지 않는다."""
    import threading
    import time

    tok = service.CancelToken()
    threading.Timer(3.0, tok.cancel).start()
    t0 = time.perf_counter()
    with pytest.raises(service.Cancelled):
        parallel.run_parts(_busy_until_cancel, [[1], [2]], [(), ()], 2, None, tok)
    assert time.perf_counter() - t0 < 20  # 묶음을 끝까지(30초) 기다리지 않는다


def test_worker_crash_during_work_is_an_error_not_a_fallback():
    with pytest.raises(parallel.WorkerCrashed):
        parallel.run_parts(_die_after_work, [[1], [2]], [(), ()], 2)


def test_workers_that_cannot_start_raise_workers_failed():
    with pytest.raises(parallel.WorkersFailed):
        parallel.run_parts(_die_at_start, [[1], [2]], [(), ()], 2)


def test_merge_mismatch_falls_back_to_single_process(tmp_path, monkeypatch):
    from tests.test_qt import _translated_project

    _info, fd = _translated_project(tmp_path)

    def bad_merge(*_a, **_k):
        raise parallel.MergeMismatch("다르게 그려짐")
    monkeypatch.setattr(parallel, "merge_parts", bad_merge)
    r = service.erase(fd, "1-2", test=True, out_root=tmp_path / "e", workers=2)
    assert r.ok and len(_pixels(r.output_dir / "erased.pdf")) == 2 and not list(r.output_dir.glob(".part-*"))


# ---------------------------------------------------------------- 동시 수·묶음·메모리·취소 (프로세스를 거의 안 띄우는 것들)
def _fake_psutil(monkeypatch, available_bytes=None, error=None):
    """psutil.virtual_memory().available을 정해 둔 가짜 psutil을 끼워 넣는다."""
    import sys
    import types

    mod = types.ModuleType("psutil")

    def virtual_memory():
        if error:
            raise error
        return types.SimpleNamespace(available=available_bytes)

    mod.virtual_memory = virtual_memory
    monkeypatch.setitem(sys.modules, "psutil", mod)


def test_memory_cap_counts_500mb_per_worker_and_never_below_one(monkeypatch):
    """남은 메모리 ÷ 500MB가 동시 수 상한. 메모리가 아주 적어도 1개는 돌린다."""
    _fake_psutil(monkeypatch, available_bytes=2_100_000_000)
    assert parallel._memory_cap() == 4
    _fake_psutil(monkeypatch, available_bytes=1_000_000_000)
    assert parallel._memory_cap() == 2
    _fake_psutil(monkeypatch, available_bytes=10_000_000)
    assert parallel._memory_cap() == 1


def test_memory_cap_falls_back_to_max_workers_when_psutil_fails(monkeypatch):
    """psutil이 없거나 오류를 내면 메모리 제한 없이 MAX_WORKERS로 본다 (동시 처리를 막지 않는다)."""
    import sys

    _fake_psutil(monkeypatch, error=OSError("읽을 수 없음"))
    assert parallel._memory_cap() == parallel.MAX_WORKERS
    monkeypatch.setitem(sys.modules, "psutil", None)  # import psutil -> ImportError
    assert parallel._memory_cap() == parallel.MAX_WORKERS


def test_worker_count_uses_psutil_memory_through_real_cap(monkeypatch):
    """worker_count가 _memory_cap(psutil)을 실제로 거쳐 줄어든다: 코어·쪽이 넉넉해도 메모리가 1GB면 2."""
    monkeypatch.delenv(parallel.ENV, raising=False)
    monkeypatch.setattr("os.cpu_count", lambda: 16)
    _fake_psutil(monkeypatch, available_bytes=1_000_000_000)
    assert parallel.worker_count(40) == 2
    _fake_psutil(monkeypatch, available_bytes=64_000_000_000)
    assert parallel.worker_count(40) == parallel.MAX_WORKERS


def test_worker_count_environment_and_request_rules(monkeypatch):
    """환경 변수는 숫자일 때만 쓰고(글자는 무시), 요청 수는 1~쪽 수로 맞추며 requested가 환경 변수보다 앞선다."""
    monkeypatch.setattr("os.cpu_count", lambda: 16)
    monkeypatch.setattr(parallel, "_memory_cap", lambda: 99)
    monkeypatch.setenv(parallel.ENV, "3")
    assert parallel.worker_count(20) == 3
    assert parallel.worker_count(20, requested=2) == 2  # 직접 요청이 우선
    assert parallel.worker_count(2) == 2  # 쪽 수보다 많이 띄우지 않는다
    monkeypatch.setenv(parallel.ENV, "abc")
    assert parallel.worker_count(20) == parallel.MAX_WORKERS  # 숫자가 아니면 무시
    monkeypatch.delenv(parallel.ENV)
    assert parallel.worker_count(20, requested=0) == 1  # 0 이하는 1
    assert parallel.worker_count(parallel.MIN_PAGES - 1) == 1


def test_split_keeps_order_sizes_balanced_and_handles_edges():
    """묶음은 이어진 쪽이고 합치면 원래와 같으며 크기 차이는 1 이하. 빈 목록·0묶음도 안 죽는다."""
    items = list(range(10))
    for parts in (1, 3, 4, 10, 25):
        chunks = parallel.split(items, parts)
        assert [x for c in chunks for x in c] == items
        assert all(chunks) and max(map(len, chunks)) - min(map(len, chunks)) <= 1
        assert len(chunks) == min(parts, len(items))
    assert parallel.split([], 3) == []
    assert parallel.split([1, 2, 3], 0) == [[1, 2, 3]]


def test_tick_progress_puts_stage_in_queue_and_swallows_errors(monkeypatch):
    """작업 프로세스 안 진행 콜백: 큐가 있으면 단계 이름을 넣고, 큐가 없거나 넣기에 실패해도 일은 계속된다."""
    ev = type("E", (), {"stage": "erase"})()
    monkeypatch.setattr(parallel, "_TICKS", None)
    parallel.tick_progress()(ev)  # 큐 없음: 조용히

    class Q:
        def __init__(self):
            self.got = []

        def put_nowait(self, x):
            self.got.append(x)

    q = Q()
    monkeypatch.setattr(parallel, "_TICKS", q)
    parallel.tick_progress()(ev)
    parallel.tick_progress()(object())  # stage 없는 알림은 빈 문자열
    assert q.got == ["erase", ""]

    class Full:
        def put_nowait(self, x):
            raise RuntimeError("가득 참")

    monkeypatch.setattr(parallel, "_TICKS", Full())
    parallel.tick_progress()(ev)  # 예외가 새지 않는다


def test_worker_cancel_follows_shared_event(monkeypatch):
    """worker_cancel(): 공유 Event가 없으면 취소 아님, 켜지면 cancelled이고 check()가 Cancelled를 낸다."""
    import threading

    monkeypatch.setattr(parallel, "_CANCEL", None)
    tok = parallel.worker_cancel()
    assert not tok.cancelled
    tok.check()
    ev = threading.Event()
    monkeypatch.setattr(parallel, "_CANCEL", ev)
    tok.check()
    ev.set()
    assert tok.cancelled
    with pytest.raises(service.Cancelled):
        tok.check()


def test_init_worker_stores_queue_and_event_and_tolerates_missing_join_thread(monkeypatch):
    """_init_worker: 큐·Event를 전역에 두고, cancel_join_thread가 없는 큐여도 죽지 않는다."""
    monkeypatch.setattr(parallel, "_TICKS", None)
    monkeypatch.setattr(parallel, "_CANCEL", None)
    parallel._init_worker("큐", "이벤트")  # str에는 cancel_join_thread가 없다
    assert parallel._TICKS == "큐" and parallel._CANCEL == "이벤트"


def _raise_in_part(part, k):
    if k == 1:
        raise ValueError(f"묶음 {k} 오류")
    return part


def test_run_parts_returns_results_in_part_order_and_reports_ticks():
    """실제로 프로세스 2개를 띄워(아주 가벼운 일) 결과가 묶음 순서로 오고 진행 알림이 단계별로 모인다."""
    seen: list[dict] = []
    out = parallel.run_parts(parallel._selftest_part, [[1, 2], [3], [4, 5, 6]], [(), (), ()], 2, seen.append)
    assert out == [3, 3, 15]
    assert seen and seen[-1] == {"selftest": 3}


def test_run_parts_propagates_exception_from_a_part():
    """한 묶음이 예외를 내면 run_parts가 그 예외를 그대로 낸다 (WorkersFailed로 바뀌지 않는다)."""
    with pytest.raises(ValueError, match="묶음 1 오류"):
        parallel.run_parts(_raise_in_part, [[1], [2]], [(), ()], 2)


def test_run_parts_cancelled_token_raises_cancelled_and_stops():
    """이미 취소된 토큰이면 Cancelled가 전해지고 작업 프로세스를 기다리느라 오래 멈추지 않는다."""
    import time

    tok = service.CancelToken()
    tok.cancel()
    t0 = time.perf_counter()
    with pytest.raises(service.Cancelled):
        parallel.run_parts(parallel._selftest_part, [[1], [2]], [(), ()], 2, None, tok)
    assert time.perf_counter() - t0 < 30


def test_self_check_is_skipped_with_one_worker_and_true_otherwise(monkeypatch):
    """CARDTRANSLATER_WORKERS=1이면 점검을 하지 않고(None), 아니면 프로세스를 실제로 띄워 True."""
    monkeypatch.setenv(parallel.ENV, "1")
    assert parallel.self_check() is None
    monkeypatch.delenv(parallel.ENV)
    assert parallel.self_check() is True


def _part_pdf(path, text):
    d = pymupdf.open()
    d.new_page(width=200, height=100).insert_text((20, 50), text, fontsize=30)
    d.save(path)
    d.close()


def test_merge_parts_joins_in_order_and_removes_part_files(tmp_path):
    """묶음 PDF를 순서대로 한 파일로 합치고, 합친 뒤 묶음 파일(.part-*.pdf)은 지운다."""
    _part_pdf(tmp_path / ".part-000.pdf", "AAA")
    _part_pdf(tmp_path / ".part-001.pdf", "BBB")
    out = tmp_path / "merged.pdf"
    parallel.merge_parts(tmp_path, 2, out)
    with pymupdf.open(out) as d:
        assert [p.get_text().strip() for p in d] == ["AAA", "BBB"]
    assert not list(tmp_path.glob(".part-*.pdf"))


def test_merge_parts_detects_page_that_renders_differently(tmp_path, monkeypatch):
    """합친 쪽이 묶음과 다르게 그려지면 MergeMismatch를 내고, 그래도 묶음 파일은 치운다."""
    _part_pdf(tmp_path / ".part-000.pdf", "AAA")
    _part_pdf(tmp_path / ".part-001.pdf", "BBB")
    monkeypatch.setattr(pymupdf.Document, "insert_pdf", lambda self, *a, **k: self.new_page(width=200, height=100))
    with pytest.raises(parallel.MergeMismatch):
        parallel.merge_parts(tmp_path, 2, tmp_path / "merged.pdf")
    assert not list(tmp_path.glob(".part-*.pdf"))


def test_merge_parts_uses_worker_digests_and_calls_on_page(tmp_path, monkeypatch):
    """작업 프로세스가 적은 지문(.part-k.digest)이 있으면 묶음 쪽은 다시 그리지 않고 합친 쪽만 그린다.
    on_page는 합친 쪽마다 (i, 묶음 문서, 묶음 안 쪽 번호, 합친 문서)로 불리고, 끝나면 지문 파일도 지운다."""
    _part_pdf(tmp_path / ".part-000.pdf", "AAA")
    _part_pdf(tmp_path / ".part-001.pdf", "BBB")
    for k in range(2):
        parallel.write_part_digests(tmp_path / f".part-{k:03d}.pdf")
    assert sorted(p.name for p in tmp_path.glob(".part-*.digest")) == [".part-000.digest", ".part-001.digest"]
    calls, seen = [], []
    real = parallel._page_digest
    monkeypatch.setattr(parallel, "_page_digest", lambda pg, *a: calls.append(1) or real(pg, *a))
    parallel.merge_parts(tmp_path, 2, tmp_path / "merged.pdf",
                         on_page=lambda i, d, j, m: seen.append((i, d[j].get_text().strip(), m[i].get_text().strip())))
    assert len(calls) == 2  # 합친 쪽 둘만
    assert seen == [(0, "AAA", "AAA"), (1, "BBB", "BBB")]
    assert not list(tmp_path.glob(".part-*"))


def test_merge_parts_detects_mismatch_against_worker_digest(tmp_path):
    """적어 둔 지문과 합친 쪽이 다르면 MergeMismatch. 쪽 수가 맞지 않는 지문은 쓰지 않고 직접 그려 견준다."""
    _part_pdf(tmp_path / ".part-000.pdf", "AAA")
    _part_pdf(tmp_path / ".part-001.pdf", "BBB")
    (tmp_path / ".part-000.digest").write_text('["0000"]', encoding="utf-8")
    with pytest.raises(parallel.MergeMismatch):
        parallel.merge_parts(tmp_path, 2, tmp_path / "merged.pdf")
    _part_pdf(tmp_path / ".part-000.pdf", "AAA")
    _part_pdf(tmp_path / ".part-001.pdf", "BBB")
    (tmp_path / ".part-000.digest").write_text('["0000", "1111"]', encoding="utf-8")  # 쪽은 하나
    parallel.merge_parts(tmp_path, 2, tmp_path / "merged.pdf")
    assert not list(tmp_path.glob(".part-*"))


def test_parallel_erase_stream_meta_matches_lookup_in_merged_file(tmp_path, monkeypatch):
    """동시 처리 지우기가 합친 파일로 옮겨 적은 배경·패치 그림의 xref·압축·해시가, 합친 파일에서 다시 찾은 값
    (예전 방법 _stream_meta)과 같다. 화면 프로세스는 예전 방법으로 돌아가지 않는다 (작업 프로세스는 따로 import)."""
    import copy

    from app.service import _erase_compose as ec
    from tests.test_qt import _translated_project

    _info, fd = _translated_project(tmp_path)
    real = ec._stream_meta

    def no_fallback(*_a, **_k):
        raise AssertionError("합친 파일에서 그림을 다시 찾음 (옮겨 적기 실패)")
    monkeypatch.setattr(ec, "_stream_meta", no_fallback)
    r = service.erase(fd, "1-2", test=True, out_root=tmp_path / "e", workers=2)
    monkeypatch.setattr(ec, "_stream_meta", real)
    assert r.ok
    src = pymupdf.open(next((fd / "source").glob("*.pdf")))
    out = pymupdf.open(r.output_dir / "erased.pdf")
    try:
        for pno in (1, 2):
            m = json.loads((r.output_dir / "meta" / f"page-{pno:03d}.json").read_text(encoding="utf-8"))
            again = copy.deepcopy(m)
            ec._stream_meta(src, out, pno, pno - 1, again)
            assert m["background_image"] == again["background_image"]
            assert m["patches"] == again["patches"]
    finally:
        out.close()
        src.close()


def test_remap_stream_meta_gives_up_when_picture_is_missing(tmp_path):
    """합친 쪽에서 같은 바이트의 그림을 못 찾으면 meta를 바꾸지 않고 False (부르는 쪽이 예전 방법으로)."""
    from app.service import _erase_compose as ec

    _part_pdf(tmp_path / "a.pdf", "AAA")
    meta = {"background_image": {"virtual": True}, "patches": [{"xref": 99999, "bbox_pt": [0, 0, 1, 1]}]}
    before = json.dumps(meta)
    with pymupdf.open(tmp_path / "a.pdf") as d:
        assert ec._remap_stream_meta(meta, d, d, 0) is False
    assert json.dumps(meta) == before


def test_cleanup_parts_removes_only_part_files(tmp_path):
    """cleanup_parts는 .part-*.pdf만 지우고 다른 파일은 둔다. 지울 것이 없어도 괜찮다."""
    (tmp_path / ".part-000.pdf").write_bytes(b"x")
    (tmp_path / "erased.pdf").write_bytes(b"y")
    parallel.cleanup_parts(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["erased.pdf"]
    parallel.cleanup_parts(tmp_path)


def test_run_or_fallback_uses_serial_on_workers_failed_or_merge_mismatch(tmp_path):
    """동시 처리가 WorkersFailed·MergeMismatch면 묶음 파일을 치우고 한 프로세스 결과를 쓴다. 성공하면 직렬은 안 부른다."""
    (tmp_path / ".part-000.pdf").write_bytes(b"x")
    calls = []

    def serial():
        calls.append("serial")
        return "직렬"

    def failing(exc):
        def fn():
            raise exc
        return fn

    assert parallel.run_or_fallback(lambda: "병렬", serial, tmp_path) == "병렬" and calls == []
    assert parallel.run_or_fallback(failing(parallel.WorkersFailed("못 띄움")), serial, tmp_path) == "직렬"
    assert not list(tmp_path.glob(".part-*.pdf"))
    (tmp_path / ".part-001.pdf").write_bytes(b"x")
    assert parallel.run_or_fallback(failing(parallel.MergeMismatch("다름")), serial, tmp_path) == "직렬"
    assert calls == ["serial", "serial"] and not list(tmp_path.glob(".part-*.pdf"))


def test_run_or_fallback_does_not_hide_worker_crash_or_cancel(tmp_path):
    """일하다 죽음(WorkerCrashed)·취소(Cancelled)는 한 프로세스로 다시 하지 않고 그대로 낸다 (앱이 같이 죽지 않게)."""
    def serial():
        pytest.fail("직렬로 다시 하면 안 된다")

    def crashed():
        raise parallel.WorkerCrashed("죽음")

    def cancelled():
        raise service.Cancelled()

    with pytest.raises(parallel.WorkerCrashed):
        parallel.run_or_fallback(crashed, serial, tmp_path)
    with pytest.raises(service.Cancelled):
        parallel.run_or_fallback(cancelled, serial, tmp_path)


def test_erase_region_detail_images_only_when_asked(tmp_path, monkeypatch):
    """영역별 4줄 비교 그림·600dpi 이음새 그림은 앱이 읽지 않는 디버깅용: 환경 변수를 켤 때만 (카드 비교 그림은 늘)."""
    from app.service import _erase_compose
    from tests.test_qt import _translated_project

    _info, fd = _translated_project(tmp_path)
    monkeypatch.delenv(_erase_compose.DETAIL_ENV, raising=False)
    plain = service.erase(fd, "1", test=True, out_root=tmp_path / "plain", workers=1)
    monkeypatch.setenv(_erase_compose.DETAIL_ENV, "1")
    detail = service.erase(fd, "1", test=True, out_root=tmp_path / "detail", workers=1)
    assert plain.ok and detail.ok
    names = sorted(p.name for p in (plain.output_dir / "compare").glob("*.png"))
    assert names == ["p001_card.png"]
    meta = json.loads((plain.output_dir / "meta" / "page-001.json").read_text(encoding="utf-8"))
    assert not any(m.get("compare_png") for m in meta["regions"]) and meta["compare_card_png"].endswith("p001_card.png")
    more = sorted(p.name for p in (detail.output_dir / "compare").glob("*.png"))
    assert "p001_card.png" in more and len(more) > 1
