"""Application text catalogs and bindings for Qt widget captions."""
from dataclasses import dataclass
import json
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QSettings, QTranslator


LANGUAGES = {
    'zh-CN': '简体中文',
    'zh-TW': '繁體中文',
    'en': 'English',
    'es': 'Español',
    'ja': '日本語',
    'ko': '한국어',
}
DEFAULT_LANGUAGE = 'zh-CN'
_language = DEFAULT_LANGUAGE
_catalog = {}


def settings():
    return QSettings('Power-uTrace', 'Studio')


def preferred_language():
    value = settings().value('language', DEFAULT_LANGUAGE, type=str)
    return value if value in LANGUAGES else DEFAULT_LANGUAGE


def current_language():
    return _language


def install_language(app, language):
    global _language, _catalog
    catalog_dir = Path(__file__).resolve().parent / 'assets' / 'locales'
    catalog = {} if language == DEFAULT_LANGUAGE else json.loads(
        (catalog_dir / f'{language}.json').read_text(encoding='utf-8'))
    previous = getattr(app, '_studio_qt_translator', None)
    if previous is not None:
        app.removeTranslator(previous)
        previous.deleteLater()
    _catalog = catalog
    _language = language
    translator = QTranslator(app)
    qt_locale = language.replace('-', '_')
    if translator.load(f'qtbase_{qt_locale}', QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
    app._studio_qt_translator = translator


def tr(source, *values):
    message = _catalog.get(source, source)
    return message.format(*values) if values else message


@dataclass(frozen=True)
class Caption:
    source: str
    values: tuple = ()

    def __str__(self):
        return tr(self.source, *(str(v) if isinstance(v, Caption) else v for v in self.values))


def caption(source, *values):
    return Caption(source, values)


def bind_caption(widget, setter, value, *indices):
    """Keep source captions on the widget, including indexed tab and combo labels."""
    bindings = getattr(widget, '_caption_bindings', None)
    if bindings is None:
        bindings = widget._caption_bindings = {}
    key = setter, indices
    if isinstance(value, Caption):
        bindings[key] = value
    else:
        bindings.pop(key, None)
    getattr(widget, setter)(*indices, str(value))


def retranslate_widgets(window):
    from PySide6.QtWidgets import QWidget

    for widget in (window, *window.findChildren(QWidget)):
        for (setter, indices), value in getattr(widget, '_caption_bindings', {}).items():
            getattr(widget, setter)(*indices, str(value))
        if hasattr(widget, '_header_captions'):
            set_headers(widget, widget._header_captions)


def translated_checkbox(value):
    from PySide6.QtWidgets import QCheckBox

    widget = QCheckBox()
    bind_caption(widget, 'setText', value)
    return widget


def add_tab(tabs, page, value):
    index = tabs.addTab(page, str(value))
    bind_caption(tabs, 'setTabText', value, index)


def add_choices(combo, values):
    for value in values:
        index = combo.count()
        combo.addItem(str(value))
        bind_caption(combo, 'setItemText', value, index)


def set_headers(table, values):
    table._header_captions = tuple(values)
    table.setHorizontalHeaderLabels([str(value) for value in values])
