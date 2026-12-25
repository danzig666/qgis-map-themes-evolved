"""Tests of the undo and selection logic. Skipped when QGIS is not importable.

Run from the repository root with the Python of QGIS:
python -m pytest map_themes_evolved/test
"""

import os
import pathlib
import sys
import tempfile

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# never touch the profile of the user, nor create files in the working directory
os.environ["QGIS_CUSTOM_CONFIG_PATH"] = tempfile.mkdtemp()
pytest.importorskip("qgis.core")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from qgis.core import (  # noqa: E402
    QgsApplication,
    QgsLayerTreeModel,
    QgsProject,
    QgsVectorLayer,
)
from qgis.gui import QgsLayerTreeView, QgsMapCanvas, QgsMessageBar  # noqa: E402
from qgis.PyQt.QtCore import QCoreApplication, QItemSelectionModel  # noqa: E402
from qgis.PyQt.QtWidgets import QMainWindow  # noqa: E402

from map_themes_evolved.core.history import VisibilityHistory  # noqa: E402
from map_themes_evolved.core.service import ThemeService  # noqa: E402
from map_themes_evolved.core.undo import UndoStack  # noqa: E402
from map_themes_evolved.ui.browser_widget import ThemeBrowser  # noqa: E402
from map_themes_evolved.ui.common import Notifier  # noqa: E402

# before anything else uses QGIS: it would create its files in the working directory
QCoreApplication.setOrganizationName("map-themes-evolved-tests")
APP = QgsApplication([], True)
APP.initQgis()
PROJECT = QgsProject.instance()


class Iface:
    def __init__(self):
        self.window = QMainWindow()
        self.tree = QgsLayerTreeView(self.window)
        self.model = QgsLayerTreeModel(PROJECT.layerTreeRoot(), self.window)
        self.tree.setModel(self.model)
        self.bar = QgsMessageBar(self.window)
        self.canvas = QgsMapCanvas(self.window)

    def mainWindow(self):
        return self.window

    def layerTreeView(self):
        return self.tree

    def messageBar(self):
        return self.bar

    def mapCanvas(self):
        return self.canvas


class Setup:
    """The browser on a project with two layers"""

    def __init__(self):
        PROJECT.clear()
        self.layers = []
        for name in ("A", "B"):
            layer = QgsVectorLayer("Point", name, "memory")
            PROJECT.addMapLayer(layer)
            self.layers.append(layer)
        self.iface = Iface()
        self.service = ThemeService(PROJECT, lambda: self.iface.model)
        self.undo = UndoStack()
        self.history = VisibilityHistory(self.service)
        self.browser = ThemeBrowser(
            self.service, self.undo, Notifier(self.iface, self.undo), self.iface,
            host=None, history=self.history, parent=self.iface.window)

    def add(self, *names):
        for name in names:
            self.service.add_from_current(name)
        self.browser.refresh()

    def select(self, *names, current):
        """Selected themes, and the row with the keyboard focus"""
        model, selection = self.browser.model, self.browser.tree.selectionModel()
        selection.clearSelection()
        for name in names:
            selection.select(model.items_by_key[("theme", name)].index(),
                             QItemSelectionModel.SelectionFlag.Select)
        selection.setCurrentIndex(model.items_by_key[("theme", current)].index(),
                                  QItemSelectionModel.SelectionFlag.NoUpdate)

    def show(self, layer, on):
        PROJECT.layerTreeRoot().findLayer(layer.id()).setItemVisibilityChecked(on)

    def names(self):
        return sorted(PROJECT.mapThemeCollection().mapThemes())

    def close(self):
        self.history.shutdown()
        self.service.shutdown()
        PROJECT.clear()


@pytest.fixture
def setup():
    s = Setup()
    yield s
    s.close()


# -------------------------------------------------------------- selection
def test_delete_uses_the_selection(setup):
    setup.add("one", "two")
    setup.select("one", current="two")  # "two" was deselected with Ctrl+click
    setup.browser.delete_selected()
    assert setup.names() == ["two"]
    setup.select(current="two")
    setup.browser.delete_selected()
    assert setup.names() == ["two"]


# ------------------------------------------------------------------- undo
def test_undo_of_delete_keeps_a_newer_theme(setup):
    setup.add("one")
    setup.browser.delete_themes(["one"])
    setup.show(setup.layers[0], False)
    setup.add("one")
    newer = PROJECT.mapThemeCollection().mapThemeState("one")
    setup.undo.undo()
    assert len(setup.names()) == 2
    assert PROJECT.mapThemeCollection().mapThemeState("one") == newer


def test_refused_folder_rename_keeps_order_and_colors(setup):
    setup.add("F/x", "G/x", "G/y")
    setup.service.set_colors([("folder", "G")], "#ff0000")
    setup.service.set_order(("G",), ["t:y", "t:x"])
    with pytest.raises(ValueError):
        setup.browser._handle_edit(("folder", "F"), "G", None)
    assert setup.service.color_of("folder", "G") == "#ff0000"
    assert setup.service.color_of("folder", "F") is None
    assert setup.service.order_for(("G",)) == ["t:y", "t:x"]


def test_undo_of_folder_merge_keeps_order_and_colors(setup):
    setup.add("F/z", "G/x", "G/y")
    setup.service.set_colors([("folder", "G")], "#ff0000")
    setup.service.set_order(("G",), ["t:y", "t:x"])
    setup.browser._handle_edit(("folder", "F"), "G", None)
    assert setup.names() == ["G/x", "G/y", "G/z"]
    setup.undo.undo()
    assert setup.names() == ["F/z", "G/x", "G/y"]
    assert setup.service.color_of("folder", "G") == "#ff0000"
    assert setup.service.order_for(("G",)) == ["t:y", "t:x"]


# ------------------------------------------------------ visibility history
def test_redo_brings_back_the_style(setup):
    layer, other = setup.layers
    setup.history.flush()
    setup.show(other, False)
    setup.history.flush()
    layer.styleManager().addStyleFromLayer("red")
    layer.styleManager().setCurrentStyle("red")
    setup.history.undo()
    assert layer.styleManager().currentStyle() == "default"
    setup.history.redo()
    assert layer.styleManager().currentStyle() == "red"
