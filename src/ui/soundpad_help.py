"""Окно «Как пользоваться» для встроенного саундпада Slotar."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui.widgets import enable_dark_titlebar, fade_in_window


HELP_STEPS: tuple[tuple[str, str], ...] = (
    (
        "Общая схема",
        "Физический микрофон + звуки Slotar → микшер Slotar → CABLE Input → CABLE Output → Discord, Telegram или игра. "
        "Slotar смешивает ваш голос и звуки саундпада, а Discord забирает готовый поток из CABLE Output.",
    ),
    (
        "1. Виртуальный кабель VB-Cable",
        "Slotar использует драйвер VB-Audio Virtual Cable и устанавливает его автоматически из встроенной папки при первом открытии саундпада "
        "или при включении «Саундпад в микрофон». Если драйвер ещё не готов, перезапустите Slotar от имени администратора и включите "
        "переключатель ещё раз. После установки драйвера может понадобиться перезагрузка Windows. "
        "Статус показывается в строке «Драйвер готов: CABLE Input и CABLE Output найдены».",
    ),
    (
        "2. Выберите устройства",
        "В разделе «Саундпад» в поле «Физический микрофон» выберите свой реальный микрофон или гарнитуру. "
        "В поле «Наушники (куда слышу я)» выберите наушники или колонки, в которых вы хотите слышать звуки саундпада. "
        "Если устройство подключили после запуска Slotar, нажмите «Обновить».",
    ),
    (
        "3. Добавьте звуки",
        "Нажмите «Добавить звук» и выберите аудиофайл (MP3, WAV, OGG, FLAC или M4A). "
        "На карточке звука можно изменить название, назначить горячую клавишу и запустить воспроизведение кнопкой Play. "
        "Кнопка «Остановить всё» останавливает все звуки сразу.",
    ),
    (
        "4. Включите передачу в микрофон",
        "Нажмите «Саундпад в микрофон». Рядом находятся переключатели «Микрофон» и «Наушники»: первый отправляет звуки собеседникам, "
        "второй — вам в наушники. «Звук в микрофон» регулирует громкость для собеседников (обычно +6…+18 дБ), "
        "«Громкость для себя» — громкость в ваших наушниках.",
    ),
    (
        "5. Настройте Discord",
        "Откройте Discord → Настройки → Голос и видео. В качестве устройства ввода выберите CABLE Output (VB-Audio Virtual Cable). "
        "Отключите шумоподавление (выберите «Нет»), эхоподавление и автоматическую регулировку усиления (AGC), иначе Discord будет "
        "обрезать музыку и звуки саундпада. Если CABLE Output не появился в списке, нажмите «Обновить» в Slotar и перезапустите Discord. "
        "Не проверяйте звук через «Проверку микрофона» Discord — слушайте себя кнопкой «Наушники» в Slotar.",
    ),
    (
        "6. Горячие клавиши",
        "Откройте «Настройки → Горячие клавиши». Нажмите на кнопку и нажмите нужную клавишу: Backspace очищает назначение, Esc отменяет ввод. "
        "Глобальные клавиши работают, даже когда окно Slotar свёрнуто или открыта игра. Клавиши для отдельных звуков задаются на карточках звуков.",
    ),
    (
        "7. Если звук не идёт или слишком тихий",
        "Проверьте по порядку: включён переключатель «Саундпад в микрофон»; выбраны правильные физический микрофон и наушники; "
        "драйвер VB-Cable в статусе «готов»; в Discord выбрано CABLE Output и отключены шумоподавление, эхоподавление и AGC; "
        "громкость «Звук в микрофон» не слишком низкая. Затем нажмите «Обновить» и переподключитесь к голосовому каналу.",
    ),
)


class SoundpadHelpDialog(QDialog):
    """Модальное окно с пошаговой инструкцией по установке и работе саундпада."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._dark = True
        self.setWindowTitle("Как пользоваться саундпадом")
        self.setModal(True)
        self.setMinimumSize(680, 560)
        self.resize(740, 650)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)

        title = QLabel("Как пользоваться саундпадом", self)
        title.setObjectName("DialogTitle")
        root.addWidget(title)

        subtitle = QLabel(
            "Пошаговая настройка: от установки виртуального кабеля до работы звуков в Discord.",
            self,
        )
        subtitle.setObjectName("FieldHint")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 4, 8, 4)
        layout.setSpacing(10)

        for heading_text, body_text in HELP_STEPS:
            card = QFrame(content)
            card.setObjectName("CardFlat")
            card.setProperty("_qss_dynamic", True)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(16, 13, 16, 14)
            card_layout.setSpacing(6)

            heading = QLabel(heading_text, card)
            heading.setStyleSheet("font-size: 14px; font-weight: 700;")
            card_layout.addWidget(heading)

            body = QLabel(body_text, card)
            body.setObjectName("Small")
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextSelectableByMouse)
            card_layout.addWidget(body)
            layout.addWidget(card)

        layout.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        hint = QLabel("Инструкция доступна в любой момент по кнопке «Как пользоваться»", self)
        hint.setObjectName("FieldHint")
        hint.setWordWrap(True)
        footer.addWidget(hint, 1)
        close_btn = QPushButton("Понятно", self)
        close_btn.setObjectName("Primary")
        close_btn.setDefault(True)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        try:
            enable_dark_titlebar(self, self._dark)
        except Exception:
            pass
        try:
            fade_in_window(self)
        except Exception:
            pass

    def instruction_text(self) -> str:
        """Полный текст инструкции для поиска и автотестов."""
        return "\n".join(f"{heading}\n{body}" for heading, body in HELP_STEPS)
