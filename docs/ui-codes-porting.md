# 디버깅 모드(UI 코드)를 다른 프로그램에 옮기기

CardTranslater의 디버깅 모드는 `app/qt/ui_codes.py` 파일 하나에 다 들어 있다. 앱에서 부르는 곳은
`app/qt/main.py`의 `ui_codes.install(app)` 한 줄뿐이다.

## 1. 보이는 것

| 보이는 것 | 언제 | 예 |
|---|---|---|
| 창 제목 앞 번호 | 늘 | `[2B] 카드 보기` |
| 버튼 글자가 코드로 바뀜 | Ctrl+D를 켰을 때 | `0F-43` |
| 입력칸·고르기 상자·목록·그림·칸 왼쪽 위의 노란 딱지 | Ctrl+D를 켰을 때 | `9A-E01` |

딱지 종류는 다섯 가지다.

- **E**: 글자·숫자 입력칸 (QLineEdit, QTextEdit, QPlainTextEdit, 스핀박스)
- **C**: 고르기 상자 (QComboBox)
- **L**: 목록·표·나무 (QAbstractItemView)
- **I**: 그림 (QGraphicsView, 또는 속성 `ui_code_image`를 켠 위젯)
- **P**: 테두리로 묶은 칸 (QGroupBox, objectName이 있는 QFrame·QScrollArea). 제목이 있으면 딱지는 제목 오른쪽에 붙는다

디버깅 모드에서 버튼이나 딱지를 누르면 코드만 클립보드에 복사되고 원래 동작은 실행되지 않는다. 그래서 사용자가
“9A-E01이 이상해요”처럼 정확히 알려 줄 수 있다. Ctrl+D를 다시 누르면 원래대로 돌아온다.

## 2. 동작 원리

### 2.1 창 번호표 `WINDOW_CODES`

위젯 클래스 이름을 (번호, 이름)으로 바꾸는 표다.

```python
WINDOW_CODES: dict[str, tuple[str, str]] = {
    "HomePage": ("0A", "홈"),
    "RegionEditor": ("0F", "영역 지정"),
    "ResultViewer": ("9A", "결과 보기"),
    "QMessageBox": ("0Z", "알림·질문"),
    # ...
}
```

- 창 클래스는 하나도 고치지 않는다. `code_of(w)`가 그 클래스와 부모 클래스(`type(w).__mro__`)의 이름을 이 표에서 찾는다.
- 메인 창 안에서 바꿔 끼우는 화면(홈·프로젝트 화면)은 `PAGE_CLASSES`에 적는다. 메인 창 제목이 지금 보이는 화면의
  번호를 따라간다.

### 2.2 소속 찾기 `owner_of`

부모를 따라 올라가며 번호 있는 첫 조상을 찾는다. 번호 없는 창(진행 창, 입력 상자 등)을 만나면 멈춘다.
그래서 그런 창 안의 버튼은 바깥 창의 번호를 빌려 쓰지 않는다.

### 2.3 순번 `button_code`, `field_code`

- 그 창 안의 같은 종류 위젯을 `findChildren`으로 모아 **위젯 나무 순서**대로 번호를 붙인다.
- 생겼다 없어졌다 하는 버튼에는 `ui_code_late`(`LATE`) 속성을 붙여 고정 버튼 뒤로 보낸다. 떠 있는 단추처럼
  맨 끝이어야 하는 것은 `ui_code_last`(`LAST`)로 그보다 더 뒤에 둔다. 이렇게 해서 다른 버튼 번호가 밀리지 않는다.
- 입력칸은 종류(E·C·L)마다 따로 센다. 그래서 버튼 번호와 섞이지 않는다.
- 콤보 안의 글자 칸이나 스핀박스 안의 입력칸 같은 부품은 빼고, 큰 칸 하나에만 번호를 준다 (`field_kind`).

### 2.4 앱 전체 이벤트 필터 `UiCodes`

`app.installEventFilter(self)`로 모든 위젯 이벤트를 한곳에서 본다.

| 이벤트 | 하는 일 |
|---|---|
| Show, WindowTitleChange | 창 제목에 `[번호]`를 붙인다. 디버깅 중이면 새로 뜬 창의 버튼 글자를 바꾸고 딱지를 붙인다 |
| Ctrl+D | `toggle()`: 열린 창을 모두 돌며 켜거나 끈다 |
| 디버깅 중 마우스 누름 | 막고 코드만 복사한다 |
| 디버깅 중 Enter·Space·단축키 | 막는다 (버튼 동작이 실행되지 않게) |

### 2.5 원래대로 되돌리기

- 버튼의 원래 글자와 최소 크기를 위젯 속성(`_ui_code_orig_text`, `_ui_code_orig_min`)에 적어 두었다가 끌 때 되돌린다.
- 최소 크기를 붙잡아 두는 이유: 글자가 짧은 코드로 바뀌어도 배치가 바뀌지 않아야 버튼을 찾기 쉽다.
- 디버깅 중에 화면이 버튼 글자를 바꾸면 `relabel()`이 바뀐 글자를 새 원래 글자로 기억하고, 다시 코드를 보인다.
- 딱지는 그 위젯의 자식 QLabel이다 (objectName `_ui_code_badge`). 끌 때 지운다.

### 2.6 종료 안전장치 `install()`

앱이 끝날 때(`aboutToQuit`) 파이썬 필터를 먼저 뗀다. 끝나는 도중에 필터가 불리면 Qt가 죽을 수 있다.
`install()`은 여러 번 불러도 필터를 하나만 단다 (`app._ui_codes`).

## 3. 다른 PySide6 프로그램에 옮기는 순서

1. `app/qt/ui_codes.py`를 복사한다.
2. 이 앱에만 있는 부분을 정리한다.
   - `UiCodes.__init__`의 `UiLog` 두 줄(클릭 기록)을 지운다. 클릭 기록도 원하면 `app/qt/ui_log.py`를 함께 복사한다.
   - `eventFilter`의 `self.clicks.on_event(...)` 줄은 `getattr`로 막혀 있으니 그대로 둬도 된다.
3. `WINDOW_CODES`를 새 프로그램의 창 클래스 이름으로 다시 적는다.
   - 메인 창 안에서 화면을 바꿔 끼우지 않으면 `PAGE_CLASSES = ()`.
   - 메인 창 클래스 이름이 `MainWindow`가 아니면 `_title()`의 그 비교도 고친다.
4. 앱을 시작할 때 `QApplication`을 만든 직후 한 번 부른다.

   ```python
   app = QApplication(sys.argv)
   ui_codes.install(app)
   ```

5. 생겼다 없어졌다 하는 버튼에는 속성을 붙인다.

   ```python
   b.setProperty(ui_codes.LATE, True)   # 고정 버튼 뒤에 센다
   b.setProperty(ui_codes.LAST, True)   # LATE 버튼까지 다 센 맨 뒤에 센다
   ```

6. PyQt6를 쓰면 import만 `PyQt6`로 바꾼다 (이 파일은 Signal을 쓰지 않는다).

## 4. 주의할 점

- 번호는 **클래스 이름**과 **위젯 나무 순서**로 정해진다. 클래스 이름을 바꾸거나 레이아웃 가운데에 버튼을 넣으면
  번호가 바뀐다. 새 버튼은 레이아웃 맨 뒤에 넣거나 `LATE` 속성을 붙인다. 이 프로젝트에서 실제로 되풀이된 실수다.
- `tests/test_ui_codes.py`처럼 창마다 코드 목록을 고정하는 테스트를 함께 옮기면 번호가 바뀌는 것을 잡을 수 있다.
- 번호표를 문서(이 프로젝트에서는 `DESIGN.md`의 ‘창 번호’)와 같게 관리하면 사용자가 문서와 화면을 맞춰 보기 쉽다.

## 5. Qt가 아닌 프로그램

코드를 그대로 쓸 수는 없지만, 생각은 그대로 옮길 수 있다.

| Qt 구현 | 다른 곳에서 |
|---|---|
| 클래스 이름 → 번호 표 | 화면·컴포넌트 이름 → 번호 표 |
| 위젯 나무 순서로 순번 | DOM·컨트롤 트리 순서로 순번 |
| 앱 전체 이벤트 필터 | 웹: `document.addEventListener("click", fn, true)` (캡처 단계에서 가로채기) |
| 버튼 글자 바꾸기·노란 딱지 | 겹쳐 그리는 요소 (`data-ui-code` 속성 + CSS `::before` 등) |
| 누르면 복사 | 클립보드 API |
