from .locale_ui import set_language, tr
import os
from functools import partial
from json import dumps
from math import ceil
import re

from anki.cards import Card
from anki.collection import SearchNode
from anki.scheduler.v3 import Scheduler as V3Scheduler
from aqt import gui_hooks, mw
from aqt.operations.scheduling import answer_card
from aqt.qt import (
    QAction,
    QApplication,
    QCheckBox,
    QComboBox,
    QCursor,
    QDialog,
    QDialogButtonBox,
    QEvent,
    QFileDialog,
    QListWidget,
    QFormLayout,
    QFont,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QColor,
    QPainter,
    QPainterPath,
    QPoint,
    QProgressBar,
    QRectF,
    QRegion,
    QPushButton,
    QShortcut,
    QKeySequence,
    QKeySequenceEdit,
    QSignalBlocker,
    QSpinBox,
    QTabWidget,
    QTimer,
    QVBoxLayout,
    QWidget,
    Qt,
    qconnect,
)
from aqt.reviewer import Reviewer, V3CardInfo
from aqt.sound import av_player, play_clicked_audio
from aqt.utils import showInfo, tooltip
from aqt.webview import AnkiWebView
from .popup_geometry import POPUP_SIZES, is_click_through, popup_geometry
from .themes import (
    PRESETS, ThemeTab, UI_TOKENS, WebTheme, block_button_stylesheet, block_tokens,
    demo_html, theme_css, ui_stylesheet,
)
from .card_media import ReviewerMediaStyle, render_media_card
from .x11_hotkeys import Hotkeys, parse_shortcut


DEFAULT_POPUP_FOCUS_KEY = "Ctrl+Shift+F6"

TITLE = "OverAnki"
DECK_BUTTON = "overlay-cards-study"
AUTO_KEYS = ("auto_flip", "auto_seconds", "show_flip_progress")


def size_popup(window, config, screen=None):
    window.placement_config = config
    block_theme = config["theme_id"] in ("separated_dark", "separated_light") or (
        config["theme_id"] == "custom" and window.fit_block_layout
    )
    scale = config["window_scale"] / 100
    window.apply_scale(1 if block_theme else scale)
    content_height = window.theme_height if block_theme else None
    screen = screen or QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
    window.full_screen = config["full_screen"]
    if window.full_screen:
        window.frame_timer.stop()
        window.pending_frame = None
        if screen is not None and not window.isFullScreen():
            window.setGeometry(screen.geometry())
        if window.native_full_screen and window.isVisible() and not window.isFullScreen():
            window.release_input_grab()
            window.show_with_backdrop()
        return

    leaving_full_screen = window.isFullScreen()
    if leaving_full_screen:
        window.release_input_grab()
        window.showNormal()
    if screen is None:
        width, height = POPUP_SIZES[config["mode"]]
        window.resize(round(width * scale), content_height or round(height * scale))
        if leaving_full_screen:
            window.start_input_grab()
        return

    frame = popup_geometry(screen.availableGeometry(), config, content_height)

    def fit_frame():
        place_popup_frame(window, frame)

    fit_frame()
    window.frame_timer.stop()
    window.pending_frame = None
    if not window.isVisible() and config["show_titlebar"] and not is_click_through(config):
        window.pending_frame = fit_frame
        window.frame_timer.start(60)
    if leaving_full_screen:
        window.update_backdrops()
        window.start_input_grab()


def place_popup_frame(window, frame):
    handle = window.windowHandle()
    margins = handle.frameMargins() if handle is not None else None
    horizontal = margins.left() + margins.right() if margins else 0
    vertical = margins.top() + margins.bottom() if margins else 0
    window.resize(max(1, frame.width() - horizontal), max(1, frame.height() - vertical))
    window.move(frame.topLeft())


def popup_flags(show_titlebar, click_through=False):
    if click_through:
        return (
            Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.X11BypassWindowManagerHint
        )
    if show_titlebar:
        return (
            Qt.WindowType.Window
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.CustomizeWindowHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
    return (
        Qt.WindowType.Tool
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.FramelessWindowHint
    )


class Backdrop(QWidget):
    def __init__(self, popup, area, dim, urgent):
        flags = (
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if not urgent:
            flags |= Qt.WindowType.WindowTransparentForInput
        elif QApplication.platformName() == "xcb":
            flags |= Qt.WindowType.X11BypassWindowManagerHint
        super().__init__(None, flags)
        self.popup = popup
        self.shade = QColor(0, 0, 0, max(int(urgent), round(255 * dim / 100)))
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setGeometry(area)

    def cover_outside(self, frames):
        offset = QPoint(-self.x(), -self.y())
        blocked = QRegion(self.rect())
        for frame in frames:
            blocked = blocked.subtracted(QRegion(frame.translated(offset)))
        if blocked.isEmpty():
            self.hide()
        else:
            self.setMask(blocked)
            if self.isHidden():
                self.show()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), self.shade)

    def mousePressEvent(self, event):
        event.accept()
        self.popup.raise_()
        self.popup.activateWindow()

    def wheelEvent(self, event):
        event.accept()


class PopupWindow(QDialog):
    native_full_screen = True

    def __init__(self, config):
        super().__init__(None, popup_flags(config["show_titlebar"]))
        self.popup_keys = config.get("popup_keys", {})
        self.focus_toggle = config["toggle_popup_focus"]
        self.keyboard_armed = False
        self.focus_click_through = is_click_through(config)
        self.focus_titlebar = config["show_titlebar"]
        self.focus_reset_timer = QTimer(self)
        self.focus_reset_timer.setSingleShot(True)
        qconnect(self.focus_reset_timer.timeout, self.disarm_popup)
        self.urgent = config["urgent"]
        self.css = theme_css(config)
        self.web_themes = []
        self.theme_controls = None
        self.theme_surface = None
        self.theme_height = None
        self.placement_config = None
        self.theme_size_view = None
        self.original_theme_layout = None
        self.fit_block_layout = False
        self.theme_height_timer = QTimer(self)
        self.theme_height_timer.setInterval(140)
        qconnect(self.theme_height_timer.timeout, self.measure_theme_height)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, self.css is not None)
        self.full_screen = config["full_screen"]
        self.viewed = False
        self.auto_options = tuple(config[key] for key in AUTO_KEYS)
        self.auto_running = False
        self.auto_timer = QTimer(self)
        self.auto_timer.setSingleShot(True)
        qconnect(self.auto_timer.timeout, self.advance_automatically)
        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(50)
        qconnect(self.progress_timer.timeout, self.update_flip_progress)
        self.flip_progress = QProgressBar(self)
        self.flip_progress.setRange(0, 1000)
        self.flip_progress.setTextVisible(False)
        self.flip_progress.setFixedHeight(5)
        self.flip_progress.setToolTip(tr('Время до автоматического показа ответа'))
        self.flip_progress.hide()
        self.dim = config["background_dim"]
        self.backdrops = []
        self.backdrop_screen = None
        self.settings_dialog = None
        self.pause_dimming = False
        self.base_font = self.font()
        self.frame_timer = QTimer(self)
        self.frame_timer.setSingleShot(True)
        self.pending_frame = None
        qconnect(self.frame_timer.timeout, self.adjust_frame)
        self.grabbed_window = None
        self.grab_attempts = 0
        self.grab_timer = QTimer(self)
        self.grab_timer.setInterval(80)
        qconnect(self.grab_timer.timeout, self.try_grab_input)
        if self.urgent:
            release = QShortcut("Ctrl+Shift+F8", self)
            qconnect(release.activated, self.force_close)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not self.urgent)

    def bind_web_theme(self, view):
        if self.css is not None:
            binding = WebTheme(view)
            binding.update(self.css)
            self.web_themes.append(binding)

    def change_css(self, css):
        if self.css == css:
            return
        self.css = css
        for binding in self.web_themes:
            binding.update(css)

    def clear_web_themes(self):
        for binding in self.web_themes:
            binding.update(None)
        self.web_themes.clear()

    def add_controls(self, layout, buttons):
        if self.css is None:
            layout.addLayout(buttons)
            return
        self.theme_controls = QWidget(self)
        self.theme_controls.setObjectName("overlayControls")
        self.theme_controls.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.theme_controls.setLayout(buttons)
        layout.addWidget(self.theme_controls)

    def make_content_layout(self):
        outer = QVBoxLayout(self)
        if self.css is None:
            return outer
        outer.setContentsMargins(0, 0, 0, 0)
        self.theme_surface = QWidget(self)
        self.theme_surface.setObjectName("overlaySurface")
        self.theme_surface.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        outer.addWidget(self.theme_surface)
        return QVBoxLayout(self.theme_surface)

    def configure_auto(self, config):
        options = tuple(config[key] for key in AUTO_KEYS)
        if options != self.auto_options:
            self.auto_options = options
            self.start_auto_countdown()

    def start_auto_countdown(self):
        self.stop_auto_countdown()
        enabled, seconds, show_progress = self.auto_options
        if not enabled or not self.isVisible() or self.isMinimized():
            return
        self.auto_running = True
        self.auto_timer.start(1000 * seconds)
        if show_progress and not self.viewed:
            self.flip_progress.setValue(1000)
            self.flip_progress.show()
            self.progress_timer.start()

    def stop_auto_countdown(self):
        self.auto_running = False
        self.auto_timer.stop()
        self.progress_timer.stop()
        self.flip_progress.hide()

    def update_flip_progress(self):
        remaining = max(0, self.auto_timer.remainingTime())
        self.flip_progress.setValue(round(remaining / self.auto_options[1]))

    def advance_automatically(self):
        self.stop_auto_countdown()
        if self.viewed:
            self.reject()
        else:
            self.flip_automatically()

    def flip_automatically(self):
        raise NotImplementedError

    def style_controls(self, view):
        if self.theme_surface is not None:
            self.theme_size_view = view
            if self.placement_config is not None:
                tokens = block_tokens(self.placement_config["theme_id"])
                if tokens is not None:
                    self.update_control_styles(tokens)
            view.evalWithCallback(UI_TOKENS, self.update_control_styles)

    def update_control_styles(self, tokens):
        if self.placement_config is not None and (
            not isinstance(tokens, list) or len(tokens) != 10 or tokens[8] is not True
        ):
            tokens = block_tokens(self.placement_config["theme_id"]) or tokens
        if not isinstance(tokens, list) or len(tokens) != 10:
            return
        self.setStyleSheet(ui_stylesheet(tokens))
        layout = self.content_layout
        if self.original_theme_layout is None:
            self.original_theme_layout = (layout.contentsMargins(), layout.spacing())
        margins, spacing = self.original_theme_layout
        use_blocks = tokens[8] is True
        layout_changed = self.fit_block_layout != use_blocks
        self.fit_block_layout = use_blocks
        gap = tokens[9]
        if use_blocks:
            gap = round(min(40, max(0, gap))) if isinstance(gap, (float, int)) else 9
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(gap)
            self.theme_height_timer.start()
        else:
            layout.setContentsMargins(margins)
            layout.setSpacing(spacing)
            self.theme_height_timer.stop()
            self.theme_height = None
        if self.theme_controls is not None:
            buttons = self.theme_controls.layout()
            buttons.setContentsMargins(*(0, 0, 0, 0) if use_blocks else (9, 9, 9, 9))
            buttons.setSpacing(gap if use_blocks else -1)
            for index in range(buttons.count()):
                buttons.setStretch(index, 1 if use_blocks else 0)
                button = buttons.itemAt(index).widget()
                if isinstance(button, OverlayButton):
                    button.setStyleSheet(block_button_stylesheet(tokens))
                    button.set_rounded(use_blocks)
        if layout_changed and self.placement_config is not None:
            size_popup(self, self.placement_config, self.screen())

    def measure_theme_height(self):
        if self.isVisible() and not self.isMinimized() and not self.full_screen:
            self.theme_size_view.page().runJavaScript(
                "window.overlayNaturalHeight ?? 0", self.fit_theme_height
            )

    def fit_theme_height(self, measured):
        if (
            not self.theme_height_timer.isActive() or not self.isVisible()
            or self.isMinimized() or self.full_screen or self.placement_config is None
            or not isinstance(measured, (int, float)) or measured <= 0
        ):
            return
        view = self.theme_size_view
        screen = self.screen()
        if screen is None:
            return
        self.content_layout.activate()
        fixed_height = self.frameGeometry().height() - view.height()
        self.theme_height = ceil(measured * view.zoomFactor()) + fixed_height + 1
        frame = popup_geometry(screen.availableGeometry(), self.placement_config, self.theme_height)
        if abs(frame.height() - self.frameGeometry().height()) > 1:
            place_popup_frame(self, frame)

    def apply_scale(self, scale):
        font = QFont(self.base_font)
        if self.base_font.pixelSize() > 0:
            font.setPixelSize(max(1, round(self.base_font.pixelSize() * scale)))
        else:
            font.setPointSizeF(max(1, self.base_font.pointSizeF() * scale))
        self.setFont(font)

    def adjust_frame(self):
        if self.pending_frame is not None and self.isVisible():
            self.pending_frame()
        self.pending_frame = None

    def show_with_backdrop(self):
        self.update_backdrops()
        if self.native_full_screen and self.full_screen:
            self.showFullScreen()
        else:
            self.show()
        self.update_backdrop_mask()
        if self.backdrops:
            self.raise_()
        if self.urgent:
            self.activateWindow()
            self.start_input_grab()
        if not self.auto_running:
            self.start_auto_countdown()
        if self.fit_block_layout:
            self.theme_height_timer.start()

    def start_input_grab(self):
        if (
            self.urgent and QApplication.platformName() == "xcb"
            and self.grabbed_window is None and not self.grab_timer.isActive()
        ):
            self.grab_attempts = 0
            self.grab_timer.start()

    def try_grab_input(self):
        if not self.isVisible() or self.isMinimized():
            self.grab_timer.stop()
            return
        handle = self.windowHandle()
        if handle is not None and handle.setKeyboardGrabEnabled(True):
            if handle.setMouseGrabEnabled(True):
                self.grabbed_window = handle
                self.grab_timer.stop()
                return
            handle.setKeyboardGrabEnabled(False)
        self.grab_attempts += 1
        if self.grab_attempts >= 10:
            self.grab_timer.stop()
            self.force_close()
            tooltip(tr('Anki не удалось захватить ввод. Неотложное окно закрыто.'), parent=mw)

    def release_input_grab(self):
        self.grab_timer.stop()
        if self.grabbed_window is not None:
            self.grabbed_window.setMouseGrabEnabled(False)
            self.grabbed_window.setKeyboardGrabEnabled(False)
            self.grabbed_window = None

    def hideEvent(self, event):
        self.stop_auto_countdown()
        self.theme_height_timer.stop()
        self.release_input_grab()
        super().hideEvent(event)

    def invoke_popup_key(self, callback):
        if not self.focus_toggle or (self.keyboard_armed and self.isActiveWindow()):
            callback()

    def set_focus_click_through(self, transparent):
        geometry, state = self.geometry(), self.windowState()
        self.setWindowFlags(popup_flags(self.focus_titlebar, click_through=transparent))
        self.setGeometry(geometry)
        self.setWindowState(state)
        self.show_with_backdrop()

    def arm_popup(self):
        self.focus_reset_timer.stop()
        if self.focus_click_through:
            self.set_focus_click_through(False)
        self.keyboard_armed = True
        self.raise_()
        self.activateWindow()

    def disarm_popup(self):
        self.focus_reset_timer.stop()
        if self.keyboard_armed:
            self.keyboard_armed = False
            if self.focus_click_through and self.isVisible():
                self.set_focus_click_through(True)

    def event(self, event):
        if event.type() == QEvent.Type.WindowDeactivate and getattr(self, "keyboard_armed", False):
            self.focus_reset_timer.start(0)
        if event.type() == QEvent.Type.WindowBlocked and getattr(self, "grabbed_window", None):
            self.release_input_grab()
            QTimer.singleShot(0, self.force_close)
        return super().event(event)

    def set_titlebar(self, visible):
        click_through = bool(self.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        if click_through:
            return
        geometry = self.geometry()
        state = self.windowState()
        self.release_input_grab()
        self.setWindowFlags(popup_flags(visible))
        self.setGeometry(geometry)
        self.setWindowState(state)
        if self.isMinimized():
            self.show()
        else:
            self.show_with_backdrop()

    def update_backdrops(self):
        self.clear_backdrops()
        if not self.urgent and (self.dim == 0 or self.pause_dimming):
            return
        self.backdrop_screen = self.screen_for_backdrop()
        screens = QApplication.screens() if self.urgent else (self.backdrop_screen,)
        anchor = None
        for screen in screens:
            if screen is None:
                continue
            is_popup_screen = screen == self.backdrop_screen
            backdrop = Backdrop(self, screen.geometry(), self.dim if is_popup_screen else 0, self.urgent)
            self.backdrops.append(backdrop)
            backdrop.cover_outside(self.backdrop_exclusions())
            if is_popup_screen:
                anchor = backdrop.windowHandle()
        if anchor is not None and not self.urgent:
            self.winId()
            self.windowHandle().setTransientParent(anchor)
        if self.isVisible():
            self.raise_()

    def clear_backdrops(self):
        if self.backdrops and (handle := self.windowHandle()) is not None:
            handle.setTransientParent(None)
        for backdrop in self.backdrops:
            backdrop.hide()
            backdrop.deleteLater()
        self.backdrops.clear()
        self.backdrop_screen = None

    def screen_for_backdrop(self):
        return QApplication.screenAt(self.frameGeometry().center()) or self.screen()

    def moveEvent(self, event):
        super().moveEvent(event)
        if (
            self.isVisible()
            and not self.isMinimized()
            and (self.urgent or self.dim)
            and self.screen_for_backdrop() != self.backdrop_screen
        ):
            self.update_backdrops()
        else:
            self.update_backdrop_mask()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_backdrop_mask()

    def backdrop_exclusions(self):
        frames = [self.frameGeometry()]
        if self.settings_dialog is not None and self.settings_dialog.isVisible():
            frames.append(self.settings_dialog.frameGeometry())
        return frames

    def update_backdrop_mask(self):
        if self.isVisible() and not self.isMinimized():
            frames = self.backdrop_exclusions()
            for backdrop in self.backdrops:
                backdrop.cover_outside(frames)

    def set_settings_dialog(self, dialog, pause_dimming=False):
        if self.settings_dialog is not None:
            self.settings_dialog.removeEventFilter(self)
        self.settings_dialog = dialog
        if dialog is not None:
            dialog.installEventFilter(self)
        if self.pause_dimming != pause_dimming:
            self.pause_dimming = pause_dimming
            if self.isVisible() and not self.isMinimized():
                self.update_backdrops()
        else:
            self.update_backdrop_mask()

    def eventFilter(self, watched, event):
        if watched is self.settings_dialog and event.type() in (
            QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide
        ):
            self.update_backdrop_mask()
        return super().eventFilter(watched, event)

    def mark_viewed(self):
        if not self.viewed:
            self.viewed = True
            self.start_auto_countdown()

    def reject(self):
        if not self.urgent or self.viewed:
            super().reject()

    def closeEvent(self, event):
        if self.urgent and not self.viewed:
            event.ignore()
        else:
            super().closeEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() != QEvent.Type.WindowStateChange:
            return
        if self.isMinimized():
            if self.urgent and not self.viewed:
                self.showNormal()
            else:
                self.stop_auto_countdown()
                self.release_input_grab()
                self.clear_backdrops()
        elif event.oldState() & Qt.WindowState.WindowMinimized:
            self.update_backdrops()
            self.start_input_grab()
            self.start_auto_countdown()

    def force_close(self):
        self.viewed = True
        self.reject()


class OverlayButton(QPushButton):
    def __init__(self, text):
        super().__init__(text)
        self.rounded = False

    def set_rounded(self, rounded):
        self.rounded = rounded
        self.update_shape()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_shape()

    def update_shape(self):
        if not self.rounded:
            self.clearMask()
            return
        path = QPainterPath()
        radius = min(20, self.width() / 2, self.height() / 2)
        path.addRoundedRect(QRectF(self.rect()), radius, radius)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))


class RealisticPreview(PopupWindow):
    native_full_screen = False

    def __init__(self, config, answer_button):
        super().__init__({**config, "urgent": False})
        self.setWindowTitle(tr('OverAnki — пример'))
        self.preview_flags = (config["show_titlebar"], False)
        self.answer_button = answer_button
        self.last_answer = None
        if self.css is None:
            self.card = QLabel()
            self.card.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.card.setWordWrap(True)
        else:
            self.card = AnkiWebView(self)
            self.bind_web_theme(self.card)
        self.controls = QHBoxLayout()
        self.reveal = OverlayButton(tr('Показать ответ'))
        qconnect(self.reveal.clicked, lambda: answer_button.setChecked(True))
        self.controls.addWidget(self.reveal)
        self.ratings = []
        for label in (tr('Снова'), tr('Трудно'), tr('Хорошо'), tr('Легко')):
            rating = OverlayButton(label)
            qconnect(rating.clicked, lambda: answer_button.setChecked(False))
            self.controls.addWidget(rating)
            self.ratings.append(rating)
        self.reset = OverlayButton(tr('Показать вопрос'))
        qconnect(self.reset.clicked, lambda: answer_button.setChecked(False))
        self.controls.addWidget(self.reset)
        self.content_layout = self.make_content_layout()
        self.content_layout.addWidget(self.card, 1)
        self.add_controls(self.content_layout, self.controls)
        self.content_layout.addWidget(self.flip_progress)

    def apply_preview(self, config, screen):
        self.placement_config = config
        answer = self.answer_button.isChecked()
        answer_changed = self.viewed != answer
        self.viewed = answer
        if self.css is None:
            self.card.setText(tr('Пример ответа') if answer else tr('Пример карточки'))
        else:
            css_changed = self.css != theme_css(config)
            self.change_css(theme_css(config))
            if self.last_answer != answer:
                first_render = self.last_answer is None
                self.last_answer = answer
                html = demo_html(answer)
                if first_render:
                    self.card.stdHtml(f'<main class="overlay-card-shell">{html}</main>')
                    self.style_controls(self.card)
                else:
                    self.card.evalWithCallback(
                        "document.querySelector('.overlay-card-shell').innerHTML = "
                        f"{dumps(html)}; window.overlayMeasureCard?.()",
                        self.fit_theme_height,
                    )
            elif css_changed:
                self.style_controls(self.card)
        self.reveal.setVisible(not answer)
        self.reset.setVisible(answer and config["mode"] == "preview")
        for rating in self.ratings:
            rating.setVisible(answer and config["mode"] == "review")
        transparent = is_click_through(config)
        show_titlebar = config["show_titlebar"] and not config["full_screen"]
        options = (show_titlebar, transparent)
        if options != self.preview_flags:
            self.preview_flags = options
            self.setWindowFlags(popup_flags(show_titlebar, transparent))
        self.setWindowOpacity(config["opacity_percent"] / 100)
        size_popup(self, config, screen)
        if self.dim != config["background_dim"] or not self.isVisible():
            self.dim = config["background_dim"]
            self.show_with_backdrop()
        if answer_changed:
            self.start_auto_countdown()
        self.configure_auto(config)

    def flip_automatically(self):
        self.answer_button.setChecked(True)

    def apply_scale(self, scale):
        super().apply_scale(scale)
        if self.css is not None:
            self.card.setZoomFactor(scale)

    def cleanup_preview(self):
        if self.css is not None:
            self.clear_web_themes()
            self.card.cleanup()


class CardWindow(PopupWindow):
    def __init__(self, card, config):
        super().__init__(config)
        self.card = card
        self.setWindowTitle(tr(TITLE))
        self.web = AnkiWebView(self)
        self.bind_web_theme(self.web)
        self.show_answer = OverlayButton(tr('Показать ответ'))
        self.dismiss = OverlayButton(tr('Отложить'))
        qconnect(self.show_answer.clicked, self.reveal)
        qconnect(self.dismiss.clicked, self.reject)
        self.buttons = QHBoxLayout()
        self.buttons.addWidget(self.show_answer)
        self.buttons.addWidget(self.dismiss)
        self.content_layout = self.make_content_layout()
        self.content_layout.addWidget(self.web, 1)
        self.add_controls(self.content_layout, self.buttons)
        self.content_layout.addWidget(self.flip_progress)
        close = QShortcut(self.popup_keys.get("8") or "F8", self)
        qconnect(close.activated, partial(self.invoke_popup_key, self.reject))
        self.reveal_shortcut = QShortcut(self.popup_keys.get("7") or "Space", self)
        self.reveal_shortcut.setAutoRepeat(False)
        qconnect(self.reveal_shortcut.activated, partial(self.invoke_popup_key, self.space_pressed))
        if self.urgent:
            self.dismiss.setEnabled(False)

    def show_card(self):
        self.render(self.card.question())
        self.show_with_backdrop()

    def apply_scale(self, scale):
        super().apply_scale(scale)
        if hasattr(self.web, "setZoomFactor"):
            self.web.setZoomFactor(scale)

    def render(self, html):
        render_media_card(self.web, html, self.card.ord)
        self.style_controls(self.web)

    def space_pressed(self):
        self.show_answer.click()

    def flip_automatically(self):
        self.reveal()

    def reveal(self):
        if self.viewed:
            return
        self.render(self.card.answer())
        self.show_answer.setEnabled(False)
        self.dismiss.setText(tr('Закрыть'))
        self.dismiss.setEnabled(True)
        self.mark_viewed()

    def hotkey_actions(self):
        def reveal_answer():
            if self.show_answer.isEnabled():
                self.reveal()

        return {7: reveal_answer, 8: self.reject}


class ScheduledCardWindow(CardWindow):
    def __init__(self, card, queue, config, submit):
        super().__init__(card, config)
        self.setWindowTitle((tr(TITLE) + tr(' — повторение')))
        self.queue = queue
        self.submit = submit
        self.submitting = False
        self.answer_input = QLineEdit()
        self.answer_input.setObjectName("overlayAnswer")
        self.answer_input.setPlaceholderText(tr('Введи ответ'))
        self.content_layout.insertWidget(1, self.answer_input)
        qconnect(self.answer_input.returnPressed, self.reveal)
        self.expected, self.combine = self.typed_answer(card.question())
        self.answer_input.setVisible(self.expected is not None)
        self.reveal_shortcut.setEnabled(self.expected is None)
        self.ratings = []
        self.rating_shortcuts = []
        intervals = mw.col.sched.describe_next_states(queue.states)
        labels = (tr('Снова'), tr('Трудно'), tr('Хорошо'), tr('Легко'))
        for ease, (label, interval) in enumerate(zip(labels, intervals), start=1):
            button = OverlayButton(f"{label}\n{interval}" if mw.col.conf["estTimes"] else label)
            qconnect(button.clicked, partial(self.rate, ease))
            button.hide()
            self.buttons.addWidget(button)
            self.ratings.append(button)
            if key := self.popup_keys.get(str(8 + ease)) or mw.pm.get_answer_key(ease):
                shortcut = QShortcut(key, self)
                shortcut.setAutoRepeat(False)
                shortcut.setEnabled(False)
                qconnect(shortcut.activated, partial(self.invoke_popup_key, partial(self.rate, ease)))
                self.rating_shortcuts.append(shortcut)
        self.web.set_bridge_command(self.on_web_message, self)

    def typed_answer(self, html):
        match = re.search(Reviewer.typeAnsPat, html)
        if match is None:
            return None, True
        field = match[1]
        combine = not field.startswith("nc:")
        field = field.removeprefix("nc:")
        cloze = field.startswith("cloze:")
        note = self.card.note()
        field = field.removeprefix("cloze:")
        if field not in note:
            return None, combine
        expected = note[field]
        if cloze:
            expected = mw.col.extract_cloze_for_typing(expected, self.card.ord + 1)
        return expected or None, combine

    def on_web_message(self, message):
        if message.startswith("play:"):
            play_clicked_audio(message, self.card)

    def show_card(self):
        self.card.start_timer()
        self.render(mw.prepare_card_text_for_display(re.sub(Reviewer.typeAnsPat, "", self.card.question())))
        self.show_with_backdrop()
        if self.expected is not None:
            self.answer_input.setFocus()
        if self.card.autoplay():
            av_player.play_tags(self.card.question_av_tags())

    def reveal(self):
        if self.viewed:
            return
        html = mw.prepare_card_text_for_display(self.card.answer())
        if self.expected is not None:
            result = mw.col.compare_answer(self.expected, self.answer_input.text(), self.combine)
            html = re.sub(Reviewer.typeAnsPat, lambda _: result, html)
        else:
            html = re.sub(Reviewer.typeAnsPat, "", html)
        self.render(html)
        self.answer_input.hide()
        self.show_answer.hide()
        self.dismiss.hide()
        for button in self.ratings:
            button.show()
        for shortcut in self.rating_shortcuts:
            shortcut.setEnabled(True)
        self.reveal_shortcut.setEnabled(True)
        self.mark_viewed()
        if self.card.autoplay():
            av_player.play_tags(self.card.answer_av_tags())

    def space_pressed(self):
        if not self.viewed:
            self.reveal()
        elif mw.pm.spacebar_rates_card():
            self.rate(3)

    def rate(self, ease):
        if not self.viewed or self.submitting:
            return
        self.submitting = True
        self.stop_auto_countdown()
        for button in self.ratings:
            button.setEnabled(False)
        self.submit(self, ease)

    def hotkey_actions(self):
        actions = super().hotkey_actions()
        actions.update({8 + ease: partial(self.rate, ease) for ease in range(1, 5)})
        return actions


class ReviewerWindow(PopupWindow):
    def __init__(self, config):
        super().__init__(config)
        self.setWindowTitle((tr(TITLE) + tr(' — повторение')))
        self.content_layout = self.make_content_layout()
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(0)
        self.normal_panel_limits = (
            mw.bottomWeb.minimumHeight(),
            mw.bottomWeb.maximumHeight(),
        )
        self.views = []
        self.view_zooms = []
        for view in (mw.web, mw.bottomWeb):
            placeholder = QWidget(mw.centralWidget())
            placeholder.setSizePolicy(view.sizePolicy())
            was_hidden = view.isHidden()
            mw.mainLayout.replaceWidget(view, placeholder)
            self.content_layout.addWidget(view, 1 if view is mw.web else 0)
            view.show()
            self.bind_web_theme(view)
            self.views.append((view, placeholder, was_hidden))
            if hasattr(view, "zoomFactor") and hasattr(view, "setZoomFactor"):
                self.view_zooms.append((view, view.zoomFactor()))
        self.content_layout.addWidget(self.flip_progress)

        self.media_style = ReviewerMediaStyle(mw.web)
        self.bottom_timer = QSignalBlocker(mw.bottomWeb.hide_timer)
        self.panel_timer = QTimer(self)
        self.panel_timer.setInterval(150)
        qconnect(self.panel_timer.timeout, self.fit_rating_panel)
        overridden = set()
        for number, callback in self.hotkey_actions().items():
            key = self.popup_keys.get(str(number))
            if key and number != 8:
                shortcut = QShortcut(key, self)
                shortcut.setAutoRepeat(False)
                qconnect(shortcut.activated, partial(self.invoke_popup_key, callback))
                overridden.add(shortcut.key().toString())
                if number > 8 and (original_key := mw.pm.get_answer_key(number - 8)):
                    overridden.add(QKeySequence(original_key).toString())
                elif number == 7:
                    overridden.add("Space")
        overridden.add(QKeySequence(self.popup_keys.get("8") or "F8").toString())
        for original in mw.stateShortcuts:
            if original.key().toString() in overridden:
                continue
            shortcut = QShortcut(original.key(), self)
            shortcut.setAutoRepeat(original.autoRepeat())
            qconnect(shortcut.activated, partial(self.invoke_popup_key, original.activated.emit))
        dismiss = QShortcut(self.popup_keys.get("8") or "F8", self)
        qconnect(dismiss.activated, partial(self.invoke_popup_key, self.reject))

    def restore_views(self):
        self.media_style.close()
        self.panel_timer.stop()
        self.bottom_timer.unblock()
        self.clear_web_themes()
        for view, zoom in self.view_zooms:
            view.setZoomFactor(zoom)
        minimum, maximum = self.normal_panel_limits
        mw.bottomWeb.setMinimumHeight(minimum)
        mw.bottomWeb.setMaximumHeight(maximum)
        for view, placeholder, was_hidden in self.views:
            self.content_layout.removeWidget(view)
            mw.mainLayout.replaceWidget(placeholder, view)
            placeholder.hide()
            placeholder.deleteLater()
            if was_hidden and mw.state == "review":
                view.hide()
            else:
                view.show()
        self.views.clear()

    def apply_scale(self, scale):
        super().apply_scale(scale)
        for view, zoom in self.view_zooms:
            view.setZoomFactor(max(0.25, min(5.0, zoom * scale)))

    def fit_rating_panel(self):
        # Anki can create the rating buttons asynchronously after revealing the answer.
        # Measure the controls themselves so the old web view height cannot clip them.
        mw.bottomWeb.page().runJavaScript(
            "document.getElementById('innertable')?.getBoundingClientRect().bottom",
            self.apply_rating_panel_height,
        )

    def hotkey_actions(self):
        reviewer = mw.reviewer

        def reveal_answer():
            if mw.state == "review" and reviewer.state == "question":
                reviewer.onEnterKey()

        def rate(ease):
            if mw.state == "review" and reviewer.state == "answer":
                reviewer._answerCard(ease)

        actions = {7: reveal_answer, 8: self.reject}
        actions.update({8 + ease: partial(rate, ease) for ease in range(1, 5)})
        return actions

    def apply_rating_panel_height(self, bottom):
        if not self.panel_timer.isActive() or not isinstance(bottom, (int, float)) or bottom <= 0:
            return
        panel = mw.bottomWeb
        height = ceil(bottom * panel.zoomFactor()) + 4
        animation = getattr(panel, "animation", None)
        if animation is not None:
            animation.stop()
        if panel.minimumHeight() != height or panel.maximumHeight() != height:
            panel.setFixedHeight(height)

    def show_card(self):
        self.show_with_backdrop()
        self.style_controls(mw.web)
        self.panel_timer.start()
        self.fit_rating_panel()

    def flip_automatically(self):
        if mw.state != "review":
            return
        if mw.reviewer.state == "question":
            mw.reviewer.onEnterKey()
        elif mw.reviewer.state == "answer":
            self.mark_viewed()


def program_is_running(paths, proc="/proc"):
    executables = {os.path.realpath(path) for path in paths if path}
    if not executables:
        return False
    try:
        with os.scandir(proc) as processes:
            for process in processes:
                if not process.name.isdecimal():
                    continue
                try:
                    if os.readlink(os.path.join(process.path, "exe")) in executables:
                        return True
                except OSError:
                    continue
    except OSError:
        pass
    return False


class Overlay:
    def __init__(self):
        self.window = None
        self.reviewer_window = None
        self.hotkeys = None
        self.seen = set()
        self.study_deck_id = None
        self.overlay_deck_id = None
        self.timer = QTimer(mw)
        self.timer.setSingleShot(True)
        qconnect(self.timer.timeout, self.show_next)
        self.program_timer = QTimer(mw)
        self.program_timer.setInterval(1000)
        self.program_running = False
        qconnect(self.program_timer.timeout, self.check_program)
        gui_hooks.profile_did_open.append(self.start_activation)
        gui_hooks.profile_will_close.append(self.close_profile)
        gui_hooks.state_did_change.append(self.study_state_changed)
        gui_hooks.reviewer_did_answer_card.append(self.reviewer_answered)
        gui_hooks.reviewer_did_show_answer.append(self.reviewer_showed_answer)
        gui_hooks.overview_will_render_content.append(self.render_deck_button)
        gui_hooks.overview_will_render_bottom.append(self.render_stop_button)
        gui_hooks.webview_did_receive_js_message.append(self.handle_deck_button)
        mw.addonManager.setConfigAction(__name__, self.settings)

        set_language(self.config()["ui_language"])
        self.localized_actions = []
        for suffix, callback in (
            (' — настройки…', self.settings),
            (' — показать сейчас', self.show_now),
            (' — убрать поверх других окон', self.dismiss_reviewer),
        ):
            action = QAction(tr(TITLE) + tr(suffix), mw)
            self.localized_actions.append((action, suffix))
            qconnect(action.triggered, callback)
            mw.form.menuTools.addAction(action)
            if callback == self.dismiss_reviewer:
                action.setShortcut("F8")
                mw.addAction(action)
        self.stop_study_action = QAction(tr('Выключить учёбу оверлеем'), mw)
        self.stop_study_action.setVisible(False)
        qconnect(self.stop_study_action.triggered, self.stop_overlay_study)
        mw.form.menuTools.addAction(self.stop_study_action)

    def config(self):
        config = mw.addonManager.getConfig(__name__)
        if config["study_activation"] == "program":
            config["study_activation"] = "selected_deck"
            config["trigger_program_enabled"] = True
        legacy_program = config.pop("trigger_program", "")
        if legacy_program and not config["trigger_programs"]:
            config["trigger_programs"] = [legacy_program]
        previous_flip_seconds = config.pop("flip_seconds", None)
        config.pop("close_seconds", None)
        if previous_flip_seconds is not None:
            config["auto_seconds"] = previous_flip_seconds
        if config["theme_id"] not in PRESETS:
            config["theme_id"] = "default"
        show_deck_button = config.pop("show_deck_button", None)
        follow_study_deck = config.pop("follow_study_deck", None)
        if follow_study_deck:
            config["study_activation"] = "native_button"
        elif show_deck_button:
            config["study_activation"] = "overlay_button"
        if config.get("window_size") == "manual" and config.get("window_width"):
            width, _ = POPUP_SIZES[config["mode"]]
            config["window_scale"] = max(50, min(200, round(100 * config["window_width"] / width)))
        for key in ("window_size", "window_width", "window_height"):
            config.pop(key, None)
        return config

    def start_activation(self):
        config = self.config()
        if mw.col is not None and config["enabled"] and config["trigger_program_enabled"]:
            self.program_timer.start()
            self.check_program()
        else:
            self.program_timer.stop()
            self.program_running = False
        self.schedule()

    def check_program(self):
        if mw.col is None:
            return
        running = program_is_running(self.config()["trigger_programs"])
        if running == self.program_running:
            return
        self.program_running = running
        if not running:
            popup = self.window or self.reviewer_window
            if popup is not None:
                popup.force_close()
        self.schedule()

    def schedule(self):
        self.timer.stop()
        config = self.config()
        activation = "program" if config["trigger_program_enabled"] else config["study_activation"]
        enabled = self.overlay_deck_id is not None if activation == "overlay_button" else config["enabled"]
        if (
            mw.col is not None
            and enabled
            and (activation != "program" or self.program_running)
            and self.window is None
            and self.reviewer_window is None
            and (activation != "native_button" or mw.state == "review")
        ):
            self.timer.start(config["interval_seconds"] * 1000)

    def close_profile(self):
        self.program_timer.stop()
        self.program_running = False
        self.overlay_deck_id = None
        self.stop_study_action.setVisible(False)
        if self.reviewer_window is not None:
            self.reviewer_window.force_close()
        if self.window is not None:
            self.window.force_close()
        self.timer.stop()
        self.seen.clear()
        self.study_deck_id = None

    def study_state_changed(self, _state, old_state):
        if mw.state == "review" and isinstance(self.window, ScheduledCardWindow):
            self.window.force_close()
        if mw.state != "review":
            if self.reviewer_window is not None:
                self.reviewer_window.force_close()
        if mw.col is None or self.config()["trigger_program_enabled"] or self.config()["study_activation"] != "native_button":
            return
        if mw.state == "review":
            deck_id = mw.col.decks.get_current_id()
            if deck_id != self.study_deck_id:
                self.study_deck_id = deck_id
                self.seen.clear()
                if self.window is not None:
                    self.window.force_close()
                self.schedule()
            elif old_state != "review":
                self.schedule()
        elif old_state == "review":
            if self.window is not None:
                self.window.force_close()
            self.timer.stop()

    def deck_button_label(self, deck_id):
        if deck_id == self.overlay_deck_id:
            return tr('Выключить учёбу оверлеем')
        return tr('Учить оверлеем')

    def render_deck_button(self, _overview, content):
        if self.config()["trigger_program_enabled"] or self.config()["study_activation"] != "overlay_button":
            return
        head, ending, tail = content.table.rpartition("</td></tr></table>")
        if not ending:
            return
        deck_id = mw.col.decks.get_current_id()
        button = mw.button(
            f"{DECK_BUTTON}:{deck_id}", self.deck_button_label(deck_id), id=DECK_BUTTON
        )
        content.table = head + f'<div style="margin-top: 6px">{button}</div>' + ending + tail

    def handle_deck_button(self, handled, message, context):
        overview = getattr(mw, "overview", None)
        if (
            handled[0] or not message.startswith(DECK_BUTTON + ":")
            or not (context is overview or getattr(context, "overview", None) is overview)
        ):
            return handled
        if mw.col is None or mw.state != "overview" or self.config()["trigger_program_enabled"] or self.config()["study_activation"] != "overlay_button":
            return (True, None)
        deck_id = mw.col.decks.get_current_id()
        if message != f"{DECK_BUTTON}:{deck_id}":
            return (True, None)
        if deck_id == self.overlay_deck_id:
            self.stop_overlay_study()
        else:
            self.set_overlay_study(deck_id)
            self.update_deck_button()
            self.timer.start(0)
        return (True, None)

    def render_stop_button(self, handler, links):
        if self.overlay_deck_id is not None and mw.col.decks.get_current_id() == self.overlay_deck_id:
            if not mw.col.sched.get_queued_cards().cards:
                links.append(["", f"{DECK_BUTTON}:{self.overlay_deck_id}", tr('Выключить учёбу оверлеем')])
        return handler

    def update_deck_button(self):
        if mw.col is None or mw.state != "overview":
            return
        label = self.deck_button_label(mw.col.decks.get_current_id())
        mw.overview.web.eval(
            f"document.getElementById({dumps(DECK_BUTTON)})?.replaceChildren({dumps(label)})"
        )

    def set_overlay_study(self, deck_id):
        self.overlay_deck_id = deck_id
        self.stop_study_action.setVisible(deck_id is not None)
        self.seen.clear()
        popup = self.window or self.reviewer_window
        if popup is not None:
            popup.force_close()
        self.schedule()

    def stop_overlay_study(self):
        self.set_overlay_study(None)
        self.update_deck_button()

    def settings(self):
        if mw.col is None:
            showInfo(tr('Сначала откройте профиль Anki.'), parent=mw)
            return
        config = self.config()
        dialog = QDialog(mw)
        dialog.setWindowTitle(tr(TITLE))
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        enabled = QCheckBox(tr('Показывать автоматически'))
        enabled.setChecked(config["enabled"])
        activation = QComboBox()
        activation.addItem(tr('По выбранной колоде'), "selected_deck")
        activation.addItem(tr('По обычной кнопке «Учить»'), "native_button")
        activation.addItem(tr('По отдельной кнопке «Учить оверлеем»'), "overlay_button")
        program_enabled = QCheckBox(tr('Запускать обучение при запуске программы'))
        program_enabled.setChecked(config["trigger_program_enabled"])
        programs = QListWidget()
        programs.addItems(config["trigger_programs"])
        programs.setMaximumHeight(100)
        browse_program = QPushButton(tr('Добавить…'))
        remove_program = QPushButton(tr('Удалить'))
        remove_program.setEnabled(False)
        program_row = QWidget()
        program_layout = QVBoxLayout(program_row)
        program_layout.setContentsMargins(0, 0, 0, 0)
        program_layout.addWidget(programs)
        program_buttons = QHBoxLayout()
        program_buttons.addWidget(browse_program)
        program_buttons.addWidget(remove_program)
        program_layout.addLayout(program_buttons)

        def selected_programs():
            return [programs.item(row).text() for row in range(programs.count())]

        def choose_programs():
            paths, _ = QFileDialog.getOpenFileNames(dialog, tr('Выбрать программы'), "/usr/bin")
            existing = {os.path.realpath(path) for path in selected_programs()}
            for path in paths:
                canonical = os.path.realpath(path)
                if canonical not in existing:
                    programs.addItem(path)
                    existing.add(canonical)

        def remove_selected_program():
            row = programs.currentRow()
            if row >= 0:
                programs.takeItem(row)

        qconnect(programs.currentRowChanged, lambda row: remove_program.setEnabled(row >= 0))
        qconnect(browse_program.clicked, choose_programs)
        qconnect(remove_program.clicked, remove_selected_program)
        activation.setCurrentIndex(max(0, activation.findData(config["study_activation"])))
        interval = QSpinBox()
        interval.setRange(5, 86400)
        interval.setSuffix(tr(' сек.'))
        interval.setValue(config["interval_seconds"])
        auto_flip = QCheckBox(tr('Автоматически переворачивать и закрывать'))
        auto_flip.setChecked(config["auto_flip"])
        auto_seconds = QSpinBox()
        auto_seconds.setRange(1, 3600)
        auto_seconds.setSuffix(tr(' сек.'))
        auto_seconds.setValue(config["auto_seconds"])
        auto_seconds.setToolTip(tr('Столько времени показывается вопрос и столько же — ответ.'))
        flip_progress = QCheckBox(tr('Показывать полосу до переворота'))
        flip_progress.setChecked(config["show_flip_progress"])
        auto_settings = QWidget()
        auto_settings.setObjectName("overlayAutoSettings")
        border = dialog.palette().window().color().darker(145).name()
        auto_settings.setStyleSheet(
            f"QWidget#overlayAutoSettings {{ border: 1px solid {border}; border-radius: 6px; }}"
        )
        auto_fields = QFormLayout(auto_settings)
        auto_fields.setContentsMargins(12, 8, 10, 8)
        auto_fields.addRow(tr('Время на каждую сторону'), auto_seconds)
        auto_fields.addRow(flip_progress)
        auto_settings.setVisible(auto_flip.isChecked())
        qconnect(auto_flip.toggled, auto_settings.setVisible)
        opacity = QSpinBox()
        opacity.setRange(20, 100)
        opacity.setSuffix(" %")
        opacity.setValue(config["opacity_percent"])
        click_through = QCheckBox(tr('Игнорировать нажатия мыши'))
        click_through.setChecked(config["click_through"])
        click_through.setToolTip(
            tr('Ctrl+Shift+F7 — показать ответ, Ctrl+Shift+F8 — закрыть, Ctrl+Shift+F9–F12 — оценки. Шапка и рамка скрыты, мышь взаимодействует с приложением под карточкой. Доступно в сеансе X11.')
        )
        if QApplication.platformName() != "xcb" and not config["click_through"]:
            click_through.setEnabled(False)
        titlebar = QCheckBox(tr('Показывать заголовок окна'))
        titlebar.setChecked(config["show_titlebar"])
        titlebar.setToolTip(tr('Системная шапка с кнопками сворачивания и закрытия.'))
        full_screen = QCheckBox("Full screen")
        full_screen.setChecked(config["full_screen"])
        urgent = QCheckBox(tr('Неотложность'))
        urgent.setChecked(config["urgent"])
        urgent.setToolTip(
            tr('В X11 мышь и клавиатура работают только в окне карточки. Ctrl+Shift+F8 — аварийно закрыть окно.')
        )
        dim = QSpinBox()
        dim.setRange(0, 100)
        dim.setSuffix(" %")
        dim.setValue(config["background_dim"])
        position = QComboBox()
        for label, value in (
            (tr('Верхний левый угол'), "top_left"),
            (tr('Верхний правый угол'), "top_right"),
            (tr('Нижний левый угол'), "bottom_left"),
            (tr('Нижний правый угол'), "bottom_right"),
            (tr('По центру'), "center"),
        ):
            position.addItem(label, value)
        position.setCurrentIndex(max(0, position.findData(config["window_position"])))
        scale = QSpinBox()
        scale.setRange(50, 200)
        scale.setSuffix(" %")
        scale.setToolTip(tr('В блоковых темах масштаб меняет ширину, а высота подбирается по содержимому.'))
        scale.setValue(config["window_scale"])
        mode = QComboBox()
        mode.addItem(tr('Простой — просмотр карточек'), "preview")
        mode.addItem(tr('Продвинутый — повторение с оценками'), "review")
        mode.setCurrentIndex(max(0, mode.findData(config["mode"])))
        decks = QComboBox()
        decks.addItem(tr('Все колоды'), None)

        def update_deck_label():
            label = tr('Текущая колода Anki') if mode.currentData() == "review" else tr('Все колоды')
            decks.setItemText(0, label)

        qconnect(mode.currentIndexChanged, update_deck_label)
        update_deck_label()
        for deck in mw.col.decks.all_names_and_ids():
            decks.addItem(deck.name, deck.name)
        selected = decks.findData(config["deck"])
        if selected < 0:
            decks.addItem((str(config['deck']) + tr(' (колода недоступна)')), config["deck"])
            selected = decks.count() - 1
        decks.setCurrentIndex(selected)
        def update_activation_fields():
            decks.setEnabled(program_enabled.isChecked() or activation.currentData() == "selected_deck")
            program_row.setVisible(program_enabled.isChecked())
            enabled.setEnabled(program_enabled.isChecked() or activation.currentData() != "overlay_button")

        qconnect(activation.currentIndexChanged, update_activation_fields)
        qconnect(program_enabled.toggled, update_activation_fields)
        update_activation_fields()
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("Сохранить"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Отмена"))
        qconnect(buttons.rejected, dialog.reject)
        layout = QFormLayout()
        themes = ThemeTab(config)
        show_preview = QCheckBox(tr('Показывать предпросмотр'))
        show_preview.setChecked(True)
        real_preview = None
        answer_sample = QPushButton(tr('Показать пример ответа'))
        answer_sample.setCheckable(True)

        hotkey_tab = QWidget()
        hotkey_layout = QFormLayout(hotkey_tab)
        focus_toggle = QCheckBox(tr("Переключать активацию окна"))
        focus_toggle.setChecked(config["toggle_popup_focus"])
        focus_toggle.setToolTip(tr("Передаёт фокус карточке и обратно."))
        saved_focus_key = config["popup_focus_key"]
        focus_key = QKeySequenceEdit(QKeySequence(
            "" if saved_focus_key == DEFAULT_POPUP_FOCUS_KEY else saved_focus_key
        ))
        focus_key.setMaximumSequenceLength(1)
        hotkey_layout.addRow(focus_toggle)
        hotkey_layout.addRow(tr("Клавиши активации окна"), focus_key)
        hotkey_layout.setRowVisible(focus_key, focus_toggle.isChecked())
        qconnect(focus_toggle.toggled, lambda enabled: hotkey_layout.setRowVisible(focus_key, enabled))
        hotkey_fields = {}
        hotkey_labels = tuple(tr(label) for label in (
            "Показать ответ", "Закрыть окно", "Снова", "Трудно", "Хорошо", "Легко",
        ))
        local_defaults = ["Space", "F8", *(mw.pm.get_answer_key(ease) or "" for ease in range(1, 5))]
        for number, label in enumerate(hotkey_labels, 7):
            field = QKeySequenceEdit(QKeySequence(config.get("popup_keys", {}).get(str(number), "")))
            field.setMaximumSequenceLength(1)
            hotkey_fields[str(number)] = field
            hotkey_layout.addRow(label, field)
        defaults = [tr("Пустое поле сохраняет клавишу по умолчанию."), ""]
        defaults.extend(
            f"{key or '—'} (Ctrl+Shift+F{number}) — {label}"
            for number, (key, label) in enumerate(zip(local_defaults, hotkey_labels), 7)
        )
        defaults.append(f"{DEFAULT_POPUP_FOCUS_KEY} — {tr('Активировать окно карточки или вернуть фокус')}")
        note = QLabel("\n".join(defaults))
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setWordWrap(True)
        hotkey_layout.addRow(note)

        def accept_settings():
            if program_enabled.isChecked():
                paths = selected_programs()
                if not paths or any(not os.path.isabs(path) or not os.path.isfile(path) or not os.access(path, os.X_OK) for path in paths):
                    showInfo(tr('Добавь хотя бы один исполняемый файл. Удали из списка недоступные файлы.'), parent=dialog)
                    return
            keys = [field.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
                    or f"Ctrl+Shift+F{number}" for number, field in hotkey_fields.items()]
            local_keys = [field.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
                          or QKeySequence(default).toString(QKeySequence.SequenceFormat.PortableText)
                          for field, default in zip(hotkey_fields.values(), local_defaults)]
            assigned = [key for key in local_keys if key]
            if len(set(keys)) != len(keys) or len(set(assigned)) != len(assigned):
                showInfo(tr('Назначь разные сочетания для каждого действия.'), parent=dialog)
                return
            if focus_toggle.isChecked():
                if QApplication.platformName() != "xcb" or urgent.isChecked():
                    showInfo(tr("Переключение активации требует X11 и выключенной неотложности."), parent=dialog)
                    return
                focus_sequence = focus_key.keySequence().toString(QKeySequence.SequenceFormat.PortableText) or DEFAULT_POPUP_FOCUS_KEY
                try:
                    parse_shortcut(focus_sequence)
                except OSError as error:
                    showInfo(str(error), parent=dialog)
                    return
                if focus_sequence in assigned:
                    showInfo(tr("Назначь разные сочетания для каждого действия."), parent=dialog)
                    return
            if click_through.isChecked() and not focus_toggle.isChecked():
                try:
                    for key in keys:
                        parse_shortcut(key)
                except OSError as error:
                    showInfo(str(error), parent=dialog)
                    return
            dialog.accept()

        qconnect(buttons.accepted, accept_settings)

        def read_settings():
            return dict(
                toggle_popup_focus=focus_toggle.isChecked(),
                popup_focus_key=focus_key.keySequence().toString(QKeySequence.SequenceFormat.PortableText),
                popup_keys={n: field.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
                            for n, field in hotkey_fields.items()},
                enabled=enabled.isChecked(),
                study_activation=activation.currentData(),
                ui_language=language.currentData(),
                trigger_program_enabled=program_enabled.isChecked(),
                trigger_programs=selected_programs(),
                interval_seconds=interval.value(),
                auto_flip=auto_flip.isChecked(),
                auto_seconds=auto_seconds.value(),
                show_flip_progress=flip_progress.isChecked(),
                opacity_percent=opacity.value(),
                click_through=click_through.isChecked(),
                show_titlebar=titlebar.isChecked(),
                full_screen=full_screen.isChecked(),
                urgent=urgent.isChecked(),
                background_dim=dim.value(),
                window_position=position.currentData(),
                window_scale=scale.value(),
                deck=decks.currentData(),
                mode=mode.currentData(),
                theme_id=themes.theme_id(),
                custom_css=themes.editor.toPlainText(),
            )

        def close_real_preview():
            nonlocal real_preview
            if real_preview is not None:
                real_preview.set_settings_dialog(None)
                real_preview.clear_backdrops()
                real_preview.cleanup_preview()
                real_preview.hide()
                real_preview.deleteLater()
                real_preview = None

        def refresh_preview():
            nonlocal real_preview
            draft = read_settings()
            titlebar.setEnabled(not draft["full_screen"] and not is_click_through(draft))
            position.setEnabled(not draft["full_screen"])
            answer_sample.setEnabled(show_preview.isChecked())
            if not show_preview.isChecked() or not dialog.isVisible():
                close_real_preview()
                if not show_preview.isChecked():
                    answer_sample.setChecked(False)
                return
            if real_preview is not None and (real_preview.css is None) != (draft["theme_id"] == "default"):
                close_real_preview()
            if real_preview is None:
                real_preview = RealisticPreview(draft, answer_sample)
                real_preview.set_settings_dialog(dialog)
                qconnect(real_preview.finished, lambda: show_preview.setChecked(False))
            real_preview.apply_preview(draft, dialog.screen())
            dialog.raise_()

        for control in (opacity, dim, scale, auto_seconds):
            qconnect(control.valueChanged, refresh_preview)
        for control in (position, mode):
            qconnect(control.currentIndexChanged, refresh_preview)
        qconnect(titlebar.toggled, refresh_preview)
        qconnect(full_screen.toggled, refresh_preview)
        qconnect(urgent.toggled, refresh_preview)
        qconnect(auto_flip.toggled, refresh_preview)
        qconnect(flip_progress.toggled, refresh_preview)
        qconnect(click_through.toggled, refresh_preview)
        qconnect(answer_sample.toggled, refresh_preview)
        qconnect(show_preview.toggled, refresh_preview)
        theme_preview_timer = QTimer(dialog)
        theme_preview_timer.setSingleShot(True)
        theme_preview_timer.setInterval(100)
        qconnect(themes.changed, theme_preview_timer.start)
        qconnect(theme_preview_timer.timeout, refresh_preview)
        titlebar.setEnabled(not config["full_screen"] and not is_click_through(config))
        position.setEnabled(not config["full_screen"])
        layout.addRow(enabled)
        layout.addRow(tr('Активация обучения'), activation)
        layout.addRow(program_enabled)
        layout.addRow(program_row)
        layout.addRow(tr('Интервал'), interval)
        layout.addRow(auto_flip)
        layout.addRow(auto_settings)
        layout.addRow(tr('Непрозрачность окна'), opacity)
        layout.addRow(click_through)
        layout.addRow(titlebar)
        layout.addRow(full_screen)
        layout.addRow(urgent)
        layout.addRow(tr('Затемнение фона'), dim)
        layout.addRow(tr('Положение окна'), position)
        layout.addRow(tr('Масштаб окна'), scale)
        layout.addRow(tr('Режим'), mode)
        layout.addRow(tr('Колода'), decks)
        general = QWidget()
        general.setLayout(layout)
        tabs = QTabWidget()
        tabs.addTab(general, tr('Общие'))
        tabs.addTab(themes, tr('CSS-темы'))
        tabs.addTab(hotkey_tab, "Hotkeys")
        other = QWidget()
        other_layout = QFormLayout(other)
        language = QComboBox()
        language.addItem("Русский", "ru")
        language.addItem("English", "en")
        language.setCurrentIndex(max(0, language.findData(config["ui_language"])))
        other_layout.addRow(tr("Язык интерфейса"), language)
        tabs.addTab(other, tr("Прочее"))
        preview_controls = QHBoxLayout()
        preview_controls.addWidget(show_preview)
        preview_controls.addWidget(answer_sample)
        dialog_layout = QVBoxLayout(dialog)
        dialog_layout.addWidget(tabs)
        dialog_layout.addLayout(preview_controls)
        dialog_layout.addWidget(buttons)
        current_popup = self.window or self.reviewer_window
        if current_popup is not None:
            current_popup.set_settings_dialog(dialog, pause_dimming=True)
        initial_preview = QTimer(dialog)
        initial_preview.setSingleShot(True)
        qconnect(initial_preview.timeout, refresh_preview)
        initial_preview.start(0)
        try:
            result = dialog.exec()
        finally:
            initial_preview.stop()
            theme_preview_timer.stop()
            close_real_preview()
            if current_popup is not None and current_popup in (self.window, self.reviewer_window):
                current_popup.set_settings_dialog(None)
        if result == QDialog.DialogCode.Accepted:
            self.apply_settings(config, read_settings())

    def apply_settings(self, previous, changes):
        config = {**previous, **changes}
        popup = self.window or self.reviewer_window
        refresh_keys = ("deck", "mode", "click_through", "urgent", "toggle_popup_focus", "popup_focus_key")
        size_keys = ("window_scale", "window_position", "show_titlebar", "full_screen")
        refresh = any(previous[key] != config[key] for key in refresh_keys)
        refresh = refresh or previous.get("popup_keys", {}) != config.get("popup_keys", {})
        refresh = refresh or (theme_css(previous) is None) != (theme_css(config) is None)
        size_changed = any(previous[key] != config[key] for key in size_keys)
        mw.addonManager.writeConfig(__name__, config)
        if previous["ui_language"] != config["ui_language"]:
            set_language(config["ui_language"])
            for action, suffix in self.localized_actions:
                action.setText(tr(TITLE) + tr(suffix))
            self.stop_study_action.setText(tr("Выключить учёбу оверлеем"))
            self.update_deck_button()
            refresh = True
        trigger_toggled = previous["trigger_program_enabled"] != config["trigger_program_enabled"]
        program_changed = config["trigger_program_enabled"] and any(
            previous[key] != config[key] for key in ("trigger_programs", "enabled")
        )
        if program_changed:
            self.program_running = False
            if popup is not None:
                popup.force_close()
                popup = None
        if trigger_toggled or previous["study_activation"] != config["study_activation"]:
            self.set_overlay_study(None)
            popup = None
            if mw.state == "overview":
                mw.overview.refresh()

        if refresh:
            self.seen.clear()
            if popup is not None:
                popup.force_close()
                QTimer.singleShot(0, self.show_next)
        elif popup is not None:
            popup.placement_config = config
            popup.configure_auto(config)
            popup.change_css(theme_css(config))
            if isinstance(popup, CardWindow):
                popup.style_controls(popup.web)
            elif isinstance(popup, ReviewerWindow):
                popup.style_controls(mw.web)
            if previous["show_titlebar"] != config["show_titlebar"]:
                popup.set_titlebar(config["show_titlebar"])
            popup.setWindowOpacity(config["opacity_percent"] / 100)
            if size_changed:
                size_popup(popup, config)
            if popup.dim != config["background_dim"]:
                popup.dim = config["background_dim"]
                if not popup.isMinimized():
                    popup.update_backdrops()
        self.start_activation()

    def show_now(self):
        self.show_next(manual=True)

    def show_next(self, manual=False):
        if self.window is not None or self.reviewer_window is not None:
            return
        if mw.col is None or QApplication.activeModalWidget() or mw.progress.busy():
            if manual:
                showInfo(tr('Откройте профиль и дождитесь завершения текущей операции.'), parent=mw)
            self.schedule()
            return

        config = self.config()
        activation = "program" if config["trigger_program_enabled"] else config["study_activation"]
        deck = config["deck"]
        if activation == "program" and (
            not config["enabled"] or not program_is_running(config["trigger_programs"])
        ):
            self.check_program()
            return
        if activation == "overlay_button":
            if self.overlay_deck_id is None:
                if manual:
                    showInfo(tr('Откройте колоду и нажмите «Учить оверлеем».'), parent=mw)
                return
            selected = mw.col.decks.get(self.overlay_deck_id, default=False)
            if selected is None:
                self.stop_overlay_study()
                return
            deck = selected["name"]
        elif activation == "native_button":
            if mw.state != "review":
                if manual:
                    showInfo(tr('Откройте колоду в Anki и нажмите «Учить».'), parent=mw)
                return
            deck = mw.col.decks.current()["name"]
        if config["mode"] == "review":
            if activation == "overlay_button":
                self.show_scheduled_card(manual, config)
            else:
                self.show_reviewer(deck, manual, config)
            return

        query = "-is:suspended -is:buried"
        if deck is not None:
            query = mw.col.build_search_string(query, SearchNode(deck=deck))
        ids = mw.col.find_cards(query, order="c.id")
        if not ids:
            if manual:
                showInfo(tr('В выбранных колодах нет доступных карточек.'), parent=mw)
            self.schedule()
            return

        self.seen.intersection_update(ids)
        next_id = next((card_id for card_id in ids if card_id not in self.seen), None)
        if next_id is None:
            self.seen.clear()
            next_id = ids[0]
        window = CardWindow(mw.col.get_card(next_id), config)
        if self.open_card_window(window, config, manual):
            self.seen.add(next_id)

    def open_card_window(self, window, config, manual):
        window.setWindowOpacity(config["opacity_percent"] / 100)
        qconnect(window.finished, self.window_closed)
        self.window = window
        self.timer.stop()
        if not self.prepare_input(window, config, manual):
            return False
        size_popup(window, config)
        window.show_card()
        return True

    def show_scheduled_card(self, manual, config):
        if mw.state not in ("deckBrowser", "overview"):
            self.schedule()
            return
        col = mw.col
        if not isinstance(col.sched, V3Scheduler):
            if manual:
                showInfo(tr('Для продвинутого режима нужен планировщик Anki V3.'), parent=mw)
            self.schedule()
            return
        selected = col.decks.get_current_id()
        try:
            if selected != self.overlay_deck_id:
                col.decks.select(self.overlay_deck_id)
            queue = col.sched.get_queued_cards()
        finally:
            if selected != self.overlay_deck_id:
                col.decks.select(selected)
        if not queue.cards:
            if manual:
                showInfo(tr('В этой колоде сейчас нет карточек для повторения.'), parent=mw)
            self.schedule()
            return

        info = V3CardInfo.from_queue(queue)
        card = Card(col, backend_card=info.top_card().card)
        window = ScheduledCardWindow(card, info, config, self.submit_scheduled_answer)
        self.open_card_window(window, config, manual)

    def submit_scheduled_answer(self, window, ease):
        answer = mw.col.sched.build_answer(
            card=window.card, states=window.queue.states, rating=V3CardInfo.rating_from_ease(ease)
        )

        def done(_changes):
            if self.window is window:
                window.reject()

        def failed(_error):
            if self.window is window:
                window.force_close()
            tooltip(tr('Не удалось сохранить оценку карточки.'), parent=mw)

        answer_card(parent=mw, answer=answer).success(done).failure(failed).run_in_background()

    def show_reviewer(self, deck, manual, config):
        col = mw.col
        deck_id = col.decks.id_for_name(deck) if deck is not None else None
        if deck is not None and deck_id is None:
            if manual:
                showInfo(tr('Выбранная колода недоступна.'), parent=mw)
            self.schedule()
            return

        if mw.state == "review":
            if deck_id is not None and deck_id != col.decks.get_current_id():
                if manual:
                    showInfo(tr('Завершите текущее повторение или откройте выбранную колоду.'), parent=mw)
                self.schedule()
                return
        elif mw.state in ("deckBrowser", "overview"):
            if deck_id is not None:
                col.decks.select(deck_id)
            col.startTimebox()
            mw.moveToState("review")

        if mw.state != "review" or mw.reviewer.card is None:
            if manual:
                showInfo(tr('В этой колоде сейчас нет карточек для повторения.'), parent=mw)
            self.schedule()
            return

        self.timer.stop()
        window = ReviewerWindow(config)
        if mw.reviewer.state == "answer":
            window.mark_viewed()
        window.setWindowOpacity(config["opacity_percent"] / 100)
        self.reviewer_window = window
        qconnect(window.finished, self.reviewer_closed)
        if not self.prepare_input(window, config, manual):
            return
        size_popup(window, config)
        window.show_card()

    def prepare_input(self, window, config, manual):
        if not is_click_through(config) and not window.focus_toggle:
            return True
        try:
            if QApplication.platformName() != "xcb":
                raise OSError(tr('Режим «Игнорировать нажатия мыши» требует сеанс X11.'))
            if window.focus_toggle:
                previous_focus = None

                def toggle_focus():
                    nonlocal previous_focus
                    if not window.isVisible():
                        return
                    if window.keyboard_armed and window.isActiveWindow():
                        window.disarm_popup()
                        self.hotkeys.restore_focus(previous_focus)
                    else:
                        previous_focus = self.hotkeys.focused_window()
                        if previous_focus == int(window.winId()):
                            previous_focus = None
                        window.arm_popup()

                self.hotkeys = Hotkeys(window, {config["popup_focus_key"] or DEFAULT_POPUP_FOCUS_KEY: toggle_focus})
            else:
                self.hotkeys = Hotkeys(window, {window.popup_keys.get(str(n)) or f"Ctrl+Shift+F{n}": action
                                                for n, action in window.hotkey_actions().items()})
        except OSError as error:
            window.reject()
            if manual:
                showInfo(str(error), parent=mw)
            return False
        if is_click_through(config):
            window.setWindowFlags(popup_flags(config["show_titlebar"], click_through=True))
        return True

    def release_hotkeys(self):
        if self.hotkeys is not None:
            self.hotkeys.close()
            self.hotkeys = None

    def reviewer_answered(self, reviewer, _card, _ease):
        if reviewer is mw.reviewer and self.reviewer_window is not None:
            # Let the native reviewer finish moving to the next card first.
            window = self.reviewer_window
            QTimer.singleShot(0, lambda: self.dismiss_answered_window(window))

    def reviewer_showed_answer(self, _card):
        if self.reviewer_window is not None:
            self.reviewer_window.mark_viewed()

    def dismiss_answered_window(self, window):
        if self.reviewer_window is window:
            self.dismiss_reviewer()

    def dismiss_reviewer(self):
        if self.reviewer_window is not None:
            self.reviewer_window.reject()

    def reviewer_closed(self, _result):
        self.release_hotkeys()
        window, self.reviewer_window = self.reviewer_window, None
        window.clear_backdrops()
        window.restore_views()
        window.deleteLater()
        self.schedule()

    def window_closed(self, _result):
        self.release_hotkeys()
        window, self.window = self.window, None
        window.clear_backdrops()
        window.clear_web_themes()
        window.web.cleanup()
        window.deleteLater()
        self.schedule()


overlay = Overlay()
