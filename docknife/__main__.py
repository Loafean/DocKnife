import sys


def show_unexpected(kind, error, trace) -> None:
    """The packaged app has no console, so bugs need to be seen somewhere."""
    import traceback

    from PySide6.QtWidgets import QApplication, QMessageBox

    details = "".join(traceback.format_exception(kind, error, trace))
    if sys.stderr:
        sys.stderr.write(details)
    if QApplication.instance() is None or show_unexpected.busy:
        return
    show_unexpected.busy = True
    box = QMessageBox(QMessageBox.Icon.Critical, "Something went wrong", f"An unexpected error occurred: {error}")
    box.setInformativeText("Your files were not changed. You can carry on, but check the result of the last action.")
    box.setDetailedText(details)
    box.exec()
    show_unexpected.busy = False


show_unexpected.busy = False


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from . import APP_NAME, __version__
    from .settings import Settings
    from .ui.app_icon import app_icon
    from .ui.main_window import MainWindow

    if sys.platform == "win32":
        import ctypes

        # Gives the app its own taskbar button instead of sharing Python's.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_NAME)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    sys.excepthook = show_unexpected
    app.setWindowIcon(app_icon())
    window = MainWindow(Settings.load())
    window.show()
    files = app.arguments()[1:]
    if files:
        window.open_files(files)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
