# SPDX-License-Identifier: GPL-3.0-or-later
"""A small GTK made of plain objects, so that the whole guided installer can
be built, read and pressed without a display or the GTK libraries.

It keeps what the installer's behaviour depends on: the widget tree, labels,
sensitivity, visibility, the page a stack shows and the handlers. Drawing
calls do nothing. Timers are kept but never run; idle calls run at once."""

import sys
import types


class Names:
    """An enumeration: every member is its own name."""

    def __getattr__(self, name):
        return name


class Widget:
    def __init__(self, **properties):
        self.properties = properties
        self.children = []
        self.parent = None
        self.handlers = []
        self.css_classes = set()
        self.sensitive = True
        self.visible = True

    def __getattr__(self, name):
        if name.startswith(("set_", "add_", "remove_", "grab_", "scroll_", "fullscreen", "present", "get_vadj")):
            return lambda *_arguments, **_properties: None
        raise AttributeError(name)

    def connect(self, signal, handler, *extra):
        self.handlers.append((signal, handler, extra))

    def emit(self, signal, *values):
        for name, handler, extra in list(self.handlers):
            if name == signal:
                handler(self, *values, *extra)

    def append(self, child):
        child.parent = self
        self.children.append(child)

    def remove(self, child):
        self.children.remove(child)
        child.parent = None

    def set_child(self, child):
        self.children = []
        self.append(child)

    def get_child(self):
        return self.children[0] if self.children else None

    get_first_child = get_child

    def get_last_child(self):
        return self.children[-1] if self.children else None

    def get_parent(self):
        return self.parent

    def add_css_class(self, value: str) -> None:
        self.css_classes.add(value)

    def remove_css_class(self, value: str) -> None:
        self.css_classes.discard(value)

    def set_sensitive(self, value):
        self.sensitive = value

    def set_visible(self, value):
        self.visible = value

    def set_label(self, text):
        self.properties["label"] = text

    set_text = set_label

    def get_text(self):
        return self.properties.get("label", "")

    def shown_children(self):
        return self.children

    def walk(self):
        """Every widget a person can see, this one first."""
        if self.visible:
            yield self
            for child in self.shown_children():
                yield from child.walk()


class Label(Widget):
    pass


class Image(Widget):
    @classmethod
    def new_from_icon_name(cls, _name):
        return cls()

    @classmethod
    def new_from_file(cls, _name):
        return cls()


class Button(Widget):
    def click(self):
        if self.sensitive:
            self.emit("clicked")


class ToggleButton(Button):
    def get_active(self):
        return bool(self.properties.get("active"))

    def set_active(self, value):
        self.properties["active"] = value
        self.emit("toggled")

    def click(self):
        if self.sensitive:
            self.set_active(True)


class CheckButton(ToggleButton):
    pass


class Entry(Widget):
    def set_text(self, text):
        self.properties["label"] = text
        self.emit("changed")


class PasswordEntry(Entry):
    pass


class ListBox(Widget):
    def select_row(self, row):
        self.emit("row-selected", row)


class ListBoxRow(Widget):
    def get_activatable(self):
        return self.properties.get("activatable", True)


class Stack(Widget):
    def __init__(self, **properties):
        super().__init__(**properties)
        self.names = {}
        self.current = None

    def add_named(self, child, name):
        self.append(child)
        self.names[name] = child
        if self.current is None:
            self.current = name

    def remove(self, child):
        super().remove(child)
        self.names = {name: item for name, item in self.names.items() if item is not child}
        if self.current not in self.names:
            self.current = None

    def get_child_by_name(self, name):
        return self.names.get(name)

    def set_visible_child_name(self, name):
        if name not in self.names:
            raise AssertionError(f"the stack has no page {name!r}")
        self.current = name

    def get_visible_child_name(self):
        return self.current

    def shown_children(self):
        return [self.names[self.current]] if self.current else []


class TextBuffer:
    def get_end_iter(self):
        return None

    get_start_iter = get_end_iter

    def insert(self, *_arguments):
        pass

    def get_line_count(self):
        return 1

    def get_char_count(self):
        return 0


class TextView(Widget):
    def get_buffer(self):
        return TextBuffer()


def modules():
    """The modules `import gi` and `from gi.repository import …` resolve to."""
    gtk = types.ModuleType("gi.repository.Gtk")
    for name in ("ApplicationWindow", "Box", "Expander", "LevelBar", "ProgressBar", "Revealer", "ScrolledWindow",
                 "Spinner"):
        setattr(gtk, name, type(name, (Widget,), {}))
    for widget in (Label, Image, Button, ToggleButton, CheckButton, Entry, PasswordEntry, ListBox, ListBoxRow,
                   Stack, TextView):
        setattr(gtk, widget.__name__, widget)
    for name in ("Align", "LevelBarMode", "Orientation", "PolicyType", "RevealerTransitionType", "SelectionMode",
                 "StackTransitionType", "WrapMode"):
        setattr(gtk, name, Names())
    glib = types.ModuleType("gi.repository.GLib")
    glib.Error = type("Error", (Exception,), {})
    glib.SOURCE_REMOVE, glib.SOURCE_CONTINUE = False, True
    glib.timers = []
    glib.timeout_add = glib.timeout_add_seconds = lambda _delay, call, *extra: glib.timers.append((call, extra))
    glib.idle_add = lambda call, *extra: call(*extra)
    pango = types.ModuleType("gi.repository.Pango")
    pango.WrapMode, pango.EllipsizeMode = Names(), Names()
    repository = types.ModuleType("gi.repository")
    repository.Gtk, repository.GLib, repository.Pango = gtk, glib, pango
    repository.Gdk = types.ModuleType("gi.repository.Gdk")
    gi = types.ModuleType("gi")
    gi.require_version = lambda _name, _version: None
    gi.repository = repository
    return {"gi": gi, "gi.repository": repository}


def load(name, path):
    """Import `path` as the module `name` against this GTK."""
    import importlib.util
    from unittest.mock import patch
    specification = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(specification)
    with patch.dict(sys.modules, modules()):
        specification.loader.exec_module(module)
    return module
