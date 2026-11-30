import multiprocessing

if __name__ == "__main__":  # 작업 프로세스(글자 지우기·한글 넣기 동시 처리)가 이 파일을 다시 읽을 때는 화면 모듈도 읽지 않게
    multiprocessing.freeze_support()
    from app.qt.main import exit_process, main

    exit_process(main())  # 파이썬 마무리 정리 없이 끝낸다 (끝날 때 Qt 객체를 지우다 죽던 문제)
