from .locale_ui import tr
from json import dumps
import re

from aqt import gui_hooks
from aqt.qt import (
    QColor,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QWebEngineScript,
    Qt,
    pyqtSignal,
    qconnect,
)


BASE_CSS = """
:root {
    --overlay-background: transparent;
    --overlay-text: #f4f2f7;
    --overlay-panel: rgba(26, 26, 30, .94);
    --overlay-accent: #ff44ef;
    --overlay-radius: 14px;
    --overlay-gap: 9px;
    --overlay-button: #343039;
    --overlay-button-text: #ffffff;
    --overlay-controls: var(--overlay-panel);
    --overlay-surface: transparent;
    --overlay-outline: transparent;
    --overlay-button-radius: 7px;
    --overlay-fit-card: 0;
}

html.overlay-themed, html.overlay-themed body {
    background: var(--overlay-background) !important;
    color: var(--overlay-text);
}

html.overlay-themed body {
    margin: 0;
}

html.overlay-themed :is(.overlay-card-shell, #qa) {
    background: transparent !important;
    color: var(--overlay-text) !important;
    display: flow-root;
    box-sizing: border-box;
    margin: 0 auto;
    max-width: 56rem;
    padding: 10px;
    overflow-wrap: break-word;
}

html.overlay-themed :is(.overlay-card-shell, #qa) img {
    max-width: 100%;
    height: auto;
    vertical-align: middle;
}

html.overlay-themed a { color: var(--overlay-accent); }

html.overlay-themed #outer {
    background: var(--overlay-controls);
    border-radius: var(--overlay-radius);
    margin: 2px 10px 6px;
}

html.overlay-themed button {
    background: var(--overlay-button);
    color: var(--overlay-button-text);
    border-radius: var(--overlay-button-radius);
}

html.overlay-auto-fit,
html.overlay-auto-fit body {
    overflow: hidden !important;
}

html.overlay-auto-fit .overlay-fit-content {
    zoom: var(--overlay-fit-scale, 1);
    box-sizing: border-box;
    width: var(--overlay-fit-width, 100%) !important;
    max-width: none !important;
    margin: 0 !important;
}

html.overlay-auto-fit #outer button {
    white-space: nowrap;
}
""".strip()

SPLIT_CSS = """
:root {
    --overlay-fit-card: 1;
    --overlay-controls: transparent;
    --overlay-button: var(--overlay-panel);
    --overlay-button-text: var(--overlay-text);
    --overlay-button-radius: 18px;
}

html.overlay-themed :is(.overlay-card-shell, #qa) {
    padding: 0;
}

html.overlay-themed #outer table {
    width: 100%;
}

html.overlay-themed #outer button {
    width: 100%;
    padding: 7px 10px;
    border: 1px solid transparent;
    border-radius: 999px !important;
    clip-path: inset(0 round 999px);
    appearance: none;
}

/* Каждый отдельный блок карточки получает свою панель. */
html.overlay-themed :is(.overlay-card-shell, #qa) > :is(
    article, section, div, header, footer, p, figure, blockquote, ul, ol, table,
    dl, pre, details, aside, h1, h2, h3, h4, h5, h6, img, picture, audio, video,
    span, svg, canvas
),
html.overlay-themed :is(.overlay-card-shell, #qa):not(:has(> :is(
    article, section, div, header, footer, p, figure, blockquote, ul, ol, table,
    dl, pre, details, aside, h1, h2, h3, h4, h5, h6, img, picture, audio, video,
    span, svg, canvas
))) {
    box-sizing: border-box;
    background: var(--overlay-panel) !important;
    border-radius: var(--overlay-radius);
    margin: 0 0 var(--overlay-gap);
    padding: 12px;
}

html.overlay-themed :is(.overlay-card-shell, #qa) > :is(img, picture, video) {
    display: block;
    width: 100%;
}

html.overlay-themed :is(.overlay-card-shell, #qa) > :is(span, svg, canvas) {
    display: block;
    max-width: 100%;
}

html.overlay-themed :is(.overlay-card-shell, #qa) > :last-child {
    margin-bottom: 0;
}

/* Some note types wrap their fields in one outer element. */
html.overlay-themed :is(.overlay-card-shell, #qa) > :only-of-type:has(
    > :is(section, div, p, figure, img, video) ~ :is(section, div, p, figure, img, video)
):is(section, article, div) {
    background: transparent !important;
    padding: 0;
}
html.overlay-themed :is(.overlay-card-shell, #qa) > :only-of-type:is(section, article, div):has(
    > :is(section, div, p, figure, img, video) ~ :is(section, div, p, figure, img, video)
) > :is(section, div, p, figure, img, video) {
    display: block;
    box-sizing: border-box;
    background: var(--overlay-panel) !important;
    border-radius: var(--overlay-radius);
    margin: 0 0 var(--overlay-gap);
    padding: 12px;
}
html.overlay-themed :is(.overlay-card-shell, #qa) hr {
    border: 0;
    background: transparent;
    height: 1px;
}

""".strip()

LIGHT_CSS = """
:root {
    --overlay-panel: rgba(250, 248, 242, .96);
    --overlay-text: #211c19;
    --overlay-accent: #6339b3;
    --overlay-radius: 18px;
    --overlay-gap: 12px;
}

html.overlay-themed :is(.overlay-card-shell, #qa) :where(
    article, section, div, header, footer, p, span, figure, figcaption, blockquote,
    ul, ol, li, dl, dt, dd, table, td, th, pre, code, details, summary, aside,
    h1, h2, h3, h4, h5, h6, strong, em, b, i, small, sup, sub
) {
    color: var(--overlay-text) !important;
}
""".strip() + "\n\n" + SPLIT_CSS

GLASS_CSS = """
:root {
    --overlay-surface: rgba(20, 25, 32, .54);
    --overlay-outline: rgba(237, 247, 255, .22);
    --overlay-controls: transparent;
    --overlay-text: #fff;
    --overlay-accent: #b8dbff;
    --overlay-button: rgba(255, 255, 255, .12);
    --overlay-button-text: #fff;
    --overlay-radius: 20px;
}

html.overlay-themed :is(.overlay-card-shell, #qa) {
    padding: 20px;
}
""".strip()

PRESETS = {
    "default": ("Стандартная Anki", "Оформление карточек и кнопок Anki.", ""),
    "separated_dark": (
        "Тёмные блоки",
        "Тёмные скруглённые секции, яркий акцент и прозрачные промежутки между блоками.",
        SPLIT_CSS,
    ),
    "separated_light": (
        "Светлые блоки",
        "Светлые скруглённые секции и прозрачные промежутки.",
        LIGHT_CSS,
    ),
    "glass": (
        "Матовое стекло",
        "Одна полупрозрачная тёмная панель со скруглёнными углами и тонкой обводкой.",
        GLASS_CSS,
    ),
    "custom": (
        "Свой CSS",
        "Правь CSS и проверяй изменения в открытом окне-примере.",
        "",
    ),
}

DEMO_MEDIA = """
<svg viewBox="0 0 320 104" role="img" aria-label="Пример иллюстрации">
  <defs><linearGradient id="overlay-demo-sky" x2="0" y2="1">
    <stop stop-color="#abd6d3"/><stop offset="1" stop-color="#ede1b7"/>
  </linearGradient></defs>
  <rect width="320" height="104" fill="url(#overlay-demo-sky)"/>
  <circle cx="243" cy="34" r="16" fill="#fff2b2"/>
  <path d="M0 104V84l69-54 75 65 55-36 65 45Z" fill="#49746d"/>
  <path d="M105 104l65-29 32 18 39-20 79 31Z" fill="#719e7e"/>
</svg>
"""

DEMO_CSS = """
<style>
.overlay-demo-heading, .overlay-demo-example {
    color: var(--overlay-accent);
    text-align: center;
}
.overlay-demo-heading { font-size: 1.5em; }
.overlay-demo-media { text-align: center; }
.overlay-demo-media svg { width: 100%; border-radius: 8px; }
</style>
"""


def demo_html(answer):
    if not answer:
        return DEMO_CSS + '<section class="overlay-demo-heading">' + tr('Что такое горизонт?') + '</section>'
    return DEMO_CSS + (
        '<section><h2 class="overlay-demo-heading">' + tr('Горизонт') + '</h2>'
        '<p>' + tr('Линия, где небо визуально сходится с землёй или водой.') + '</p></section>'
        f'<figure class="overlay-demo-media">{DEMO_MEDIA.replace("Пример иллюстрации", tr("Пример иллюстрации"))}</figure>'
        '<section class="overlay-demo-example">' + tr('Солнце скрылось за горизонтом.') + '</section>'
    )


def theme_css(config):
    theme_id = config["theme_id"]
    if theme_id == "default":
        return None
    css = config["custom_css"] if theme_id == "custom" else PRESETS[theme_id][2]
    return BASE_CSS + "\n\n" + css


FIT_CARD = """
(() => {
    window.overlayCardFit?.();
    const root = document.documentElement;
    if (getComputedStyle(root).getPropertyValue('--overlay-fit-card').trim() !== '1') return;

    root.classList.add('overlay-auto-fit');
    let target = null;
    let frame = 0;
    const resize = new ResizeObserver(queueFit);
    const mutations = new MutationObserver(queueFit);

    function removeFit(element) {
        if (!element) return;
        element.classList.remove('overlay-fit-content');
        element.style.removeProperty('--overlay-fit-scale');
        element.style.removeProperty('--overlay-fit-width');
    }

    function fit() {
        frame = 0;
        const item = document.querySelector('.overlay-card-shell, #qa, #outer');
        if (item !== target) {
            resize.disconnect();
            removeFit(target);
            target = item;
            if (target) {
                target.classList.add('overlay-fit-content');
                resize.observe(target);
            }
        }
        if (!target || innerWidth <= 0 || innerHeight <= 0) return;

        target.style.setProperty('--overlay-fit-scale', '1');
        target.style.setProperty('--overlay-fit-width', `${innerWidth}px`);
        const width = Math.max(target.scrollWidth, 1);
        const height = Math.max(target.offsetHeight, target.scrollHeight, 1);
        const roomY = Math.max(1, innerHeight - Math.max(0, target.offsetTop));
        window.overlayNaturalHeight = target.id === 'outer' ? 0 : height;
        // Anki sizes its rating panel from the table's visual height after fitting its width.
        const scale = Math.min(1, innerWidth / width, target.id === 'outer' ? 1 : roomY / height);
        target.style.setProperty('--overlay-fit-scale', String(scale));
        // Keep every panel at the viewport width while its contents fit vertically.
        target.style.setProperty('--overlay-fit-width', `${innerWidth / scale}px`);
    }

    function queueFit() {
        if (!frame) frame = requestAnimationFrame(fit);
    }

    mutations.observe(document.body, {childList: true, subtree: true, characterData: true});
    window.addEventListener('resize', queueFit);
    document.addEventListener('load', queueFit, true);
    window.overlayMeasureCard = () => {
        if (frame) cancelAnimationFrame(frame);
        fit();
        return window.overlayNaturalHeight ?? 0;
    };
    window.overlayCardFit = () => {
        if (frame) cancelAnimationFrame(frame);
        resize.disconnect();
        mutations.disconnect();
        window.removeEventListener('resize', queueFit);
        document.removeEventListener('load', queueFit, true);
        removeFit(target);
        root.classList.remove('overlay-auto-fit');
        delete window.overlayNaturalHeight;
        delete window.overlayMeasureCard;
        delete window.overlayCardFit;
    };
    fit();
})();
"""


class WebTheme:
    def __init__(self, view):
        self.page = view.page()
        self.old_background = self.page.backgroundColor()
        self.script = None

    def make_transparent(self):
        self.page.setBackgroundColor(QColor(0, 0, 0, 0))

    def update(self, css):
        scripts = self.page.scripts()
        if self.script is not None:
            scripts.remove(self.script)
        if css is None:
            if self.script is not None:
                gui_hooks.theme_did_change.remove(self.make_transparent)
            self.script = None
            self.page.setBackgroundColor(self.old_background)
            self.page.runJavaScript(
                "window.overlayCardFit?.();"
                "document.getElementById('overlay-cards-css')?.remove();"
                "document.documentElement.classList.remove('overlay-themed');"
            )
            return

        if self.script is None:
            gui_hooks.theme_did_change.append(self.make_transparent)
        self.make_transparent()
        source = f"""
        (() => {{
            document.documentElement.classList.add('overlay-themed');
            let node = document.getElementById('overlay-cards-css');
            if (!node) {{
                node = Object.assign(document.createElement('style'), {{id: 'overlay-cards-css'}});
                document.head.append(node);
            }}
            node.textContent = {dumps(css)};
        }})();
        {FIT_CARD}
        """
        self.script = QWebEngineScript()
        self.script.setName("overlay-cards-css")
        self.script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        self.script.setSourceCode(source)
        scripts.insert(self.script)
        self.page.runJavaScript(source)


UI_TOKENS = """
(() => {
    const style = getComputedStyle(document.documentElement);
    const node = document.createElement('div');
    node.style.display = 'none';
    document.body.append(node);
    const color = (name) => {
        node.style.color = style.getPropertyValue(name);
        return getComputedStyle(node).color;
    };
    const tokens = [
        color('--overlay-controls'), color('--overlay-button'), color('--overlay-button-text'),
        color('--overlay-text'), color('--overlay-surface'), color('--overlay-outline'),
        parseFloat(style.getPropertyValue('--overlay-radius')),
        parseFloat(style.getPropertyValue('--overlay-button-radius')),
        style.getPropertyValue('--overlay-fit-card').trim() === '1',
        parseFloat(style.getPropertyValue('--overlay-gap'))
    ];
    node.remove();
    return tokens;
})()
"""


def qt_colors(tokens):
    if not isinstance(tokens, list) or len(tokens) != 10:
        return None
    colors = []
    for token in tokens[:6]:
        channels = re.findall(r"[\d.]+", token) if isinstance(token, str) else []
        if len(channels) not in (3, 4) or not all(part.isdigit() for part in channels[:3]):
            return None
        red, green, blue = (min(255, int(part)) for part in channels[:3])
        alpha = min(255, round(255 * float(channels[3]))) if len(channels) == 4 else 255
        colors.append(f"rgba({red}, {green}, {blue}, {alpha})")
    return colors


def ui_stylesheet(tokens):
    colors = qt_colors(tokens)
    if colors is None:
        return ""
    controls, button, button_text, text, panel, outline = colors
    radius = tokens[6] if isinstance(tokens[6], (int, float)) else 14
    radius = int(min(80, max(0, radius)))
    button_radius = tokens[7] if isinstance(tokens[7], (int, float)) else 7
    button_radius = int(min(80, max(0, button_radius)))
    button_size = "min-height: 20px; padding: 6px 10px;" if tokens[8] is True else "padding: 5px 9px;"
    return f"""
    QWidget#overlaySurface {{ background: {panel}; border: 1px solid {outline}; border-radius: {radius}px; }}
    QWidget#overlayControls {{ background: {controls}; border-radius: {radius}px; }}
    QWidget#overlayControls QPushButton {{ background: {button}; color: {button_text}; {button_size} border: 1px solid transparent; border-radius: {button_radius}px; }}
    QWidget#overlayControls QPushButton:disabled {{ color: #888; }}
    QLineEdit#overlayAnswer {{ background: {button}; color: {text}; border-radius: 7px; padding: 6px; }}
    """


def block_button_stylesheet(tokens):
    colors = qt_colors(tokens)
    if colors is None or tokens[8] is not True:
        return ""
    _, background, foreground, *_ = colors
    return f"""
    QPushButton {{
        background: {background};
        color: {foreground};
        padding: 6px 10px;
        border: 1px solid transparent;
        border-radius: 20px;
        min-height: 20px;
    }}
    QPushButton:disabled {{ color: #888; }}
    """


def block_tokens(theme_id):
    if theme_id == "separated_light":
        panel, text, radius, gap = "rgba(250, 248, 242, .96)", "rgb(33, 28, 25)", 18, 12
    elif theme_id == "separated_dark":
        panel, text, radius, gap = "rgba(26, 26, 30, .94)", "rgb(244, 242, 247)", 14, 9
    else:
        return None
    transparent = "rgba(0, 0, 0, 0)"
    return [transparent, panel, text, text, transparent, transparent, radius, 18, True, gap]


class ThemeTab(QWidget):
    changed = pyqtSignal()

    def __init__(self, config):
        super().__init__()
        self.list = QListWidget()
        for title, _description, _css in PRESETS.values():
            self.list.addItem(tr(title))
        self.description = QLabel()
        self.description.setWordWrap(True)
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText(":root { --overlay-accent: #ff44ef; }\n.overlay-card-shell { ... }")
        self.editor.setPlainText(config["custom_css"])
        self.editor.setMinimumHeight(140)
        self.copy_preset = QPushButton(tr("Скопировать в свой CSS"))
        qconnect(self.copy_preset.clicked, self.copy_selected_preset)
        qconnect(self.list.currentRowChanged, self.select_theme)
        qconnect(self.editor.textChanged, self.changed.emit)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(tr("Магазин тем")))
        layout.addWidget(self.list)
        layout.addWidget(self.description)
        layout.addWidget(self.editor)
        actions = QHBoxLayout()
        actions.addWidget(self.copy_preset)
        actions.addStretch()
        layout.addLayout(actions)
        self.list.setCurrentRow(list(PRESETS).index(config["theme_id"]))

    def theme_id(self):
        return list(PRESETS)[max(0, self.list.currentRow())]

    def select_theme(self):
        theme_id = self.theme_id()
        self.description.setText(tr(PRESETS[theme_id][1]))
        self.editor.setVisible(theme_id == "custom")
        self.copy_preset.setVisible(bool(PRESETS[theme_id][2]))
        self.changed.emit()

    def copy_selected_preset(self):
        css = PRESETS[self.theme_id()][2]
        self.editor.setPlainText(css)
        self.list.setCurrentRow(list(PRESETS).index("custom"))
        self.editor.setFocus()
