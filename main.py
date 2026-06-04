import sys
import requests
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                             QHBoxLayout, QPushButton, QFileDialog, QLabel,
                             QTextEdit, QMessageBox, QInputDialog, QToolBar,
                             QAction, QStatusBar, QScrollArea, QLineEdit,
                             QDialog, QFormLayout, QDialogButtonBox)
from PyQt5.QtCore import Qt, QRectF, QThread, pyqtSignal, QSettings, QTimer
from PyQt5.QtGui import QPainter, QPen, QColor, QPixmap, QImage
import fitz  # PyMuPDF

# ----------------------------- 翻译线程（DeepSeek API）---------------------------------
class TranslateThread(QThread):
    finished = pyqtSignal(str)

    def __init__(self, api_url, api_key, text, target_lang="zh"):
        super().__init__()
        self.api_url = api_url
        self.api_key = api_key
        self.text = text
        self.target_lang = target_lang

    def run(self):
        try:
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }
            prompt = f"请将以下文本翻译成{self.target_lang}，只输出翻译结果，不要添加任何额外解释或标点符号（除非原文需要）：\n\n{self.text}"
            payload = {
                "model": "deepseek-chat",
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.3
            }
            response = requests.post(self.api_url, headers=headers, json=payload, timeout=30)
            if response.status_code == 200:
                result = response.json()
                translated = result["choices"][0]["message"]["content"].strip()
                self.finished.emit(translated if translated else "翻译失败：未返回内容")
            else:
                self.finished.emit(f"翻译失败：HTTP {response.status_code}\n{response.text}")
        except Exception as e:
            self.finished.emit(f"翻译异常：{str(e)}")

# ----------------------------- 单页 PDF 组件 ---------------------------------
class PDFPageWidget(QWidget):
    textSelected = pyqtSignal(str, int, object)   # (text, page_num, widget)
    pageClicked = pyqtSignal(int)

    def __init__(self, doc, page_num, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.page_num = page_num
        self.page = doc[page_num]
        self.pixmap = None
        self.scale = 1.0
        self.words = []               # 页面坐标单词列表
        self.screen_words = []        # 屏幕坐标单词列表
        self.sel_start = None
        self.sel_end = None
        self.sel_rect = None          # 当前选择矩形（屏幕坐标）
        self.annotations = []         # 批注区域 [(screen_rect, content), ...]
        self.highlights = []          # 高亮区域 [(screen_rect, annot), ...]
        self.highlight_quads = []     # 查找高亮矩形列表
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.render_page()

    def render_page(self):
        """渲染当前页面到 pixmap，并提取单词、注释信息"""
        if not self.page:
            return
        mat = fitz.Matrix(self.scale, self.scale)
        pix = self.page.get_pixmap(matrix=mat, alpha=False)
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888)
        self.pixmap = QPixmap.fromImage(img)

        # 获取单词（用于划词选择）
        self.words = self.page.get_text("words")
        self.screen_words = []
        for w in self.words:
            x0, y0, x1, y1, word, *_ = w[:8]
            self.screen_words.append((x0 * self.scale, y0 * self.scale,
                                      x1 * self.scale, y1 * self.scale, word))

        # 加载批注和高亮
        self.load_annotations()
        self.load_highlights()

        self.update()
        self.setFixedSize(self.pixmap.width(), self.pixmap.height())

    def load_annotations(self):
        """加载页面中的文本批注（绿色图标）"""
        self.annotations = []
        if not self.page:
            return
        for annot in self.page.annots():
            if annot.type[0] == fitz.PDF_ANNOT_TEXT:
                rect = annot.rect
                screen_rect = QRectF(rect.x0 * self.scale, rect.y0 * self.scale,
                                     (rect.x1 - rect.x0) * self.scale,
                                     (rect.y1 - rect.y0) * self.scale)
                content = annot.info.get("content", "")
                self.annotations.append((screen_rect, content))

    def load_highlights(self):
        """加载页面中的高亮注释（黄色）"""
        self.highlights = []
        if not self.page:
            return
        for annot in self.page.annots():
            if annot.type[0] == fitz.PDF_ANNOT_HIGHLIGHT:
                rect = annot.rect
                screen_rect = QRectF(rect.x0 * self.scale, rect.y0 * self.scale,
                                     (rect.x1 - rect.x0) * self.scale,
                                     (rect.y1 - rect.y0) * self.scale)
                self.highlights.append((screen_rect, annot))

    def resize_for_width(self, target_width):
        """根据目标宽度重新缩放页面"""
        if not self.page:
            return
        rect = self.page.rect
        if rect.width > 0:
            self.scale = target_width / rect.width
            self.render_page()

    def paintEvent(self, event):
        if not self.pixmap:
            return
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self.pixmap)

        # 绘制当前选择矩形（半透明蓝色）
        if self.sel_rect:
            painter.setBrush(QColor(0, 120, 215, 80))
            painter.setPen(QPen(Qt.blue, 1, Qt.SolidLine))
            painter.drawRect(self.sel_rect)

        # 绘制查找高亮（半透明黄色）
        for rect in self.highlight_quads:
            painter.setBrush(QColor(255, 255, 0, 100))
            painter.setPen(QPen(Qt.yellow, 1, Qt.SolidLine))
            painter.drawRect(rect)

    def mousePressEvent(self, event):
        pos = event.pos()
        # 优先检查是否点击了批注图标
        for rect, content in self.annotations:
            if rect.contains(pos):
                QMessageBox.information(self, "批注内容", content)
                return

        # 右键删除高亮（删除后重新渲染页面以刷新显示）
        if event.button() == Qt.RightButton:
            for rect, annot in self.highlights:
                if rect.contains(pos):
                    try:
                        # 从 PDF 中删除注释
                        self.page.delete_annot(annot)
                        # 延迟重新渲染，避免在事件处理中直接渲染导致冲突
                        QTimer.singleShot(0, self.render_page)
                        QMessageBox.information(self, "删除高亮", "已删除该高亮")
                    except Exception as e:
                        QMessageBox.warning(self, "错误", f"删除失败: {str(e)}")
                    return
            return  # 右键未点到高亮，忽略

        # 左键开始划词选择
        if event.button() == Qt.LeftButton:
            self.sel_rect = None   # 清除旧选区
            self.sel_start = event.pos()
            self.sel_end = None
            self.update()
            self.pageClicked.emit(self.page_num)

    def mouseMoveEvent(self, event):
        if self.sel_start and event.buttons() & Qt.LeftButton:
            self.sel_end = event.pos()
            x1 = self.sel_start.x()
            y1 = self.sel_start.y()
            x2 = self.sel_end.x()
            y2 = self.sel_end.y()
            self.sel_rect = QRectF(min(x1, x2), min(y1, y2), abs(x1 - x2), abs(y1 - y2))
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.sel_start and self.sel_end:
            selected_text = self.get_text_in_rect(self.sel_rect)
            if selected_text:
                self.textSelected.emit(selected_text, self.page_num, self)
            # 不清除 sel_rect，让选区矩形保持显示以便用户确认
            self.sel_start = None
            self.sel_end = None
            self.update()

    def get_text_in_rect(self, screen_rect):
        """根据屏幕矩形提取其中的单词文本（按阅读顺序）"""
        if not self.screen_words:
            return ""
        matched = []
        for (x0, y0, x1, y1, word) in self.screen_words:
            if screen_rect.intersects(QRectF(x0, y0, x1 - x0, y1 - y0)):
                matched.append((y0, x0, word))
        matched.sort(key=lambda t: (t[0], t[1]))  # 先按 y，再按 x 排序
        return " ".join([w for _, _, w in matched])

    def get_selection_page_rect(self):
        """将屏幕选择矩形转换为页面坐标（PDF 原始坐标）"""
        if not self.sel_rect:
            return None
        x0 = self.sel_rect.x() / self.scale
        y0 = self.sel_rect.y() / self.scale
        x1 = self.sel_rect.right() / self.scale
        y1 = self.sel_rect.bottom() / self.scale
        # 归一化
        if x1 < x0:
            x0, x1 = x1, x0
        if y1 < y0:
            y0, y1 = y1, y0
        if x1 - x0 > 0.01 and y1 - y0 > 0.01:
            return fitz.Rect(x0, y0, x1, y1)
        return None

    def add_highlight(self):
        """添加高亮注释（基于当前选区）"""
        if not self.page or not self.sel_rect:
            return False
        rect = self.get_selection_page_rect()
        if rect:
            annot = self.page.add_highlight_annot(rect)
            annot.set_colors({"stroke": (1, 1, 0), "fill": (1, 1, 0)})
            annot.update()
            self.render_page()   # 重新渲染以显示新高亮
            return True
        return False

    def add_annotation(self, text=None):
        """添加文本批注（若已选区则置于选区左上角，否则置于页面左上角）"""
        if not self.page:
            return False
        if self.sel_rect:
            point = self.get_selection_page_rect().tl
        else:
            point = fitz.Point(50, 50)
        if text is None:
            text, ok = QInputDialog.getMultiLineText(self, "添加批注", "请输入批注内容：")
            if not ok or not text.strip():
                return False
        annot = self.page.add_text_annot(point, text)
        annot.set_colors({"stroke": (0, 0, 1), "fill": (0, 1, 0)})
        annot.update()
        self.render_page()
        return True

    def clear_selection(self):
        """清除选区矩形"""
        self.sel_rect = None
        self.update()

    def set_search_highlights(self, quads):
        """设置查找高亮矩形列表"""
        self.highlight_quads = quads
        self.update()

# ----------------------------- 多页滚动视图 ---------------------------------
class MultiPagePDFView(QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.doc = None
        self.page_widgets = []
        self.last_selected_widget = None   # 记录最近发出选区的页面
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        # 内容容器（垂直排列所有页面）
        self.container = QWidget()
        self.container.setLayout(QVBoxLayout())
        self.container.layout().setAlignment(Qt.AlignTop)
        self.container.layout().setContentsMargins(0, 0, 0, 0)
        self.container.layout().setSpacing(10)
        self.setWidget(self.container)

        # 查找相关
        self.search_bar = None
        self.search_input = None
        self.all_matches = []          # 所有匹配项 (page_widget, screen_rect)
        self.current_match_index = -1
        self.last_search_text = ""

    def load_document(self, filepath):
        """打开 PDF 文档，创建所有页面"""
        try:
            self.doc = fitz.open(filepath)
        except Exception as e:
            raise e
        self.clear_pages()
        for page_num in range(len(self.doc)):
            page_widget = PDFPageWidget(self.doc, page_num)
            page_widget.textSelected.connect(self.on_text_selected)
            page_widget.pageClicked.connect(self.on_page_clicked)
            self.container.layout().addWidget(page_widget)
            self.page_widgets.append(page_widget)
        self.adjust_page_width()

    def clear_pages(self):
        """清空所有页面"""
        layout = self.container.layout()
        while layout.count():
            child = layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        self.page_widgets.clear()
        self.last_selected_widget = None

    def adjust_page_width(self):
        """根据视口宽度调整所有页面宽度"""
        view_width = self.viewport().width()
        if view_width <= 0:
            return
        for pw in self.page_widgets:
            pw.resize_for_width(view_width)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.adjust_page_width()

    def on_text_selected(self, text, page_num, widget):
        """处理划词选中信号"""
        self.last_selected_widget = widget
        main_win = self.parent().parent()
        if hasattr(main_win, 'on_text_selected_from_view'):
            main_win.on_text_selected_from_view(text)

    def on_page_clicked(self, page_num):
        """点击页面时记录当前活动页面"""
        if 0 <= page_num < len(self.page_widgets):
            self.last_selected_widget = self.page_widgets[page_num]

    def add_highlight_to_last_selected(self):
        """对最后选中的页面添加高亮"""
        if self.last_selected_widget:
            if self.last_selected_widget.sel_rect:
                if self.last_selected_widget.add_highlight():
                    return True
                else:
                    QMessageBox.warning(self, "高亮失败", "选区矩形无效，请重新划选")
                    return False
            else:
                QMessageBox.information(self, "提示", "请先在页面上划选一段文本")
                return False
        else:
            QMessageBox.information(self, "提示", "请先在页面上划选一段文本")
            return False

    def add_annotation_to_last_selected(self):
        """对最后选中的页面添加批注"""
        if self.last_selected_widget:
            return self.last_selected_widget.add_annotation()
        else:
            QMessageBox.information(self, "提示", "请先在页面上划选一段文本或点击页面")
            return False

    def save_document(self, filepath):
        """保存 PDF（包含所有注释）"""
        if self.doc:
            self.doc.save(filepath, garbage=3, deflate=True)
            return True
        return False

    # ------------------ 查找功能 ------------------
    def show_search_bar(self):
        """显示查找栏（Ctrl+F 触发）"""
        if self.search_bar is None:
            self.search_bar = QWidget(self)
            self.search_bar.setStyleSheet("background: #f0f0f0; border: 1px solid #ccc;")
            layout = QHBoxLayout(self.search_bar)
            layout.setContentsMargins(5, 5, 5, 5)
            self.search_input = QLineEdit()
            self.search_input.setPlaceholderText("查找...")
            self.search_input.returnPressed.connect(self.find_next)
            prev_btn = QPushButton("上一个")
            prev_btn.clicked.connect(self.find_prev)
            next_btn = QPushButton("下一个")
            next_btn.clicked.connect(self.find_next)
            close_btn = QPushButton("✖")
            close_btn.setFixedSize(25, 25)
            close_btn.clicked.connect(self.hide_search_bar)
            layout.addWidget(QLabel("查找:"))
            layout.addWidget(self.search_input)
            layout.addWidget(prev_btn)
            layout.addWidget(next_btn)
            layout.addWidget(close_btn)
            self.search_bar.setLayout(layout)
            self.search_bar.setParent(self.viewport())
            self.search_bar.move(10, 10)
            self.search_bar.show()
            self.search_input.setFocus()
        else:
            self.search_bar.show()
            self.search_input.setFocus()

    def hide_search_bar(self):
        """隐藏查找栏并清除高亮"""
        if self.search_bar:
            self.search_bar.hide()
            self.clear_all_highlights()
            self.all_matches.clear()
            self.current_match_index = -1

    def find_next(self):
        """查找下一个"""
        if not self.search_input:
            return
        text = self.search_input.text()
        if not text:
            return
        if text != self.last_search_text:
            self.perform_full_search(text)
        if not self.all_matches:
            QMessageBox.information(self, "查找", f"未找到“{text}”")
            return
        self.current_match_index = (self.current_match_index + 1) % len(self.all_matches)
        self.goto_match(self.current_match_index)

    def find_prev(self):
        """查找上一个"""
        if not self.search_input:
            return
        text = self.search_input.text()
        if not text:
            return
        if text != self.last_search_text:
            self.perform_full_search(text)
        if not self.all_matches:
            QMessageBox.information(self, "查找", f"未找到“{text}”")
            return
        self.current_match_index = (self.current_match_index - 1) % len(self.all_matches)
        self.goto_match(self.current_match_index)

    def perform_full_search(self, text):
        """搜索所有页面，收集匹配矩形并高亮"""
        self.clear_all_highlights()
        self.all_matches.clear()
        self.last_search_text = text
        for page_widget in self.page_widgets:
            page = page_widget.page
            quads = page.search_for(text, quads=True)
            if not quads:
                continue
            screen_rects = []
            for quad in quads:
                try:
                    rect = quad.rect
                    screen_rect = QRectF(rect.x0 * page_widget.scale, rect.y0 * page_widget.scale,
                                         (rect.x1 - rect.x0) * page_widget.scale,
                                         (rect.y1 - rect.y0) * page_widget.scale)
                    screen_rects.append(screen_rect)
                except Exception:
                    continue
            if screen_rects:
                page_widget.set_search_highlights(screen_rects)
                for rect in screen_rects:
                    self.all_matches.append((page_widget, rect))
        self.current_match_index = -1 if not self.all_matches else 0

    def goto_match(self, index):
        """滚动到指定匹配项位置"""
        if index < 0 or index >= len(self.all_matches):
            return
        page_widget, rect = self.all_matches[index]
        global_pos = page_widget.mapTo(self.container, rect.topLeft().toPoint())
        y_pos = global_pos.y()
        self.verticalScrollBar().setValue(max(0, y_pos - 50))

    def clear_all_highlights(self):
        """清除所有查找高亮"""
        for pw in self.page_widgets:
            pw.set_search_highlights([])

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F and event.modifiers() == Qt.ControlModifier:
            self.show_search_bar()
        else:
            super().keyPressEvent(event)

# ----------------------------- 主窗口 ---------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AI PDF 文献阅读器 - 最终稳定版")
        self.setGeometry(100, 100, 1200, 800)

        # 加载保存的 API 配置
        self.settings = QSettings("MyPDFReader", "Settings")
        self.api_url = self.settings.value("api_url", "https://api.deepseek.com/v1/chat/completions")
        self.api_key = self.settings.value("api_key", "")
        self.current_selected_text = ""

        self.create_menu_and_toolbar()
        self.create_central_widget()
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("就绪 | 提示：右键点击高亮区域可删除高亮")

    def create_menu_and_toolbar(self):
        toolbar = QToolBar("工具栏")
        self.addToolBar(toolbar)

        open_action = QAction("打开 PDF", self)
        open_action.triggered.connect(self.open_pdf)
        toolbar.addAction(open_action)

        save_action = QAction("保存 PDF", self)
        save_action.triggered.connect(self.save_pdf)
        toolbar.addAction(save_action)

        highlight_action = QAction("高亮选中区域", self)
        highlight_action.triggered.connect(self.highlight_selection)
        toolbar.addAction(highlight_action)

        annot_action = QAction("添加批注", self)
        annot_action.triggered.connect(self.add_annotation)
        toolbar.addAction(annot_action)

        setting_action = QAction("翻译设置", self)
        setting_action.triggered.connect(self.setup_translation)
        toolbar.addAction(setting_action)

        top_action = QAction("滚动到顶部", self)
        top_action.triggered.connect(self.scroll_to_top)
        toolbar.addAction(top_action)

        bottom_action = QAction("滚动到底部", self)
        bottom_action.triggered.connect(self.scroll_to_bottom)
        toolbar.addAction(bottom_action)

    def create_central_widget(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)

        # 左侧 PDF 视图
        self.pdf_view = MultiPagePDFView()
        layout.addWidget(self.pdf_view, 3)

        # 右侧面板
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)

        # 显示当前选中的文本
        self.selected_text_display = QTextEdit()
        self.selected_text_display.setReadOnly(True)
        self.selected_text_display.setPlaceholderText("划词后选中的文本将显示在此处...")
        self.selected_text_display.setMaximumHeight(200)
        self.selected_text_display.setStyleSheet("""
            QTextEdit {
                font-family: 'Microsoft YaHei', 'SimHei', 'Segoe UI', sans-serif;
                font-size: 12pt;
                line-height: 1.5;
                padding: 8px;
            }
            QTextEdit p, QTextEdit div {
                margin: 8px 0;
            }
        """)
        right_layout.addWidget(QLabel("📌 当前选中的文本"))
        right_layout.addWidget(self.selected_text_display)

        # 翻译按钮和结果
        self.translate_btn = QPushButton("🌐 翻译选中文本")
        self.translate_btn.clicked.connect(self.translate_selected)
        self.translate_result = QTextEdit()
        self.translate_result.setReadOnly(True)
        self.translate_result.setPlaceholderText("翻译结果将显示在这里...")
        self.translate_result.setStyleSheet("""
            QTextEdit {
                font-family: 'Microsoft YaHei', 'SimHei', 'Segoe UI', sans-serif;
                font-size: 12pt;
                line-height: 1.5;
                padding: 8px;
            }
            QTextEdit p, QTextEdit div {
                margin: 8px 0;
            }
        """)
        right_layout.addWidget(QLabel("🤖 AI 翻译 (DeepSeek)"))
        right_layout.addWidget(self.translate_btn)
        right_layout.addWidget(self.translate_result)

        layout.addWidget(right_panel, 1)

    def open_pdf(self):
        filepath, _ = QFileDialog.getOpenFileName(self, "选择 PDF 文件", "", "PDF Files (*.pdf)")
        if filepath:
            try:
                self.pdf_view.load_document(filepath)
                self.current_file = filepath
                self.status_bar.showMessage(f"已打开: {filepath}")
            except Exception as e:
                QMessageBox.critical(self, "错误", f"打开失败: {str(e)}")

    def save_pdf(self):
        if not self.pdf_view.doc:
            QMessageBox.warning(self, "警告", "没有打开的文档")
            return
        save_path, _ = QFileDialog.getSaveFileName(self, "保存 PDF", "", "PDF Files (*.pdf)")
        if save_path:
            if self.pdf_view.save_document(save_path):
                QMessageBox.information(self, "成功", f"已保存到 {save_path}")
            else:
                QMessageBox.critical(self, "错误", "保存失败")

    def highlight_selection(self):
        if self.pdf_view.add_highlight_to_last_selected():
            self.status_bar.showMessage("已添加高亮")

    def add_annotation(self):
        if self.pdf_view.add_annotation_to_last_selected():
            self.status_bar.showMessage("已添加批注")

    def scroll_to_top(self):
        self.pdf_view.verticalScrollBar().setValue(0)

    def scroll_to_bottom(self):
        self.pdf_view.verticalScrollBar().setValue(self.pdf_view.verticalScrollBar().maximum())

    def on_text_selected_from_view(self, text):
        self.current_selected_text = text
        self.selected_text_display.setText(text)
        self.status_bar.showMessage(f"已选中 {len(text)} 个字符")

    def translate_selected(self):
        if not self.current_selected_text.strip():
            QMessageBox.information(self, "提示", "没有选中任何文本，请先在 PDF 上划选文字")
            return
        if not self.api_url or not self.api_key:
            QMessageBox.warning(self, "警告", "请先设置翻译 API（工具栏【翻译设置】）")
            return
        self.translate_result.setText("⏳ 正在调用 DeepSeek 翻译...")
        self.trans_thread = TranslateThread(self.api_url, self.api_key, self.current_selected_text)
        self.trans_thread.finished.connect(self.on_translate_finished)
        self.trans_thread.start()

    def on_translate_finished(self, translated):
        self.translate_result.setText(translated)

    def setup_translation(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("翻译 API 设置 (DeepSeek)")
        layout = QFormLayout(dialog)
        url_edit = QLineEdit(self.api_url)
        key_edit = QLineEdit(self.api_key)
        key_edit.setEchoMode(QLineEdit.Password)
        layout.addRow("API URL:", url_edit)
        layout.addRow("API Key:", key_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec_() == QDialog.Accepted:
            self.api_url = url_edit.text().strip()
            self.api_key = key_edit.text().strip()
            self.settings.setValue("api_url", self.api_url)
            self.settings.setValue("api_key", self.api_key)
            self.status_bar.showMessage("翻译设置已保存")

# ----------------------------- 主程序 ---------------------------------
if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())