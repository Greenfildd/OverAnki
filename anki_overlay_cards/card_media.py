from json import dumps

from aqt.qt import QWebEngineScript


MEDIA_CSS = """
:is(.overlay-card-shell, #qa) img:not(#image-occlusion-container img) {
    max-width: 100% !important;
    max-height: max(1px, calc(100vh - 32px)) !important;
    width: auto !important;
    height: auto !important;
    object-fit: contain;
}

:is(.overlay-card-shell, #qa) #image-occlusion-container {
    padding: 0 !important;
    max-width: 100%;
}

:is(.overlay-card-shell, #qa) #image-occlusion-container img {
    width: 100% !important;
    height: 100% !important;
    max-width: none !important;
}
"""


def render_media_card(web, html, ordinal):
    occlusion = 'id="image-occlusion-canvas"' in html or "id='image-occlusion-canvas'" in html
    options = {"js": ["js/reviewer.js"], "css": ["css/reviewer.css"]} if occlusion else {}
    web.stdHtml(
        f'<main class="overlay-card-shell card card{ordinal + 1}">{html}</main>',
        head=f"<style>{MEDIA_CSS}</style>",
        **options,
    )


class ReviewerMediaStyle:
    def __init__(self, view):
        self.page = view.page()
        self.script = QWebEngineScript()
        self.script.setName("overlay-media-style")
        self.script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        self.script.setSourceCode(f"""
            (() => {{
                const style = document.createElement('style');
                style.id = 'overlay-media-style';
                style.textContent = {dumps(MEDIA_CSS)};
                document.head.append(style);
            }})();
        """)
        self.page.scripts().insert(self.script)
        self.page.runJavaScript(self.script.sourceCode())

    def close(self):
        self.page.scripts().remove(self.script)
        self.page.runJavaScript("document.getElementById('overlay-media-style')?.remove()")
