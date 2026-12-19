"""Live Qt translations. Each binding lives as long as its target QObject."""
from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot

from locales import Message, language, render, set_language


class LanguageEvents(QObject):
    changed = pyqtSignal()
    names_changed = pyqtSignal()


events = LanguageEvents()
_names = {}


def set_names(names):
    global _names
    if names != _names:
        _names = names
        events.names_changed.emit()



def activate_language(code):
    if code != language():
        set_language(code)
        events.changed.emit()


class _Binding(QObject):
    def __init__(self, target, setter):
        super().__init__(target)
        self.setter = setter
        events.changed.connect(self.refresh)
        events.names_changed.connect(self.refresh_name)

    @pyqtSlot()
    def refresh_name(self):
        if isinstance(self.value, Message) and not self.value.args:
            self.refresh()

    @pyqtSlot()
    def refresh(self):
        target = self.parent()
        value = render(self.value)
        if isinstance(value, Message) and not value.args:
            custom = _names.get(value.source)
            if custom:
                from PyQt6.QtWidgets import QLabel, QAbstractButton
                if isinstance(target, QLabel) and self.setter == "setText":
                    from PyQt6.QtCore import Qt
                    target.setTextFormat(Qt.TextFormat.PlainText)
                if self.setter == "setText" and isinstance(target, QAbstractButton):
                    custom = custom.replace("&", "&&")
                value = custom
        getattr(target, self.setter)(value)


def bind(target, value, setter="setText"):
    """Update a property, replacing any previous message for that property."""
    key = "_translation_" + setter
    binding = getattr(target, key, None)
    if binding is None and isinstance(value, Message):
        binding = _Binding(target, setter)
        setattr(target, key, binding)
    if binding is not None:
        binding.value = value
        binding.refresh()
    else:
        getattr(target, setter)(value)
    return target
