"""Consistent CJK glyph coverage, including clean Linux/offscreen installs."""
from pathlib import Path
import os
import sys
from PySide6.QtGui import QFont, QFontDatabase
from .i18n import current_language


def language_font_family(language):
    if language == 'zh-CN':
        return 'Power uTrace UI'
    if language in ('en', 'es'):
        return 'Power uTrace Latin'
    return f'Power uTrace {language}'


def configure_platform():
    # Select before QApplication exists. Windows' default font backend can
    # misrender registered CJK subset fonts; use the same outline rasterizer
    # as our portable previews, preserving real bundled face selection.
    if sys.platform == "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "windows:fontengine=freetype")


def configure_application(app):
    if app.style().objectName().lower() != 'fusion':
        app.setStyle('Fusion')
    assets = Path(__file__).resolve().parent/"assets"
    families = getattr(app, '_studio_font_families', None)
    if families is None:
        families = []
        for filename in ('NotoSansSC-studio.ttf', 'NotoSansSC-SemiBold-studio.ttf', 'NotoSansSC-Bold-studio.ttf'):
            font_id = QFontDatabase.addApplicationFont(str(assets / filename))
            if font_id >= 0:
                families.extend(QFontDatabase.applicationFontFamilies(font_id))
        locale_fonts = assets / 'locale-fonts'
        for filename in ('latin-400.ttf', 'latin-600.ttf', 'latin-700.ttf', 'zh-TW.ttf', 'ja.ttf', 'ko.ttf'):
            QFontDatabase.addApplicationFont(str(locale_fonts / filename))
        app._studio_font_families = families
    regular = families[0] if families else "sans-serif"
    emphasis, bold = "Power uTrace UI SemiBold", "Power uTrace UI Bold"
    language = current_language()
    if language in ('en', 'es'):
        regular, emphasis, bold = ('Power uTrace Latin', 'Power uTrace Latin SemiBold', 'Power uTrace Latin Bold')
    elif language != 'zh-CN':
        regular = emphasis = bold = language_font_family(language)
    app.setProperty("uiFontFamily", regular)
    app.setProperty("uiEmphasisFamily", emphasis)
    app.setProperty("uiBoldFamily", bold)
    app.setProperty("uiEmphasisWeight", 600)
    font = QFont(regular, 10)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)
    return families


def interface_stylesheet(stylesheet):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    regular = app.property("uiFontFamily") or "Power uTrace UI"
    emphasis = app.property("uiEmphasisFamily") or "Power uTrace UI SemiBold"
    weight = str(app.property("uiEmphasisWeight") or 600)
    return (stylesheet.replace("'Noto Sans SC SemiBold'", f"'{emphasis}'")
            .replace("__CHECKMARK__", (Path(__file__).resolve().parent/"assets/checkmark.svg").as_posix())
            .replace("'Noto Sans SC Bold'", f"'{app.property('uiBoldFamily') or 'Power uTrace UI Bold'}'")
            .replace("'Noto Sans SC'", f"'{regular}'")
            .replace("font-weight:600", "font-weight:"+weight))
