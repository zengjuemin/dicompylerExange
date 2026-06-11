#!/usr/bin/env python
# -*- coding: utf-8 -*-
# viewer3d_qt.py
"""Standalone PyQt5 + VTK viewer for dicompyler CT volume rendering.

Launched as a subprocess by the wx main application:

    python -m dicompyler.viewer3d.viewer3d_qt /path/to/volume.npz

Runs in its own process so the Qt and wx event loops never share a thread
(required on macOS, where only one native runloop may own the main thread).
The .npz payload schema is produced by dicompyler.volumeutil.dump_npz.
"""

import os
import sys

import numpy as np


def _load_payload(path):
    data = np.load(path, allow_pickle=True)
    payload = {
        'volume': data['volume'],
        'spacing': data['spacing'],
        'origin': data['origin'],
        'window': data['window'],
    }
    payload['structs'] = list(data['structs']) if 'structs' in data.files else []
    return payload


def main(argv=None):
    argv = argv if argv is not None else sys.argv
    if len(argv) < 2:
        print("usage: viewer3d_qt.py <volume.npz>", file=sys.stderr)
        return 2
    npz_path = argv[1]

    from PyQt5 import QtWidgets, QtCore
    import vtk
    from vtkmodules.qt.QVTKRenderWindowInteractor import \
        QVTKRenderWindowInteractor
    from dicompyler.viewer3d import volume_render, struct_mesh

    payload = _load_payload(npz_path)
    try:
        os.remove(npz_path)
    except OSError:
        pass

    app = QtWidgets.QApplication(argv)
    window = QtWidgets.QMainWindow()
    window.setWindowTitle("dicompyler - 3D Volume View")
    window.resize(1200, 800)

    central = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(central)
    layout.setContentsMargins(0, 0, 0, 0)

    # ---- toolbar row 1: preset + structures --------------------------
    toolbar1 = QtWidgets.QHBoxLayout()
    toolbar1.addWidget(QtWidgets.QLabel("Preset:"))
    combo = QtWidgets.QComboBox()
    for name in volume_render.PRESETS:
        combo.addItem(name)
    combo.setCurrentText(volume_render.DEFAULT_PRESET)
    toolbar1.addWidget(combo)

    show_all_st_v = QtWidgets.QCheckBox("Show All Structures")
    show_all_st_v.setChecked(True)
    toolbar1.addWidget(show_all_st_v)
    toolbar1.addStretch(1)
    layout.addLayout(toolbar1)

    # ---- toolbar row 2: cross-section plane --------------------------
    toolbar2 = QtWidgets.QHBoxLayout()
    toolbar2.addWidget(QtWidgets.QLabel("Section Plane:"))
    slice_cb = QtWidgets.QCheckBox("Show")
    toolbar2.addWidget(slice_cb)
    plane_combo = QtWidgets.QComboBox()
    plane_combo.addItems(["Axial", "Coronal", "Sagittal"])
    toolbar2.addWidget(plane_combo)
    toolbar2.addWidget(QtWidgets.QLabel("Pos:"))
    slice_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
    slice_slider.setMinimum(0)
    slice_slider.setMaximum(100)
    slice_slider.setValue(50)
    toolbar2.addWidget(slice_slider, 1)
    slice_pos_label = QtWidgets.QLabel("")
    toolbar2.addWidget(slice_pos_label)
    toolbar2.addWidget(QtWidgets.QLabel(" W:"))
    slice_ww_edit = QtWidgets.QLineEdit("400")
    slice_ww_edit.setFixedWidth(50)
    toolbar2.addWidget(slice_ww_edit)
    toolbar2.addWidget(QtWidgets.QLabel(" L:"))
    slice_wl_edit = QtWidgets.QLineEdit("40")
    slice_wl_edit.setFixedWidth(50)
    toolbar2.addWidget(slice_wl_edit)
    layout.addLayout(toolbar2)

    # ---- splitter: left=3D volume, right=2D slice --------------------
    splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)

    # Left panel: 3D volume rendering (QVTKRenderWindowInteractor)
    panel3d = QtWidgets.QWidget()
    panel3d_layout = QtWidgets.QVBoxLayout(panel3d)
    panel3d_layout.setContentsMargins(0, 0, 0, 0)
    vtk3d_widget = QVTKRenderWindowInteractor(panel3d)
    panel3d_layout.addWidget(vtk3d_widget)
    splitter.addWidget(panel3d)

    # Right panel: 2D slice viewer (vtkImageViewer2 embedded in QVTK widget)
    panel2d = QtWidgets.QWidget()
    panel2d_layout = QtWidgets.QVBoxLayout(panel2d)
    panel2d_layout.setContentsMargins(0, 0, 0, 0)
    vtk2d_widget = QVTKRenderWindowInteractor(panel2d)
    panel2d_layout.addWidget(vtk2d_widget)
    splitter.addWidget(panel2d)

    splitter.setSizes([750, 450])
    layout.addWidget(splitter, 1)

    panel2d.setVisible(False)  # hidden until "Show" is checked

    window.setCentralWidget(central)

    # ---- 3D renderer setup -------------------------------------------
    ren_win_3d = vtk3d_widget.GetRenderWindow()
    renderer = vtk.vtkRenderer()
    renderer.SetBackground(0.1, 0.1, 0.15)
    ren_win_3d.AddRenderer(renderer)

    interactor = ren_win_3d.GetInteractor()
    interactor.SetInteractorStyle(vtk.vtkInteractorStyleTrackballCamera())

    # Volume
    image = volume_render.numpy_to_vtk_image(
        payload['volume'], payload['spacing'], payload['origin'])
    volume_actor = volume_render.build_volume_actor(image)
    renderer.AddVolume(volume_actor)

    def on_preset_changed(name):
        volume_render.apply_preset(volume_actor, name)
        ren_win_3d.Render()
    combo.currentTextChanged.connect(on_preset_changed)

    # ---- 2D slice viewer (vtkImageViewer2) ---------------------------
    slice_viewer = vtk.vtkImageViewer2()
    slice_viewer.SetRenderWindow(vtk2d_widget.GetRenderWindow())
    slice_viewer.GetRenderer().SetBackground(0.05, 0.05, 0.10)
    slice_viewer.SetupInteractor(vtk2d_widget.GetRenderWindow().GetInteractor())
    # Disable interaction on the 2D viewer (read-only).
    vtk2d_widget.GetRenderWindow().GetInteractor().SetInteractorStyle(
        vtk.vtkInteractorStyleImage())

    # ---- cross-section state -----------------------------------------
    _current_axis = 2
    _slice_reslice = None
    _slice_wl_filter = None
    _slice_outline = None
    _slice_fill = None
    _slice_data = None  # vtkImageData ready for the 2D viewer

    def _update_slider_range(mn, mx):
        slice_slider.blockSignals(True)
        slice_slider.setMinimum(0)
        slice_slider.setMaximum(500)
        slice_slider.setValue(250)
        slice_slider.blockSignals(False)
        slice_slider._slider_data = {'mn': float(mn), 'mx': float(mx)}

    def _build_slice(plane_name):
        nonlocal _slice_reslice, _slice_wl_filter, _current_axis
        nonlocal _slice_outline, _slice_fill, _slice_data
        axis_map = {'Axial': ('axial', 2), 'Coronal': ('coronal', 1),
                    'Sagittal': ('sagittal', 0)}
        rp, _current_axis = axis_map.get(plane_name, ('axial', 2))
        ww = float(slice_ww_edit.text() or 400)
        wl = float(slice_wl_edit.text() or 40)
        r, wlf, _m = volume_render.build_reslice_pipeline(image, rp, ww, wl)
        _slice_reslice = r
        _slice_wl_filter = wlf

        dims = image.GetDimensions()
        spacing = image.GetSpacing()
        origin = image.GetOrigin()
        real_mm = (dims[_current_axis] - 1) * spacing[_current_axis]
        mn = float(origin[_current_axis])
        mx = float(origin[_current_axis]) + real_mm
        _update_slider_range(mn, mx)
        mid = (mn + mx) / 2.0
        volume_render.move_reslice(r, _current_axis, mid)
        wlf.Update()
        _slice_data = wlf.GetOutput()
        slice_pos_label.setText("%.1f mm" % mid)

        # 3D indicator
        if _slice_outline is not None:
            renderer.RemoveViewProp(_slice_outline)
            renderer.RemoveViewProp(_slice_fill)
        o, f = volume_render.build_slice_indicator(image, rp)
        _slice_outline = o; _slice_fill = f
        volume_render.update_slice_indicator(o, f, image, rp, mid)

    def on_slice_slider(v):
        if _slice_reslice is None:
            return
        d = getattr(slice_slider, '_slider_data', None)
        if d is None:
            return
        val = d['mn'] + (v / 500.0) * (d['mx'] - d['mn'])
        volume_render.move_reslice(_slice_reslice, _current_axis, val)
        _slice_wl_filter.Update()
        _slice_data = _slice_wl_filter.GetOutput()
        slice_viewer.SetInputData(_slice_data)
        slice_viewer.Render()
        if _slice_outline is not None:
            volume_render.update_slice_indicator(
                _slice_outline, _slice_fill, image,
                plane_combo.currentText().lower(), val)
        slice_pos_label.setText("%.1f mm" % val)
        ren_win_3d.Render()

    def on_slice_show(toggled):
        nonlocal _slice_outline, _slice_fill
        panel2d.setVisible(toggled)
        if toggled:
            if _slice_data is None:
                _build_slice(plane_combo.currentText())
            slice_viewer.SetInputData(_slice_data)
            slice_viewer.Render()
            plane_name = plane_combo.currentText().lower()
            if _slice_outline is None:
                o, f = volume_render.build_slice_indicator(image, plane_name)
                _slice_outline = o; _slice_fill = f
                d = getattr(slice_slider, '_slider_data', None)
                if d is not None:
                    pos = d['mn'] + (slice_slider.value() / 500.0) * (d['mx'] - d['mn'])
                    volume_render.update_slice_indicator(o, f, image, plane_name, pos)
            renderer.AddViewProp(_slice_outline)
            renderer.AddViewProp(_slice_fill)
        else:
            if _slice_outline is not None:
                renderer.RemoveViewProp(_slice_outline)
                renderer.RemoveViewProp(_slice_fill)
        ren_win_3d.Render()

    def on_plane_changed(name):
        nonlocal _slice_outline, _slice_fill
        if _slice_outline is not None:
            renderer.RemoveViewProp(_slice_outline)
            renderer.RemoveViewProp(_slice_fill)
        _build_slice(name)
        slice_viewer.SetInputData(_slice_data)
        slice_viewer.Render()
        if slice_cb.isChecked():
            if _slice_outline is not None:
                renderer.AddViewProp(_slice_outline)
                renderer.AddViewProp(_slice_fill)
            ren_win_3d.Render()

    def on_wl_changed():
        if _slice_wl_filter is None or not slice_cb.isChecked():
            return
        try:
            ww = float(slice_ww_edit.text() or 400)
            wl = float(slice_wl_edit.text() or 40)
        except ValueError:
            return
        _slice_wl_filter.SetWindow(ww)
        _slice_wl_filter.SetLevel(wl)
        _slice_wl_filter.Update()
        _slice_data = _slice_wl_filter.GetOutput()
        slice_viewer.SetInputData(_slice_data)
        slice_viewer.Render()
    slice_ww_edit.editingFinished.connect(on_wl_changed)
    slice_wl_edit.editingFinished.connect(on_wl_changed)

    # Pre-build the initial axial plane (hidden until Show is toggled).
    _build_slice('Axial')
    slice_cb.toggled.connect(on_slice_show)
    plane_combo.currentTextChanged.connect(on_plane_changed)
    slice_slider.valueChanged[int].connect(on_slice_slider)

    # ---- RTSTRUCT overlays + visibility dock -------------------------
    _struct_actors = []
    struct_listw = None
    if payload['structs']:
        dock = QtWidgets.QDockWidget("Structures", window)
        struct_listw = QtWidgets.QListWidget()
        dock.setWidget(struct_listw)
        window.addDockWidget(QtCore.Qt.LeftDockWidgetArea, dock)

        struct_listw.blockSignals(True)
        for struct in payload['structs']:
            actor = struct_mesh.build_structure_actor(struct)
            renderer.AddActor(actor)
            _struct_actors.append(actor)
            item = QtWidgets.QListWidgetItem(struct['name'])
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked)
            item.setData(QtCore.Qt.UserRole, actor)
            struct_listw.addItem(item)
        struct_listw.blockSignals(False)

        def on_struct_item_changed(item):
            actor = item.data(QtCore.Qt.UserRole)
            if actor is not None:
                actor.SetVisibility(
                    item.checkState() == QtCore.Qt.Checked)
                ren_win_3d.Render()
        struct_listw.itemChanged.connect(on_struct_item_changed)

    def on_show_all(checked):
        for a in _struct_actors:
            a.SetVisibility(checked)
        if struct_listw is not None:
            struct_listw.blockSignals(True)
            for i in range(struct_listw.count()):
                it = struct_listw.item(i)
                it.setCheckState(
                    QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked)
            struct_listw.blockSignals(False)
        ren_win_3d.Render()
    show_all_st_v.toggled.connect(on_show_all)

    # ---- orientation axes widget (only in the 3D viewport) -----------
    axes = vtk.vtkAxesActor()
    axes_widget = vtk.vtkOrientationMarkerWidget()
    axes_widget.SetOrientationMarker(axes)
    axes_widget.SetInteractor(interactor)
    axes_widget.SetViewport(0.0, 0.0, 0.2, 0.2)
    axes_widget.EnabledOn()
    axes_widget.InteractiveOff()

    volume_render.set_anterior_view(renderer)
    window.show()
    interactor.Initialize()
    if os.environ.get('DICOMPYLER_VIEWER_SELFTEST'):
        QtCore.QTimer.singleShot(1500, app.quit)
    return app.exec_()


if __name__ == '__main__':
    sys.exit(main())
