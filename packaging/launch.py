"""exe 시작점 (PyInstaller). 개발 중에는 python -m app.qt 를 쓴다."""

import multiprocessing

if __name__ == "__main__":
    # 글자 지우기·한글 넣기 동시 처리의 작업 프로세스로 띄워졌으면 여기서 작업만 하고 끝난다 (창을 띄우지 않음)
    multiprocessing.freeze_support()
    from app.qt.main import exit_process, main

    exit_process(main())  # 파이썬 마무리 정리 없이 끝낸다 (끝날 때 Qt 객체를 지우다 죽던 문제)
