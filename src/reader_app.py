"""Reader-first desktop GUI for selected-text auto translation."""
from __future__ import annotations

import os
import json
from pathlib import Path
import sys
import traceback
from typing import Callable, Optional

import fitz
from PyQt5.QtCore import Qt, QRectF, QThread, QTimer, pyqtSignal, QSettings
from PyQt5.QtGui import QImage, QPainter, QPen, QColor, QPixmap, QKeySequence, QTextCursor
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QInputDialog,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSplitter,
    QSpinBox,
    QStatusBar,
    QStackedWidget,
    QTabWidget,
    QTextBrowser,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from .document_io import LoadedDocument, SUPPORTED_EXTENSIONS, load_document_text, save_text
from .translation_engines import (
    APIConfig,
    TranslationError,
    local_summary,
    summarize_with_api,
    test_connection,
    translate_long_text,
    translate_text,
)

APP_ORG = "HUSTNAI"
APP_NAME = "AI_PDF_Reader"

LANGUAGE_ITEMS = [
    "自动识别",
    "中文",
    "英文",
    "日文",
    "韩文",
    "法文",
    "德文",
    "西班牙文",
    "俄文",
]

DEFAULT_PROMPT_PRESETS: dict[str, str] = {
    "通用忠实翻译": (
        "以准确、自然、忠实为最高优先级。保持原文信息边界，不擅自扩写或删改；"
        "术语尽量统一，句式可适度顺畅化。"
    ),
    "专利极度收紧/防法律风险": (
        "采用极度保守、收紧的专利翻译风格。不得增译、漏译、概括、改写权利范围或引入原文没有的技术特征；"
        "优先保持限定关系、从属关系、单复数、可能性表述和法律边界。对含糊词汇采用直译或最小解释性译法，避免文学化表达。"
    ),
    "电子信息/EE学术风格": (
        "采用电子信息、通信、计算机与工程学术论文风格。术语应符合 IEEE/工程论文表达习惯；"
        "保持公式、变量、缩写、单位、算法名和专业名词不被误改；表达正式、简洁、客观。"
    ),
    "法律专业风格": (
        "采用法律专业文体。强调义务、权利、责任、条件、例外、程序和限定关系；"
        "译文应严谨、低歧义、避免口语化，不擅自弱化或强化法律效力。"
    ),
    "文科专业风格": (
        "采用人文社科论文风格。保持概念、论证层次和作者立场；表达应自然、规范、具有学术书面语特征，"
        "但不得替作者扩展观点。"
    ),
    "古代文言文风格": (
        "将原文转译为较凝练的古代文言文风格。保留核心含义，不追求逐字对应；"
        "避免过度艰深，尽量做到雅正、简洁、可读。"
    ),
    "文献阅读直译 Agent": (
        "用于阅读外文文献。优先直译，保留原文术语、逻辑连接词和段落结构；"
        "遇到论文标题、方法名、指标名、数据集名、公式符号时尽量保留英文或采用“中文（英文）”形式。"
    ),
    "文献阅读润色 Agent": (
        "用于快速理解论文。可在忠实原文的基础上适度顺译，使译文更像中文学术表达；"
        "不得添加原文没有的结论，不要进行摘要化处理。"
    ),
}


def load_custom_prompt_presets(settings: QSettings) -> dict[str, str]:
    """Load user-defined prompt presets from local settings."""
    raw = settings.value("custom_prompt_presets", "{}")
    if not isinstance(raw, str):
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    result: dict[str, str] = {}
    for key, value in data.items():
        if isinstance(key, str) and isinstance(value, str) and key.strip() and value.strip():
            result[key.strip()] = value.strip()
    return result


def save_custom_prompt_presets(settings: QSettings, presets: dict[str, str]) -> None:
    """Save user-defined prompt presets to local settings."""
    settings.setValue("custom_prompt_presets", json.dumps(presets, ensure_ascii=False, indent=2))


def load_prompt_presets(settings: QSettings) -> dict[str, str]:
    """Return built-in presets plus user-defined presets. Custom names can override built-ins."""
    presets = dict(DEFAULT_PROMPT_PRESETS)
    presets.update(load_custom_prompt_presets(settings))
    return presets


def api_config_from_settings(settings: QSettings) -> APIConfig:
    return APIConfig(
        api_url=settings.value("api_url", "https://api.deepseek.com/chat/completions"),
        api_key=settings.value("api_key", ""),
        model=settings.value("model", "deepseek-v4-flash"),
        timeout=int(settings.value("timeout", 60)),
        retries=int(settings.value("retries", 2)),
    )


class WorkerThread(QThread):
    """Generic background worker."""

    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(int, int)

    def __init__(self, fn: Callable[..., object], *args: object, **kwargs: object) -> None:
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self) -> None:  # pragma: no cover - Qt thread entry
        try:
            result = self._fn(*self._args, **self._kwargs)
            if not self._cancelled:
                self.finished_ok.emit(result)
        except Exception as exc:  # noqa: BLE001 - user-facing GUI worker
            if not self._cancelled:
                detail = str(exc) or traceback.format_exc(limit=2)
                self.failed.emit(detail)


class PromptPresetDialog(QDialog):
    """Dialog for viewing, adding and editing translation style/agent prompts."""

    def __init__(self, parent: QWidget, settings: QSettings) -> None:
        super().__init__(parent)
        self.setWindowTitle("翻译风格 / 预设 Agent 管理")
        self.setMinimumSize(720, 560)
        self.settings = settings
        self.custom_presets = load_custom_prompt_presets(settings)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        intro = QLabel(
            "可以选择内置翻译风格，也可以新增自己的 Prompt。文献阅读划词翻译、全文翻译和文本翻译器都会使用当前选择的预设 Agent。"
        )
        intro.setWordWrap(True)
        intro.setObjectName("HintLabel")
        root.addWidget(intro)

        form = QFormLayout()
        self.preset_combo = QComboBox()
        self.name_edit = QLineEdit()
        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setMinimumHeight(260)
        form.addRow("选择预设：", self.preset_combo)
        form.addRow("名称：", self.name_edit)
        form.addRow("Prompt 内容：", self.prompt_edit)
        root.addLayout(form)

        button_row = QHBoxLayout()
        self.new_btn = QPushButton("新建空白")
        self.save_btn = QPushButton("保存为自定义预设")
        self.delete_btn = QPushButton("删除自定义预设")
        button_row.addWidget(self.new_btn)
        button_row.addWidget(self.save_btn)
        button_row.addWidget(self.delete_btn)
        button_row.addStretch(1)
        root.addLayout(button_row)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.preset_combo.currentTextChanged.connect(self._load_selected)
        self.new_btn.clicked.connect(self._new_blank)
        self.save_btn.clicked.connect(self._save_current)
        self.delete_btn.clicked.connect(self._delete_current)
        self._refresh_combo()

    def _refresh_combo(self, select_name: str = "") -> None:
        current = select_name or self.preset_combo.currentText()
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItems(list(load_prompt_presets(self.settings).keys()))
        self.preset_combo.blockSignals(False)
        if current:
            index = self.preset_combo.findText(current)
            if index >= 0:
                self.preset_combo.setCurrentIndex(index)
        self._load_selected(self.preset_combo.currentText())

    def _load_selected(self, name: str) -> None:
        presets = load_prompt_presets(self.settings)
        self.name_edit.setText(name)
        self.prompt_edit.setPlainText(presets.get(name, ""))

    def _new_blank(self) -> None:
        self.preset_combo.setCurrentIndex(-1)
        self.name_edit.setText("我的翻译风格")
        self.prompt_edit.setPlainText(
            "请在这里写入你的翻译风格要求，例如：术语如何处理、是否直译、是否润色、是否保留英文缩写、是否允许解释等。"
        )
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def _save_current(self) -> None:
        name = self.name_edit.text().strip()
        prompt = self.prompt_edit.toPlainText().strip()
        if not name:
            QMessageBox.warning(self, "名称为空", "请填写预设名称。")
            return
        if not prompt:
            QMessageBox.warning(self, "Prompt 为空", "请填写 Prompt 内容。")
            return
        if name in DEFAULT_PROMPT_PRESETS and name not in self.custom_presets:
            reply = QMessageBox.question(
                self,
                "覆盖内置名称",
                "该名称与内置预设相同。继续保存会在本机用自定义 Prompt 覆盖该内置预设，是否继续？",
            )
            if reply != QMessageBox.Yes:
                return
        self.custom_presets[name] = prompt
        save_custom_prompt_presets(self.settings, self.custom_presets)
        self._refresh_combo(name)
        QMessageBox.information(self, "已保存", f"自定义预设“{name}”已保存。")

    def _delete_current(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            return
        if name not in self.custom_presets:
            QMessageBox.information(self, "不能删除", "内置预设不能删除；如需修改，可用相同名称保存为自定义覆盖。")
            return
        reply = QMessageBox.question(self, "确认删除", f"确定删除自定义预设“{name}”吗？")
        if reply != QMessageBox.Yes:
            return
        self.custom_presets.pop(name, None)
        save_custom_prompt_presets(self.settings, self.custom_presets)
        self._refresh_combo("通用忠实翻译")


class TextTranslationDialog(QDialog):
    """Standalone text translator with auto translation and prompt presets."""

    def __init__(self, parent: QWidget, settings: QSettings) -> None:
        super().__init__(parent)
        self.setWindowTitle("文本翻译器")
        self.setMinimumSize(980, 680)
        self.settings = settings
        self.seq = 0
        self.worker: Optional[WorkerThread] = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.start_translation)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)
        self.source_combo = QComboBox()
        self.target_combo = QComboBox()
        self.style_combo = QComboBox()
        self.source_combo.addItems(LANGUAGE_ITEMS)
        self.target_combo.addItems(LANGUAGE_ITEMS[1:])
        self.source_combo.setCurrentText(settings.value("source_lang", "自动识别"))
        self.target_combo.setCurrentText(settings.value("target_lang", "中文"))
        self._refresh_style_combo(settings.value("translation_style", "通用忠实翻译"))
        self.manage_btn = QPushButton("管理风格")
        self.auto_check = QCheckBox("输入后自动翻译")
        self.auto_check.setChecked(True)
        top_row.addWidget(QLabel("源语言"))
        top_row.addWidget(self.source_combo)
        top_row.addWidget(QLabel("目标语言"))
        top_row.addWidget(self.target_combo)
        top_row.addWidget(QLabel("翻译风格/Agent"))
        top_row.addWidget(self.style_combo, 1)
        top_row.addWidget(self.manage_btn)
        top_row.addWidget(self.auto_check)
        root.addLayout(top_row)

        body = QSplitter(Qt.Horizontal)
        body.setHandleWidth(10)
        self.input_edit = QPlainTextEdit()
        self.input_edit.setPlaceholderText("在这里输入或粘贴要翻译的文字。自动翻译开启时，停止输入约 900ms 后会自动翻译。")
        self.output_edit = QPlainTextEdit()
        self.output_edit.setReadOnly(True)
        self.output_edit.setPlaceholderText("译文会显示在这里。")
        body.addWidget(self.input_edit)
        body.addWidget(self.output_edit)
        body.setSizes([480, 480])
        root.addWidget(body, 1)

        bottom = QHBoxLayout()
        self.translate_btn = QPushButton("立即翻译")
        self.copy_btn = QPushButton("复制译文")
        self.clear_btn = QPushButton("清空")
        self.status_label = QLabel("就绪")
        self.status_label.setObjectName("HintLabel")
        bottom.addWidget(self.translate_btn)
        bottom.addWidget(self.copy_btn)
        bottom.addWidget(self.clear_btn)
        bottom.addStretch(1)
        bottom.addWidget(self.status_label)
        root.addLayout(bottom)

        self.input_edit.textChanged.connect(self._on_input_changed)
        self.translate_btn.clicked.connect(self.start_translation)
        self.copy_btn.clicked.connect(self.copy_output)
        self.clear_btn.clicked.connect(self.clear_all)
        self.manage_btn.clicked.connect(self.open_prompt_manager)
        self.style_combo.currentTextChanged.connect(lambda value: self.settings.setValue("translation_style", value))

    def _refresh_style_combo(self, selected: str = "") -> None:
        current = selected or self.style_combo.currentText()
        self.style_combo.blockSignals(True)
        self.style_combo.clear()
        self.style_combo.addItems(list(load_prompt_presets(self.settings).keys()))
        self.style_combo.blockSignals(False)
        index = self.style_combo.findText(current)
        if index < 0:
            index = self.style_combo.findText("通用忠实翻译")
        if index >= 0:
            self.style_combo.setCurrentIndex(index)

    def _on_input_changed(self) -> None:
        if self.auto_check.isChecked():
            self.timer.start(900)

    def current_style_prompt(self) -> str:
        return load_prompt_presets(self.settings).get(self.style_combo.currentText(), "")

    def start_translation(self) -> None:
        text = self.input_edit.toPlainText().strip()
        if not text:
            return
        config = api_config_from_settings(self.settings)
        if not config.api_key.strip():
            self.output_edit.setPlainText("尚未配置 API Key。请在主窗口“设置 > API 设置”中填写。")
            return
        self.seq += 1
        seq = self.seq
        self.status_label.setText("正在翻译……")
        self.output_edit.setPlainText("正在翻译……")
        if self.worker and self.worker.isRunning():
            self.worker.cancel()

        def task() -> tuple[int, str]:
            result = translate_text(
                text,
                self.target_combo.currentText(),
                self.source_combo.currentText(),
                config,
                style_instruction=self.current_style_prompt(),
            )
            return seq, result

        self.worker = WorkerThread(task)
        self.worker.finished_ok.connect(self._on_translation_ok)
        self.worker.failed.connect(self._on_translation_failed)
        self.worker.start()

    def _on_translation_ok(self, payload: object) -> None:
        try:
            seq, result = payload  # type: ignore[misc]
        except Exception:
            return
        if int(seq) != self.seq:
            return
        self.output_edit.setPlainText(str(result))
        self.status_label.setText("翻译完成")

    def _on_translation_failed(self, error: str) -> None:
        self.output_edit.setPlainText(f"翻译失败：\n{error}")
        self.status_label.setText("翻译失败")

    def copy_output(self) -> None:
        content = self.output_edit.toPlainText().strip()
        if content:
            QApplication.clipboard().setText(content)
            self.status_label.setText("译文已复制")

    def clear_all(self) -> None:
        self.input_edit.clear()
        self.output_edit.clear()
        self.status_label.setText("已清空")

    def open_prompt_manager(self) -> None:
        dialog = PromptPresetDialog(self, self.settings)
        dialog.exec_()
        self._refresh_style_combo(self.style_combo.currentText())

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.settings.setValue("source_lang", self.source_combo.currentText())
        self.settings.setValue("target_lang", self.target_combo.currentText())
        self.settings.setValue("translation_style", self.style_combo.currentText())
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
        super().closeEvent(event)


class PDFPageWidget(QWidget):
    """A rendered PDF page with text-like mouse selection.

    The old implementation selected a rectangular area.  This version behaves
    more like a normal PDF reader: the mouse press/move/release range is mapped
    to word indexes, and the highlight is painted line by line instead of as one
    large rectangle.  It avoids selecting unrelated text in neighbouring columns
    as much as possible while keeping the implementation lightweight.
    """

    text_selected = pyqtSignal(str, int)
    page_clicked = pyqtSignal(int)

    def __init__(self, doc: fitz.Document, page_num: int, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.doc = doc
        self.page_num = page_num
        self.page = doc[page_num]
        self.scale = 1.0
        self.pixmap: Optional[QPixmap] = None
        # entries: (x0, y0, x1, y1, word, block_no, line_no, word_no)
        self.words: list[tuple[float, float, float, float, str, int, int, int]] = []
        self.sel_start_index: Optional[int] = None
        self.sel_end_index: Optional[int] = None
        self.selection_rects: list[QRectF] = []
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.render_page()

    def render_page(self) -> None:
        mat = fitz.Matrix(self.scale, self.scale)
        pix = self.page.get_pixmap(matrix=mat, alpha=False)
        image = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
        self.pixmap = QPixmap.fromImage(image)
        try:
            raw_words = self.page.get_text("words", sort=True)
        except TypeError:
            raw_words = self.page.get_text("words")
        normalized: list[tuple[float, float, float, float, str, int, int, int]] = []
        for idx, item in enumerate(raw_words):
            x0, y0, x1, y1, word = item[:5]
            block_no = int(item[5]) if len(item) > 5 else 0
            line_no = int(item[6]) if len(item) > 6 else 0
            word_no = int(item[7]) if len(item) > 7 else idx
            normalized.append(
                (
                    float(x0) * self.scale,
                    float(y0) * self.scale,
                    float(x1) * self.scale,
                    float(y1) * self.scale,
                    str(word),
                    block_no,
                    line_no,
                    word_no,
                )
            )
        # Keep PyMuPDF's reading order but make it stable inside blocks/lines.
        self.words = sorted(normalized, key=lambda w: (w[5], w[6], w[7], w[1], w[0]))
        self.selection_rects = self._build_selection_rects()
        if self.pixmap:
            self.setFixedSize(self.pixmap.width(), self.pixmap.height())
        self.update()

    def resize_for_width(self, target_width: int) -> None:
        rect = self.page.rect
        if rect.width <= 0:
            return
        new_scale = max(0.3, min(3.0, target_width / rect.width))
        if abs(new_scale - self.scale) > 0.02:
            self.scale = new_scale
            # Selection indexes remain valid after rerender; only geometry changes.
            self.render_page()

    def set_zoom(self, scale: float) -> None:
        self.scale = max(0.3, min(3.0, scale))
        self.render_page()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        if not self.pixmap:
            return
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self.pixmap)
        if self.selection_rects:
            painter.setBrush(QColor(77, 161, 220, 115))
            painter.setPen(QPen(QColor(57, 132, 190, 180), 1, Qt.SolidLine))
            for rect in self.selection_rects:
                painter.drawRoundedRect(rect, 2, 2)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.LeftButton:
            index = self._nearest_word_index(event.pos())
            self.page_clicked.emit(self.page_num)
            if index is None:
                self.clear_selection()
                return
            self.sel_start_index = index
            self.sel_end_index = index
            self.selection_rects = self._build_selection_rects()
            self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt override
        if self.sel_start_index is not None and event.buttons() & Qt.LeftButton:
            index = self._nearest_word_index(event.pos())
            if index is not None:
                self.sel_end_index = index
                self.selection_rects = self._build_selection_rects()
                self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.LeftButton and self.sel_start_index is not None:
            index = self._nearest_word_index(event.pos())
            if index is not None:
                self.sel_end_index = index
            self.selection_rects = self._build_selection_rects()
            selected_text = self._selected_text()
            if selected_text.strip():
                self.text_selected.emit(selected_text, self.page_num)
        self.update()

    def clear_selection(self) -> None:
        self.sel_start_index = None
        self.sel_end_index = None
        self.selection_rects = []
        self.update()

    def _word_rect(self, index: int) -> QRectF:
        x0, y0, x1, y1, *_ = self.words[index]
        return QRectF(x0, y0, max(1.0, x1 - x0), max(1.0, y1 - y0))

    def _nearest_word_index(self, pos) -> Optional[int]:
        if not self.words:
            return None
        px, py = float(pos.x()), float(pos.y())
        # Prefer the word directly under the cursor.
        for idx in range(len(self.words)):
            rect = self._word_rect(idx).adjusted(-2, -2, 2, 2)
            if rect.contains(pos):
                return idx

        # When the cursor is between words or slightly above/below a line, use the
        # nearest word on a nearby line. This makes dragging feel like native text selection.
        best_idx: Optional[int] = None
        best_score = float("inf")
        for idx, (x0, y0, x1, y1, *_rest) in enumerate(self.words):
            cx = min(max(px, x0), x1)
            cy = min(max(py, y0), y1)
            dx = px - cx
            dy = py - cy
            score = dx * dx + dy * dy
            # Penalise very distant lines so that clicking blank margins clears selection.
            if abs(dy) > 40 * self.scale:
                score += 100000
            if score < best_score:
                best_idx = idx
                best_score = score
        threshold = max(1800.0, 2600.0 * self.scale)
        return best_idx if best_score <= threshold else None

    def _selection_bounds(self) -> Optional[tuple[int, int]]:
        if self.sel_start_index is None or self.sel_end_index is None:
            return None
        start, end = self.sel_start_index, self.sel_end_index
        if start > end:
            start, end = end, start
        return start, end

    def _build_selection_rects(self) -> list[QRectF]:
        bounds = self._selection_bounds()
        if bounds is None:
            return []
        start, end = bounds
        selected = self.words[start : end + 1]
        if not selected:
            return []
        grouped: dict[tuple[int, int], list[tuple[float, float, float, float, str, int, int, int]]] = {}
        order: list[tuple[int, int]] = []
        for word in selected:
            key = (word[5], word[6])
            if key not in grouped:
                grouped[key] = []
                order.append(key)
            grouped[key].append(word)
        rects: list[QRectF] = []
        for key in order:
            line_words = grouped[key]
            x0 = min(w[0] for w in line_words)
            y0 = min(w[1] for w in line_words)
            x1 = max(w[2] for w in line_words)
            y1 = max(w[3] for w in line_words)
            pad_x = max(1.5, 1.2 * self.scale)
            pad_y = max(1.0, 0.8 * self.scale)
            rects.append(QRectF(x0 - pad_x, y0 - pad_y, x1 - x0 + 2 * pad_x, y1 - y0 + 2 * pad_y))
        return rects

    def _selected_text(self) -> str:
        bounds = self._selection_bounds()
        if bounds is None:
            return ""
        start, end = bounds
        selected = self.words[start : end + 1]
        lines: list[str] = []
        current_key: Optional[tuple[int, int]] = None
        current_words: list[str] = []
        for word in selected:
            key = (word[5], word[6])
            if current_key is None:
                current_key = key
            if key != current_key:
                if current_words:
                    lines.append(" ".join(current_words))
                current_words = []
                current_key = key
            current_words.append(word[4])
        if current_words:
            lines.append(" ".join(current_words))
        return "\n".join(lines).strip()


class PDFReaderView(QScrollArea):
    """Multi-page PDF scroll view."""

    text_selected = pyqtSignal(str)
    page_changed = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.doc: Optional[fitz.Document] = None
        self.page_widgets: list[PDFPageWidget] = []
        self.current_zoom: Optional[float] = None
        self.current_page = 0
        self.setWidgetResizable(True)
        self.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.container = QWidget()
        self.layout = QVBoxLayout(self.container)
        self.layout.setContentsMargins(18, 18, 18, 18)
        self.layout.setSpacing(16)
        self.layout.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        self.setWidget(self.container)

    def clear(self) -> None:
        while self.layout.count():
            item = self.layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        self.page_widgets.clear()
        if self.doc is not None:
            self.doc.close()
        self.doc = None
        self.current_page = 0

    def load_pdf(self, path: str | Path) -> None:
        self.clear()
        self.doc = fitz.open(str(path))
        for page_num in range(len(self.doc)):
            page_widget = PDFPageWidget(self.doc, page_num)
            page_widget.text_selected.connect(self._on_text_selected)
            page_widget.page_clicked.connect(self._on_page_clicked)
            self.layout.addWidget(page_widget, alignment=Qt.AlignHCenter)
            self.page_widgets.append(page_widget)
        QTimer.singleShot(0, self.fit_width)

    def fit_width(self) -> None:
        if not self.page_widgets:
            return
        width = max(420, self.viewport().width() - 56)
        for page_widget in self.page_widgets:
            page_widget.resize_for_width(width)
        self.current_zoom = None

    def zoom_in(self) -> None:
        self._set_relative_zoom(1.15)

    def zoom_out(self) -> None:
        self._set_relative_zoom(1 / 1.15)

    def _set_relative_zoom(self, factor: float) -> None:
        if not self.page_widgets:
            return
        base = self.page_widgets[0].scale if self.current_zoom is None else self.current_zoom
        self.current_zoom = max(0.3, min(3.0, base * factor))
        for page_widget in self.page_widgets:
            page_widget.set_zoom(self.current_zoom)

    def _on_text_selected(self, text: str, page_num: int) -> None:
        self.current_page = page_num
        self.page_changed.emit(page_num + 1)
        self.text_selected.emit(text)

    def _on_page_clicked(self, page_num: int) -> None:
        self.current_page = page_num
        self.page_changed.emit(page_num + 1)

    def get_current_page_text(self) -> str:
        if self.doc is None or not (0 <= self.current_page < len(self.doc)):
            return ""
        return self.doc[self.current_page].get_text("text")

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        if self.current_zoom is None:
            QTimer.singleShot(0, self.fit_width)


class TextReaderView(QTextBrowser):
    """Rich text view for TXT, DOCX and EPUB with selection signal."""

    selected_text_changed = pyqtSignal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setOpenExternalLinks(True)
        self.setReadOnly(True)
        self.setLineWrapMode(QTextEdit.WidgetWidth)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._emit_selection)
        self.selectionChanged.connect(self._on_selection_changed)

    def _on_selection_changed(self) -> None:
        self._timer.start(350)

    def _emit_selection(self) -> None:
        text = self.textCursor().selectedText().replace("\u2029", "\n").strip()
        if text:
            self.selected_text_changed.emit(text)

    def load_html(self, html_text: str) -> None:
        self.setHtml(html_text)
        self.moveCursor(QTextCursor.Start)


class APISettingsDialog(QDialog):
    """Online API configuration dialog."""

    def __init__(self, parent: QWidget, settings: QSettings) -> None:
        super().__init__(parent)
        self.setWindowTitle("API 设置")
        self.setMinimumWidth(520)
        self.settings = settings
        layout = QFormLayout(self)

        self.url_edit = QLineEdit(settings.value("api_url", "https://api.deepseek.com/chat/completions"))
        self.model_edit = QLineEdit(settings.value("model", "deepseek-v4-flash"))
        self.key_edit = QLineEdit(settings.value("api_key", ""))
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(10, 300)
        self.timeout_spin.setValue(int(settings.value("timeout", 60)))
        self.retry_spin = QSpinBox()
        self.retry_spin.setRange(0, 5)
        self.retry_spin.setValue(int(settings.value("retries", 2)))

        layout.addRow("API URL：", self.url_edit)
        layout.addRow("模型名称：", self.model_edit)
        layout.addRow("API Key：", self.key_edit)
        layout.addRow("超时时间（秒）：", self.timeout_spin)
        layout.addRow("失败重试次数：", self.retry_spin)

        tips = QLabel("说明：兼容 DeepSeek、OpenAI 以及其他 /chat/completions 格式接口。API Key 不会写入代码，只保存在本机设置中。")
        tips.setWordWrap(True)
        tips.setObjectName("HintLabel")
        layout.addRow(tips)

        self.test_btn = QPushButton("测试连接")
        self.test_btn.clicked.connect(self._test_connection)
        layout.addRow(self.test_btn)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _current_config(self) -> APIConfig:
        return APIConfig(
            api_url=self.url_edit.text().strip(),
            api_key=self.key_edit.text().strip(),
            model=self.model_edit.text().strip() or "deepseek-v4-flash",
            timeout=self.timeout_spin.value(),
            retries=self.retry_spin.value(),
        )

    def _test_connection(self) -> None:
        config = self._current_config()
        if not config.api_key.strip():
            QMessageBox.warning(self, "缺少 API Key", "请先填写 API Key 后再测试连接。")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.test_btn.setEnabled(False)
        try:
            result = test_connection(config)
            QMessageBox.information(self, "连接成功", f"模型接口连接成功。\n\n返回内容：{result[:120]}")
        except Exception as exc:  # noqa: BLE001 - user-facing diagnostics
            QMessageBox.warning(self, "连接失败", f"无法连接模型接口：\n{exc}")
        finally:
            self.test_btn.setEnabled(True)
            QApplication.restoreOverrideCursor()

    def accept(self) -> None:  # noqa: D401 - Qt override
        self.settings.setValue("api_url", self.url_edit.text().strip())
        self.settings.setValue("model", self.model_edit.text().strip() or "deepseek-v4-flash")
        self.settings.setValue("api_key", self.key_edit.text().strip())
        self.settings.setValue("timeout", self.timeout_spin.value())
        self.settings.setValue("retries", self.retry_spin.value())
        super().accept()


class MainWindow(QMainWindow):
    """Main reader-first window."""

    def __init__(self) -> None:
        super().__init__()
        self.settings = QSettings(APP_ORG, APP_NAME)
        self.setWindowTitle("AI-PDF 文档阅读与划词翻译器")
        self.resize(1280, 820)
        self.setAcceptDrops(True)

        self.loaded_doc: Optional[LoadedDocument] = None
        self.current_file: Optional[Path] = None
        self.translate_seq = 0
        self.active_threads: list[WorkerThread] = []
        self.current_selected_text = ""
        self.last_translation = ""
        self.dark_mode = self.settings.value("dark_mode", "false") == "true"

        self._build_ui()
        self._create_actions()
        self._apply_theme()
        self._restore_settings()
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("就绪。打开文档后，在左侧划选文字，右侧会自动翻译。")

    # ---------------- UI construction ----------------
    def _build_ui(self) -> None:
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(12, 10, 12, 10)
        self.setCentralWidget(central)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(10)
        self.splitter.setChildrenCollapsible(False)
        root.addWidget(self.splitter)

        # Left: document reader.  A stacked widget is used instead of visible tabs,
        # because the document type should not make the main UI look like a rough
        # debugging panel.
        self.reader_stack = QStackedWidget()
        self.reader_stack.setObjectName("ReaderStack")
        self.pdf_view = PDFReaderView()
        self.text_view = TextReaderView()
        self.reader_stack.addWidget(self.pdf_view)
        self.reader_stack.addWidget(self.text_view)
        self.splitter.addWidget(self.reader_stack)

        self.pdf_view.text_selected.connect(self.on_text_selected)
        self.pdf_view.page_changed.connect(lambda p: self.status_bar.showMessage(f"当前第 {p} 页"))
        self.text_view.selected_text_changed.connect(self.on_text_selected)

        # Right: resizable translation panel.  Users can drag the splitter directly,
        # and the width can also be set from the View menu.
        self.right_panel = QWidget()
        self.right_panel.setObjectName("RightPanel")
        self.right_panel.setMinimumWidth(320)
        self.right_panel.setMaximumWidth(760)
        panel_layout = QVBoxLayout(self.right_panel)
        panel_layout.setContentsMargins(12, 0, 0, 0)
        panel_layout.setSpacing(12)
        self.splitter.addWidget(self.right_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([900, 420])

        def make_card(title: str, subtitle: str = "") -> tuple[QFrame, QVBoxLayout]:
            card = QFrame()
            card.setObjectName("Card")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(14, 12, 14, 14)
            layout.setSpacing(9)
            title_label = QLabel(title)
            title_label.setObjectName("SectionTitle")
            layout.addWidget(title_label)
            if subtitle:
                subtitle_label = QLabel(subtitle)
                subtitle_label.setObjectName("SectionSubTitle")
                subtitle_label.setWordWrap(True)
                layout.addWidget(subtitle_label)
            return card, layout

        lang_card, lang_layout = make_card("阅读与翻译设置")
        lang_row = QHBoxLayout()
        lang_row.setSpacing(10)
        self.source_lang_combo = QComboBox()
        self.target_lang_combo = QComboBox()
        self.source_lang_combo.addItems(LANGUAGE_ITEMS)
        self.target_lang_combo.addItems(LANGUAGE_ITEMS[1:])
        self.target_lang_combo.setCurrentText("中文")
        lang_row.addWidget(QLabel("源语言"))
        lang_row.addWidget(self.source_lang_combo, 1)
        lang_row.addWidget(QLabel("目标语言"))
        lang_row.addWidget(self.target_lang_combo, 1)
        lang_layout.addLayout(lang_row)

        style_row = QHBoxLayout()
        style_row.setSpacing(10)
        self.style_combo = QComboBox()
        self.refresh_style_combo(self.settings.value("translation_style", "通用忠实翻译"))
        self.manage_style_btn = QPushButton("管理风格")
        self.manage_style_btn.clicked.connect(self.open_prompt_manager)
        self.style_combo.currentTextChanged.connect(lambda value: self.settings.setValue("translation_style", value))
        style_row.addWidget(QLabel("预设 Agent"))
        style_row.addWidget(self.style_combo, 1)
        style_row.addWidget(self.manage_style_btn)
        lang_layout.addLayout(style_row)
        panel_layout.addWidget(lang_card, 0)

        selection_card, selection_layout = make_card("当前选中的文本", "PDF 已改为类阅读器文本选择：拖动时按文字行高亮，而不是框选矩形。")
        self.selected_text_edit = QPlainTextEdit()
        self.selected_text_edit.setReadOnly(True)
        self.selected_text_edit.setMinimumHeight(118)
        self.selected_text_edit.setPlaceholderText("在左侧阅读区划选文字后，原文会显示在这里。")
        selection_layout.addWidget(self.selected_text_edit)
        panel_layout.addWidget(selection_card, 1)

        translation_card, translation_layout = make_card("自动翻译结果")
        option_row = QHBoxLayout()
        option_row.setSpacing(8)
        self.auto_translate_check = QCheckBox("选中后自动翻译")
        self.auto_translate_check.setChecked(True)
        self.copy_translation_btn = QPushButton("复制译文")
        self.copy_translation_btn.clicked.connect(self.copy_translation)
        option_row.addWidget(self.auto_translate_check)
        option_row.addStretch(1)
        option_row.addWidget(self.copy_translation_btn)
        translation_layout.addLayout(option_row)
        self.translation_edit = QPlainTextEdit()
        self.translation_edit.setReadOnly(True)
        self.translation_edit.setMinimumHeight(210)
        self.translation_edit.setPlaceholderText("译文会自动显示在这里。首次使用请到“设置 > API 设置”填写接口信息。")
        translation_layout.addWidget(self.translation_edit)
        self.translation_progress = QProgressBar()
        self.translation_progress.setRange(0, 100)
        self.translation_progress.setValue(0)
        self.translation_progress.hide()
        translation_layout.addWidget(self.translation_progress)
        panel_layout.addWidget(translation_card, 2)

        utility_card, utility_layout = make_card("速读与运行信息")
        self.tabs = QTabWidget()
        self.tabs.setObjectName("UtilityTabs")
        self.summary_edit = QPlainTextEdit()
        self.summary_edit.setReadOnly(True)
        self.summary_edit.setPlaceholderText("通过“摘要 > 生成速读摘要”生成。")
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setPlaceholderText("运行日志。")
        self.tabs.addTab(self.summary_edit, "速读摘要")
        self.tabs.addTab(self.log_edit, "日志")
        utility_layout.addWidget(self.tabs)
        panel_layout.addWidget(utility_card, 1)

    def _create_actions(self) -> None:
        menu_file = self.menuBar().addMenu("文件")
        menu_view = self.menuBar().addMenu("视图")
        menu_translate = self.menuBar().addMenu("翻译")
        menu_summary = self.menuBar().addMenu("摘要")
        menu_settings = self.menuBar().addMenu("设置")
        menu_help = self.menuBar().addMenu("帮助")

        self.open_action = QAction("打开文档", self)
        self.open_action.setShortcut(QKeySequence.Open)
        self.open_action.triggered.connect(self.open_document_dialog)
        menu_file.addAction(self.open_action)

        self.export_translation_action = QAction("导出当前译文", self)
        self.export_translation_action.triggered.connect(self.export_current_translation)
        menu_file.addAction(self.export_translation_action)

        self.exit_action = QAction("退出", self)
        self.exit_action.triggered.connect(self.close)
        menu_file.addAction(self.exit_action)

        self.zoom_in_action = QAction("放大", self)
        self.zoom_in_action.setShortcut(QKeySequence.ZoomIn)
        self.zoom_in_action.triggered.connect(self.pdf_view.zoom_in)
        menu_view.addAction(self.zoom_in_action)

        self.zoom_out_action = QAction("缩小", self)
        self.zoom_out_action.setShortcut(QKeySequence.ZoomOut)
        self.zoom_out_action.triggered.connect(self.pdf_view.zoom_out)
        menu_view.addAction(self.zoom_out_action)

        self.fit_width_action = QAction("适合宽度", self)
        self.fit_width_action.triggered.connect(self.pdf_view.fit_width)
        menu_view.addAction(self.fit_width_action)

        menu_view.addSeparator()
        self.panel_narrow_action = QAction("右侧面板：窄", self)
        self.panel_narrow_action.triggered.connect(lambda: self.set_right_panel_width(360))
        menu_view.addAction(self.panel_narrow_action)

        self.panel_medium_action = QAction("右侧面板：中", self)
        self.panel_medium_action.triggered.connect(lambda: self.set_right_panel_width(460))
        menu_view.addAction(self.panel_medium_action)

        self.panel_wide_action = QAction("右侧面板：宽", self)
        self.panel_wide_action.triggered.connect(lambda: self.set_right_panel_width(580))
        menu_view.addAction(self.panel_wide_action)

        self.panel_custom_action = QAction("自定义右侧面板宽度...", self)
        self.panel_custom_action.triggered.connect(self.set_right_panel_width_dialog)
        menu_view.addAction(self.panel_custom_action)

        menu_view.addSeparator()
        self.toggle_theme_action = QAction("切换浅色/深色主题", self)
        self.toggle_theme_action.triggered.connect(self.toggle_theme)
        menu_view.addAction(self.toggle_theme_action)

        self.text_translator_action = QAction("打开文本翻译器", self)
        self.text_translator_action.triggered.connect(self.open_text_translator)
        menu_translate.addAction(self.text_translator_action)

        self.prompt_manager_action = QAction("管理翻译风格 / 预设 Agent", self)
        self.prompt_manager_action.triggered.connect(self.open_prompt_manager)
        menu_translate.addAction(self.prompt_manager_action)

        menu_translate.addSeparator()
        self.auto_translate_action = QAction("选中后自动翻译", self, checkable=True)
        self.auto_translate_action.setChecked(True)
        self.auto_translate_action.toggled.connect(self.auto_translate_check.setChecked)
        self.auto_translate_check.toggled.connect(self.auto_translate_action.setChecked)
        menu_translate.addAction(self.auto_translate_action)

        self.full_translate_action = QAction("全文翻译并导出", self)
        self.full_translate_action.triggered.connect(self.translate_full_document)
        menu_translate.addAction(self.full_translate_action)

        self.page_translate_action = QAction("翻译当前页/当前视图文本", self)
        self.page_translate_action.triggered.connect(self.translate_current_page)
        menu_translate.addAction(self.page_translate_action)

        self.clear_translation_action = QAction("清空右侧翻译", self)
        self.clear_translation_action.triggered.connect(lambda: self.translation_edit.clear())
        menu_translate.addAction(self.clear_translation_action)

        self.summary_action = QAction("生成速读摘要", self)
        self.summary_action.triggered.connect(self.generate_summary)
        menu_summary.addAction(self.summary_action)

        self.export_summary_action = QAction("导出摘要", self)
        self.export_summary_action.triggered.connect(self.export_summary)
        menu_summary.addAction(self.export_summary_action)

        self.api_settings_action = QAction("API 设置", self)
        self.api_settings_action.triggered.connect(self.open_api_settings)
        menu_settings.addAction(self.api_settings_action)

        self.about_action = QAction("关于", self)
        self.about_action.triggered.connect(self.show_about)
        menu_help.addAction(self.about_action)

        toolbar = QToolBar("主工具栏")
        toolbar.setMovable(False)
        toolbar.setIconSize(toolbar.iconSize())
        self.addToolBar(toolbar)
        toolbar.addAction(self.open_action)
        toolbar.addAction(self.text_translator_action)
        toolbar.addSeparator()
        toolbar.addAction(self.zoom_in_action)
        toolbar.addAction(self.zoom_out_action)
        toolbar.addAction(self.fit_width_action)
        toolbar.addSeparator()
        toolbar.addAction(self.full_translate_action)
        toolbar.addAction(self.summary_action)
        toolbar.addSeparator()
        toolbar.addAction(self.api_settings_action)

    def _restore_settings(self) -> None:
        self.source_lang_combo.setCurrentText(self.settings.value("source_lang", "自动识别"))
        self.target_lang_combo.setCurrentText(self.settings.value("target_lang", "中文"))
        self.refresh_style_combo(self.settings.value("translation_style", "通用忠实翻译"))
        self.auto_translate_check.setChecked(self.settings.value("auto_translate", "true") == "true")
        sizes_text = self.settings.value("splitter_sizes", "")
        if isinstance(sizes_text, str) and "," in sizes_text:
            try:
                left, right = [int(x) for x in sizes_text.split(",", 1)]
                if left > 100 and right > 200:
                    QTimer.singleShot(0, lambda: self.splitter.setSizes([left, right]))
            except Exception:
                pass

    def _save_runtime_settings(self) -> None:
        self.settings.setValue("source_lang", self.source_lang_combo.currentText())
        self.settings.setValue("target_lang", self.target_lang_combo.currentText())
        self.settings.setValue("translation_style", self.style_combo.currentText())
        self.settings.setValue("auto_translate", "true" if self.auto_translate_check.isChecked() else "false")
        self.settings.setValue("dark_mode", "true" if self.dark_mode else "false")
        sizes = self.splitter.sizes()
        if len(sizes) >= 2:
            self.settings.setValue("splitter_sizes", f"{sizes[0]},{sizes[1]}")

    # ---------------- prompt/style helpers ----------------
    def refresh_style_combo(self, selected: str = "") -> None:
        """Refresh the style combo after users add/edit prompt presets."""
        if not hasattr(self, "style_combo"):
            return
        current = selected or self.style_combo.currentText()
        self.style_combo.blockSignals(True)
        self.style_combo.clear()
        self.style_combo.addItems(list(load_prompt_presets(self.settings).keys()))
        self.style_combo.blockSignals(False)
        index = self.style_combo.findText(current)
        if index < 0:
            index = self.style_combo.findText("通用忠实翻译")
        if index >= 0:
            self.style_combo.setCurrentIndex(index)

    def current_style_prompt(self) -> str:
        """Return the prompt attached to the currently selected translation style/agent."""
        return load_prompt_presets(self.settings).get(self.style_combo.currentText(), "")

    def open_prompt_manager(self) -> None:
        dialog = PromptPresetDialog(self, self.settings)
        dialog.exec_()
        self.refresh_style_combo(self.style_combo.currentText())
        self.log("翻译风格/预设 Agent 已刷新。")

    def open_text_translator(self) -> None:
        dialog = TextTranslationDialog(self, self.settings)
        dialog.exec_()
        self.refresh_style_combo(self.settings.value("translation_style", self.style_combo.currentText()))

    # ---------------- document operations ----------------
    def open_document_dialog(self) -> None:
        last_dir = self.settings.value("last_dir", str(Path.home()))
        filter_text = "文档 (*.pdf *.txt *.md *.docx *.epub);;PDF (*.pdf);;文本 (*.txt *.md);;Word (*.docx);;EPUB (*.epub)"
        path, _ = QFileDialog.getOpenFileName(self, "打开文档", last_dir, filter_text)
        if path:
            self.open_document(path)

    def open_document(self, path: str | Path) -> None:
        p = Path(path)
        if not p.exists():
            QMessageBox.warning(self, "文件不存在", str(p))
            return
        if p.suffix.lower() not in SUPPORTED_EXTENSIONS:
            QMessageBox.warning(self, "格式不支持", f"暂不支持 {p.suffix} 文件。")
            return
        try:
            self.settings.setValue("last_dir", str(p.parent))
            self.current_file = p
            self.loaded_doc = load_document_text(p)
            self.setWindowTitle(f"AI 文档阅读翻译器 - {p.name}")
            self.selected_text_edit.clear()
            self.translation_edit.clear()
            self.summary_edit.clear()
            self.translation_progress.hide()
            if p.suffix.lower() == ".pdf":
                self.reader_stack.setCurrentWidget(self.pdf_view)
                self.pdf_view.load_pdf(p)
            else:
                self.reader_stack.setCurrentWidget(self.text_view)
                self.pdf_view.clear()
                self.text_view.load_html(self.loaded_doc.html_text or self.loaded_doc.text)
            self.log(f"已打开：{p}")
            self.status_bar.showMessage("文档已打开。划选文字即可自动翻译。")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "打开失败", f"无法打开文档：\n{exc}")
            self.log(f"打开失败：{exc}")

    def get_document_text(self) -> str:
        if self.loaded_doc:
            return self.loaded_doc.text
        return ""

    # ---------------- selection auto translation ----------------
    def on_text_selected(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self.current_selected_text = text
        self.selected_text_edit.setPlainText(text)
        self.status_bar.showMessage(f"已选中 {len(text)} 个字符，准备自动翻译。")
        if self.auto_translate_check.isChecked():
            self.start_auto_translation(text)

    def get_api_config(self) -> APIConfig:
        return api_config_from_settings(self.settings)

    def start_auto_translation(self, text: str) -> None:
        config = self.get_api_config()
        if not config.api_key.strip():
            self.translation_edit.setPlainText("尚未配置 API Key。请打开“设置 > API 设置”，填写 DeepSeek/OpenAI-compatible 接口信息后再使用自动翻译。")
            return
        self.translate_seq += 1
        seq = self.translate_seq
        self.translation_edit.setPlainText("正在自动翻译当前选中文本……")
        self.translation_progress.setRange(0, 0)
        self.translation_progress.show()

        def task() -> tuple[int, str]:
            result = translate_text(
                text,
                self.target_lang_combo.currentText(),
                self.source_lang_combo.currentText(),
                config,
                style_instruction=self.current_style_prompt(),
            )
            return seq, result

        thread = WorkerThread(task)
        thread.finished_ok.connect(self._on_auto_translation_ok)
        thread.failed.connect(self._on_auto_translation_failed)
        self._track_thread(thread)
        thread.start()

    def _on_auto_translation_ok(self, payload: object) -> None:
        try:
            seq, result = payload  # type: ignore[misc]
        except Exception:
            return
        if int(seq) != self.translate_seq:
            return
        self.translation_progress.hide()
        self.translation_progress.setRange(0, 100)
        self.last_translation = str(result)
        self.translation_edit.setPlainText(self.last_translation)
        QApplication.beep()
        self.status_bar.showMessage("自动翻译完成。")

    def _on_auto_translation_failed(self, error: str) -> None:
        self.translation_progress.hide()
        self.translation_progress.setRange(0, 100)
        self.translation_edit.setPlainText(f"翻译失败：\n{error}")
        self.status_bar.showMessage("翻译失败。")
        self.log(f"翻译失败：{error}")

    # ---------------- menu actions ----------------
    def translate_current_page(self) -> None:
        if self.reader_stack.currentWidget() is self.pdf_view:
            text = self.pdf_view.get_current_page_text()
        else:
            text = self.text_view.toPlainText()
        if not text.strip():
            QMessageBox.information(self, "无内容", "当前页或当前视图没有可翻译文本。")
            return
        self.on_text_selected(text[:6000])

    def translate_full_document(self) -> None:
        text = self.get_document_text()
        if not text.strip():
            QMessageBox.information(self, "无内容", "请先打开一个包含文本的文档。")
            return
        if not self.get_api_config().api_key.strip():
            QMessageBox.warning(self, "缺少 API Key", "全文翻译需要在线模型，请先打开“设置 > API 设置”填写 API Key。")
            return
        default_name = (self.current_file.stem if self.current_file else "translated") + "_translated.txt"
        default_path = str((self.current_file.parent if self.current_file else Path.home()) / default_name)
        save_path, _ = QFileDialog.getSaveFileName(self, "保存全文译文", default_path, "Word (*.docx);;Markdown (*.md);;Text (*.txt)")
        if not save_path:
            return

        progress = QProgressDialog("正在全文翻译……", "取消", 0, 100, self)
        progress.setWindowTitle("全文翻译")
        progress.setWindowModality(Qt.WindowModal)
        progress.setValue(0)

        thread_holder: dict[str, WorkerThread] = {}

        def task() -> str:
            thread = thread_holder["thread"]

            def progress_cb(done: int, total: int) -> None:
                thread.progress.emit(done, total)

            return translate_long_text(
                text,
                self.target_lang_combo.currentText(),
                self.source_lang_combo.currentText(),
                self.get_api_config(),
                style_instruction=self.current_style_prompt(),
                progress_callback=progress_cb,
                should_cancel=thread.is_cancelled,
            )

        thread = WorkerThread(task)
        thread_holder["thread"] = thread

        def on_progress(done: int, total: int) -> None:
            value = int(done / max(1, total) * 100)
            progress.setValue(value)
            progress.setLabelText(f"正在全文翻译：{done}/{total}")

        def on_ok(result: object) -> None:
            progress.close()
            save_text(save_path, str(result))
            self.log(f"全文翻译已保存：{save_path}")
            QMessageBox.information(self, "完成", f"全文译文已保存：\n{save_path}")

        def on_fail(error: str) -> None:
            progress.close()
            QMessageBox.warning(self, "全文翻译失败", error)
            self.log(f"全文翻译失败：{error}")

        progress.canceled.connect(thread.cancel)
        thread.progress.connect(on_progress)
        thread.finished_ok.connect(on_ok)
        thread.failed.connect(on_fail)
        self._track_thread(thread)
        thread.start()
        progress.show()

    def generate_summary(self) -> None:
        text = self.get_document_text()
        if not text.strip():
            QMessageBox.information(self, "无内容", "请先打开文档。")
            return
        config = self.get_api_config()
        self.tabs.setCurrentWidget(self.summary_edit)
        self.summary_edit.setPlainText("正在生成速读摘要……")
        use_api = bool(config.api_key.strip())

        def task() -> str:
            if use_api:
                return summarize_with_api(text, config, self.target_lang_combo.currentText())
            return local_summary(text)

        thread = WorkerThread(task)
        thread.finished_ok.connect(lambda result: self._on_summary_ok(str(result), use_api))
        thread.failed.connect(lambda error: self._on_summary_failed(error))
        self._track_thread(thread)
        thread.start()

    def _on_summary_ok(self, result: str, used_api: bool) -> None:
        self.summary_edit.setPlainText(result)
        self.status_bar.showMessage("速读摘要已生成。" + ("" if used_api else "（本地摘要，无需 API）"))
        self.log("速读摘要已生成。")

    def _on_summary_failed(self, error: str) -> None:
        self.summary_edit.setPlainText(f"摘要失败：\n{error}\n\n已回退为本地摘要：\n{local_summary(self.get_document_text())}")
        self.log(f"摘要 API 失败，已回退本地摘要：{error}")

    def export_current_translation(self) -> None:
        content = self.translation_edit.toPlainText().strip()
        if not content:
            QMessageBox.information(self, "无译文", "当前没有可导出的译文。")
            return
        default = str(Path.home() / "selected_translation.txt")
        path, _ = QFileDialog.getSaveFileName(self, "导出当前译文", default, "Word (*.docx);;Markdown (*.md);;Text (*.txt)")
        if path:
            save_text(path, content)
            self.status_bar.showMessage(f"译文已导出：{path}")

    def export_summary(self) -> None:
        content = self.summary_edit.toPlainText().strip()
        if not content:
            QMessageBox.information(self, "无摘要", "当前没有可导出的摘要。")
            return
        default = str(Path.home() / "summary.md")
        path, _ = QFileDialog.getSaveFileName(self, "导出摘要", default, "Markdown (*.md);;Text (*.txt);;Word (*.docx)")
        if path:
            save_text(path, content)
            self.status_bar.showMessage(f"摘要已导出：{path}")

    def copy_translation(self) -> None:
        content = self.translation_edit.toPlainText().strip()
        if content:
            QApplication.clipboard().setText(content)
            self.status_bar.showMessage("译文已复制到剪贴板。")

    def open_api_settings(self) -> None:
        dialog = APISettingsDialog(self, self.settings)
        if dialog.exec_() == QDialog.Accepted:
            self.status_bar.showMessage("API 设置已保存。")
            self.log("API 设置已保存。")

    def toggle_theme(self) -> None:
        self.dark_mode = not self.dark_mode
        self._apply_theme()

    def set_right_panel_width(self, width: int) -> None:
        width = max(320, min(760, int(width)))
        total = max(900, sum(self.splitter.sizes()))
        left = max(420, total - width)
        self.splitter.setSizes([left, width])
        self.status_bar.showMessage(f"右侧面板宽度已设置为 {width}px。也可以直接拖动中间分隔条调整。")

    def set_right_panel_width_dialog(self) -> None:
        current_sizes = self.splitter.sizes()
        current_width = current_sizes[1] if len(current_sizes) > 1 else 420
        value, ok = QInputDialog.getInt(
            self,
            "设置右侧面板宽度",
            "请输入右侧面板宽度（320-760 像素）：",
            int(current_width),
            320,
            760,
            10,
        )
        if ok:
            self.set_right_panel_width(value)

    def show_about(self) -> None:
        QMessageBox.information(
            self,
            "关于",
            "AI-PDF 文档阅读与划词翻译器\n\n"
            "核心用法：打开 PDF/TXT/DOCX/EPUB，在阅读区划选文字，右侧自动翻译。\n"
            "支持翻译风格/预设 Agent、速读摘要、全文翻译和结果导出。\n"
            "本工具定位为阅读辅助与文档理解工具，生成内容请结合原文人工校对。",
        )

    # ---------------- drag & settings ----------------
    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if Path(url.toLocalFile()).suffix.lower() in SUPPORTED_EXTENSIONS:
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt override
        for url in event.mimeData().urls():
            path = Path(url.toLocalFile())
            if path.suffix.lower() in SUPPORTED_EXTENSIONS:
                self.open_document(path)
                break

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._save_runtime_settings()
        for thread in self.active_threads:
            if thread.isRunning():
                thread.cancel()
        super().closeEvent(event)

    def _track_thread(self, thread: WorkerThread) -> None:
        self.active_threads.append(thread)
        thread.finished.connect(lambda: self._cleanup_thread(thread))

    def _cleanup_thread(self, thread: WorkerThread) -> None:
        if thread in self.active_threads:
            self.active_threads.remove(thread)
        thread.deleteLater()

    def log(self, message: str) -> None:
        self.log_edit.appendPlainText(message)

    def _apply_theme(self) -> None:
        if self.dark_mode:
            qss = DARK_QSS
        else:
            qss = LIGHT_QSS
        self.setStyleSheet(qss)


LIGHT_QSS = """
QMainWindow, QWidget {
    background: #ffffff;
    color: #253243;
    font-family: "Microsoft YaHei", "Segoe UI", Arial, sans-serif;
    font-size: 10.5pt;
}
QMenuBar {
    background: #ffffff;
    border-bottom: 1px solid #e1e8f0;
    padding: 4px 8px;
}
QMenuBar::item {
    padding: 5px 10px;
    border-radius: 7px;
}
QMenuBar::item:selected, QMenu::item:selected {
    background: #e8f3ff;
    color: #1f5f99;
}
QMenu {
    background: #ffffff;
    border: 1px solid #d7e2ec;
    border-radius: 8px;
    padding: 6px;
}
QMenu::item {
    padding: 7px 28px 7px 16px;
    border-radius: 6px;
}
QToolBar {
    background: #f7fafd;
    border: none;
    border-bottom: 1px solid #e1e8f0;
    spacing: 8px;
    padding: 7px 10px;
}
QToolButton, QPushButton {
    background: #ffffff;
    border: 1px solid #cfdbe8;
    border-radius: 9px;
    padding: 7px 13px;
    color: #24405f;
}
QToolButton:hover, QPushButton:hover {
    background: #e8f3ff;
    border-color: #8abce8;
}
QToolButton:pressed, QPushButton:pressed {
    background: #d6eafa;
}
QWidget#RightPanel {
    background: transparent;
}
QFrame#Card {
    background: #f8fbfe;
    border: 1px solid #dbe6f1;
    border-radius: 16px;
}
QLabel#SectionTitle {
    color: #1f4f7a;
    font-size: 11pt;
    font-weight: 700;
    background: transparent;
}
QLabel#SectionSubTitle {
    color: #697b8f;
    font-size: 9.5pt;
    background: transparent;
}
QPlainTextEdit, QTextEdit, QTextBrowser {
    background: #ffffff;
    border: 1px solid #d7e2ec;
    border-radius: 12px;
    padding: 10px;
    selection-background-color: #acd5f5;
    selection-color: #132f46;
    color: #243444;
    line-height: 1.45;
}
QLineEdit, QComboBox {
    background: #ffffff;
    border: 1px solid #d7e2ec;
    border-radius: 10px;
    padding: 7px 10px;
    color: #243444;
    min-height: 24px;
}
QComboBox::drop-down {
    border: none;
    width: 26px;
}
QComboBox::down-arrow {
    width: 10px;
    height: 10px;
}
QCheckBox {
    background: transparent;
    color: #24405f;
    spacing: 7px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #b8c8d8;
    border-radius: 5px;
    background: #ffffff;
}
QCheckBox::indicator:checked {
    background: #5b9bd5;
    border-color: #5b9bd5;
}
QTabWidget#UtilityTabs::pane {
    border: 1px solid #d7e2ec;
    border-radius: 12px;
    background: #ffffff;
    top: -1px;
}
QTabWidget#UtilityTabs QPlainTextEdit {
    border: none;
    border-radius: 10px;
}
QTabBar::tab {
    background: #eef5fb;
    border: 1px solid #d7e2ec;
    border-bottom: none;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
    padding: 7px 14px;
    margin-right: 3px;
    color: #486176;
}
QTabBar::tab:selected {
    background: #ffffff;
    color: #1f4f7a;
    font-weight: 600;
}
QScrollArea, QStackedWidget#ReaderStack {
    background: #eef3f8;
    border: 1px solid #dbe6f1;
    border-radius: 14px;
}
QSplitter::handle {
    background: #e1eaf3;
    border-radius: 3px;
}
QSplitter::handle:hover {
    background: #bcd8ef;
}
QProgressBar {
    border: 1px solid #d7e2ec;
    border-radius: 8px;
    text-align: center;
    background: #f3f7fb;
    min-height: 13px;
}
QProgressBar::chunk {
    background: #5b9bd5;
    border-radius: 8px;
}
QScrollBar:vertical {
    background: transparent;
    width: 11px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #c8d6e4;
    border-radius: 5px;
    min-height: 32px;
}
QScrollBar::handle:vertical:hover {
    background: #9fbbd5;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar:horizontal {
    background: transparent;
    height: 11px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: #c8d6e4;
    border-radius: 5px;
    min-width: 32px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
QLabel#HintLabel {
    color: #64748b;
}
"""

DARK_QSS = """
QMainWindow, QWidget {
    background: #16202b;
    color: #e8eef5;
    font-family: "Microsoft YaHei", "Segoe UI", Arial, sans-serif;
    font-size: 10.5pt;
}
QMenuBar, QToolBar {
    background: #1d2a37;
    border-bottom: 1px solid #304155;
    padding: 6px;
}
QMenu {
    background: #1d2a37;
    border: 1px solid #304155;
    border-radius: 8px;
    padding: 6px;
}
QMenuBar::item:selected, QMenu::item:selected, QPushButton:hover, QToolButton:hover {
    background: #274e74;
}
QToolButton, QPushButton {
    background: #223244;
    border: 1px solid #496175;
    border-radius: 9px;
    padding: 7px 13px;
    color: #e8eef5;
}
QFrame#Card {
    background: #1d2936;
    border: 1px solid #314153;
    border-radius: 16px;
}
QLabel#SectionTitle {
    color: #c9e6ff;
    font-size: 11pt;
    font-weight: 700;
    background: transparent;
}
QLabel#SectionSubTitle {
    color: #a3b2c2;
    font-size: 9.5pt;
    background: transparent;
}
QPlainTextEdit, QTextEdit, QTextBrowser, QLineEdit, QComboBox {
    background: #111923;
    border: 1px solid #314153;
    border-radius: 12px;
    padding: 9px;
    selection-background-color: #315f8c;
    color: #e8eef5;
}
QCheckBox {
    background: transparent;
    color: #e8eef5;
    spacing: 7px;
}
QTabWidget#UtilityTabs::pane, QScrollArea, QStackedWidget#ReaderStack {
    border: 1px solid #314153;
    border-radius: 14px;
    background: #111923;
}
QTabWidget#UtilityTabs QPlainTextEdit {
    border: none;
}
QTabBar::tab {
    background: #223244;
    border: 1px solid #314153;
    border-bottom: none;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
    padding: 7px 14px;
    margin-right: 3px;
}
QTabBar::tab:selected {
    background: #111923;
    color: #c9e6ff;
    font-weight: 600;
}
QSplitter::handle {
    background: #314153;
    border-radius: 3px;
}
QSplitter::handle:hover {
    background: #3d6b95;
}
QProgressBar {
    border: 1px solid #314153;
    border-radius: 8px;
    text-align: center;
    background: #111923;
}
QProgressBar::chunk {
    background: #5b9bd5;
    border-radius: 8px;
}
QScrollBar:vertical, QScrollBar:horizontal {
    background: transparent;
    margin: 2px;
}
QScrollBar:vertical { width: 11px; }
QScrollBar:horizontal { height: 11px; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #52677b;
    border-radius: 5px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
    height: 0px;
}
"""



def main() -> None:
    app = QApplication(sys.argv)
    app.setOrganizationName(APP_ORG)
    app.setApplicationName(APP_NAME)
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())
