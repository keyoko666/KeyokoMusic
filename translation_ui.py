"""Live Qt translations. Each binding lives as long as its target QObject."""
from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot

from locales import Message, language, render, set_language


class LanguageEvents(QObject):
    changed = pyqtSignal()


events = LanguageEvents()


def activate_language(code):
    if code != language():
        set_language(code)
        events.changed.emit()


class _Binding(QObject):
    def __init__(self, target, setter):
        super().__init__(target)
        self.setter = setter
        events.changed.connect(self.refresh)

    @pyqtSlot()
    def refresh(self):
        getattr(self.parent(), self.setter)(render(self.value))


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
