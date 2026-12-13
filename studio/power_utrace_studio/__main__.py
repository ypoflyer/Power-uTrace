from .i18n import LANGUAGES, install_language, preferred_language, tr
import argparse
import sys
from . import APPLICATION_NAME, DEVELOPER, __version__


def main():
    parser = argparse.ArgumentParser(description=APPLICATION_NAME)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--port", help=tr('启动后以观察模式连接指定串口'))
    group.add_argument("--demo", action="store_true", help=tr('连接明确标识的软件演示模型'))
    pages = ('measure', 'records', 'calibration', 'device', 'utilities')
    subpages = {'selfload': 'calibration', 'battery': 'utilities'}
    parser.add_argument('--page', choices=(*pages, *subpages), default='measure', help=tr('启动页面'))
    parser.add_argument('--language', choices=LANGUAGES)
    parser.add_argument("--quit-after", type=float, help=argparse.SUPPRESS)
    parser.add_argument("--screenshot", help=argparse.SUPPRESS)
    args = parser.parse_args()
    from .appearance import configure_platform
    configure_platform()
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from .window import MainWindow
    from .appearance import configure_application

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APPLICATION_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(DEVELOPER)
    install_language(app, args.language or preferred_language())
    configure_application(app)
    window = MainWindow()
    window.navigate(pages.index(subpages.get(args.page, args.page)))
    if args.page == 'selfload':
        window.cal_editor.tabs.setCurrentIndex(3)
    elif args.page == 'battery':
        window.utility_tabs.setCurrentIndex(1)
    window.show()
    if args.demo or args.port:
        QTimer.singleShot(100, lambda: window.connect_port("DEMO" if args.demo else args.port))
    if args.screenshot:
        QTimer.singleShot(2500, lambda: window.grab().save(args.screenshot))
    if args.quit_after:
        QTimer.singleShot(round(args.quit_after*1000), window.close)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
