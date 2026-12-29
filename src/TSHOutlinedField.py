import qdarktheme
from qtpy.QtCore import QEvent, Qt
from qtpy.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget

from .SettingsManager import SettingsManager


class TSHOutlinedField(QWidget):
    """A field with its label sitting on the top border, like Android's
    outlined text fields. The field's own border must be visible."""

    def __init__(self, text: str, field: QWidget, *extra: QWidget, parent=None):
        super().__init__(parent)

        self.label = QLabel(text, self)
        self.UpdateLabelStyle()
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.label.adjustSize()

        layout = QHBoxLayout(self)
        # The top margin is the half of the label that sticks out of the field
        layout.setContentsMargins(0, self.label.height() // 2, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(field)
        for widget in extra:
            layout.addWidget(widget)

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self.label.move(8, 0)
        self.label.raise_()

    def UpdateLabelStyle(self):
        # The label hides the border behind it, so it needs the theme's
        # background colour (palette(window) isn't it under qdarktheme)
        theme = "light" if SettingsManager.Get("light_mode", False) else "dark"
        background = qdarktheme.load_palette(theme).window().color().name()
        self.label.setStyleSheet(
            f"QLabel {{ background: {background}; padding: 0 3px; font-size: 8pt; }}")

    def changeEvent(self, event):
        super().changeEvent(event)
        # Light/dark mode switched
        if event.type() == QEvent.Type.PaletteChange:
            self.UpdateLabelStyle()
