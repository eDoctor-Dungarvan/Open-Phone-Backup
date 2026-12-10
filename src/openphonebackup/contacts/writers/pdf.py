"""contacts.pdf: printable A-Z phone book, rendered with Qt (no extra dependency).

Qt GUI/font/paint operations must execute on the GUI thread. When write_pdf() is called
from a background worker thread while QApplication is running, rendering is marshalled
onto the main GUI thread via BlockingQueuedConnection.
"""

from __future__ import annotations

import html
from pathlib import Path

from ..model import Contact


def _ensure_qt_app():
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance()
    if app is None:
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QGuiApplication([])
    return app


def build_html(contacts: list[Contact], title: str) -> str:
    e = html.escape
    parts = [f"<h1>{e(title)}</h1>"]
    letter = None
    for c in contacts:
        name = c.fn() or "?"
        first = (c.last or name)[:1].upper()
        first = first if first.isalpha() else "#"
        if first != letter:
            letter = first
            parts.append(f"<h2>{e(letter)}</h2>")
        lines = [f"<b>{e(name)}</b>"]
        if c.company and c.company != name:
            lines[0] += f" <span style='color:#555'>({e(c.company)})</span>"
        for p in c.phones:
            label = p.label.replace("_", " ")
            lines.append(f"&nbsp;&nbsp;{e(p.value)} <span style='color:#666'>{e(label)}</span>")
        for m in c.emails:
            lines.append(f"&nbsp;&nbsp;{e(m.value)}")
        parts.append("<p style='margin:0 0 6px 0'>" + "<br>".join(lines) + "</p>")
    return ("<html><body style='font-family:Arial; font-size:11pt'>" + "".join(parts) + "</body></html>")


def _render_pdf(html_doc: str, path_str: str, title: str) -> None:
    from PySide6.QtCore import QMarginsF, QSizeF
    from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter, QTextDocument

    writer = QPdfWriter(path_str)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(15, 15, 15, 15), QPageLayout.Unit.Millimeter)
    writer.setResolution(300)
    writer.setTitle(title)
    doc = QTextDocument()
    doc.setHtml(html_doc)
    page = writer.pageLayout().paintRectPixels(writer.resolution())
    doc.setPageSize(QSizeF(page.width(), page.height()))
    doc.print_(writer)


def _render_on_gui_thread(app, html_doc: str, path_str: str, title: str) -> None:
    from PySide6.QtCore import QObject, Qt, Signal

    class _Invoker(QObject):
        trigger = Signal(str, str, str, object)

        def _do(self, doc_html: str, out_path: str, doc_title: str, box: dict) -> None:
            try:
                _render_pdf(doc_html, out_path, doc_title)
            except Exception as e:
                box["error"] = e

    inv = _Invoker()
    inv.moveToThread(app.thread())
    inv.trigger.connect(inv._do, Qt.ConnectionType.BlockingQueuedConnection)
    box: dict = {}
    inv.trigger.emit(html_doc, path_str, title, box)
    inv.deleteLater()
    if "error" in box:
        raise box["error"]


def write_pdf(contacts: list[Contact], path: Path, title: str = "Phone book") -> None:
    from PySide6.QtCore import QThread

    app = _ensure_qt_app()
    html_doc = build_html(contacts, title)
    if QThread.currentThread() == app.thread():
        _render_pdf(html_doc, str(path), title)
    elif not app.closingDown():
        _render_on_gui_thread(app, html_doc, str(path), title)
