#!/usr/bin/env python
# -*- coding: utf-8 -*-
# volume_render.py
"""Build a VTK volume rendering pipeline from a numpy HU volume.

Runs only inside the standalone Qt/VTK 3D viewer subprocess.
"""

import numpy as np
import vtk
from vtkmodules.util import numpy_support


def numpy_to_vtk_image(volume, spacing, origin):
    """Convert an (Z, Y, X) int16 HU volume into a vtkImageData.

    VTK point ordering is x-fastest, so a C-order ravel of (Z, Y, X)
    maps directly to VTK dimensions (X, Y, Z).
    """
    volume = np.ascontiguousarray(volume, dtype=np.int16)
    z, y, x = volume.shape
    vtk_array = numpy_support.numpy_to_vtk(
        num_array=volume.ravel(order='C'), deep=True,
        array_type=vtk.VTK_SHORT)

    image = vtk.vtkImageData()
    image.SetDimensions(x, y, z)
    # spacing/origin are stored as (z, y, x); VTK wants (x, y, z).
    image.SetSpacing(float(spacing[2]), float(spacing[1]), float(spacing[0]))
    image.SetOrigin(float(origin[0]), float(origin[1]), float(origin[2]))
    image.GetPointData().SetScalars(vtk_array)
    return image


# HU-based transfer function presets: each maps Hounsfield Units to
# (opacity points) and (color points). Tuned for CT.
PRESETS = {
    'CT-AAA (whole body)': {
        'opacity': [(-1000, 0.0), (-500, 0.0), (-100, 0.05),
                    (300, 0.4), (1500, 0.95)],
        'color': [(-1000, (0, 0, 0)), (-500, (0.3, 0.1, 0.1)),
                  (200, (0.9, 0.6, 0.4)), (1500, (1.0, 1.0, 0.9))],
    },
    'Bone': {
        'opacity': [(-1000, 0.0), (150, 0.0), (300, 0.6), (1500, 1.0)],
        'color': [(150, (0.5, 0.4, 0.3)), (600, (0.9, 0.85, 0.7)),
                  (1500, (1.0, 1.0, 1.0))],
    },
    'Soft Tissue': {
        'opacity': [(-1000, 0.0), (-200, 0.0), (40, 0.3), (300, 0.6),
                    (1000, 0.85)],
        'color': [(-200, (0.4, 0.2, 0.2)), (40, (0.8, 0.5, 0.4)),
                  (300, (0.95, 0.8, 0.7)), (1000, (1.0, 0.95, 0.9))],
    },
    'Lung': {
        'opacity': [(-1000, 0.0), (-900, 0.1), (-600, 0.2), (-400, 0.0)],
        'color': [(-1000, (0.05, 0.05, 0.1)), (-700, (0.4, 0.5, 0.7)),
                  (-400, (0.9, 0.9, 1.0))],
    },
}

DEFAULT_PRESET = 'CT-AAA (whole body)'


def build_volume_actor(image, preset_name=DEFAULT_PRESET):
    """Build a vtkVolume actor with the given transfer-function preset."""
    preset = PRESETS.get(preset_name, PRESETS[DEFAULT_PRESET])

    opacity = vtk.vtkPiecewiseFunction()
    for hu, a in preset['opacity']:
        opacity.AddPoint(hu, a)

    color = vtk.vtkColorTransferFunction()
    for hu, (r, g, b) in preset['color']:
        color.AddRGBPoint(hu, r, g, b)

    prop = vtk.vtkVolumeProperty()
    prop.SetColor(color)
    prop.SetScalarOpacity(opacity)
    prop.ShadeOn()
    prop.SetInterpolationTypeToLinear()
    prop.SetAmbient(0.3)
    prop.SetDiffuse(0.6)
    prop.SetSpecular(0.2)

    mapper = vtk.vtkSmartVolumeMapper()
    mapper.SetInputData(image)

    volume = vtk.vtkVolume()
    volume.SetMapper(mapper)
    volume.SetProperty(prop)
    return volume


def set_anterior_view(renderer):
    """Orient the camera to an anterior (front) view with the head up.

    DICOM patient coordinates: +x left, +y posterior, +z superior. Viewing
    from anterior means looking toward +y from the -y side, view-up +z.
    """
    cam = renderer.GetActiveCamera()
    cam.SetViewUp(0, 0, 1)
    cam.SetPosition(0, -1, 0)
    cam.SetFocalPoint(0, 0, 0)
    renderer.ResetCamera()
    renderer.ResetCameraClippingRange()


def apply_preset(volume, preset_name):
    """Update an existing vtkVolume's transfer functions to a preset."""
    preset = PRESETS.get(preset_name, PRESETS[DEFAULT_PRESET])
    prop = volume.GetProperty()

    opacity = vtk.vtkPiecewiseFunction()
    for hu, a in preset['opacity']:
        opacity.AddPoint(hu, a)
    color = vtk.vtkColorTransferFunction()
    for hu, (r, g, b) in preset['color']:
        color.AddRGBPoint(hu, r, g, b)

    prop.SetScalarOpacity(opacity)
    prop.SetColor(color)


def build_reslice_pipeline(image, plane='axial', window=400.0, level=40.0):
    """Build a vtkImageReslice pipeline to extract a 2D slice plane.

    Parameters
    ----------
    image : vtkImageData
    plane : 'axial', 'coronal', or 'sagittal'

    Returns
    -------
    (reslice, wl_filter, mapper) — the reslice filter, the window/level
    filter, and the image reslice mapper (unused when using a separate
    vtkImageActor in a dedicated 2D viewport).
    """
    x, y, z = image.GetDimensions()
    sx, sy, sz = image.GetSpacing()
    ox, oy, oz = image.GetOrigin()

    mid_z = oz + (z - 1) * sz / 2.0
    mid_y = oy + (y - 1) * sy / 2.0
    mid_x = ox + (x - 1) * sx / 2.0

    # Build a vtkMatrix4x4 for SetResliceAxes.
    # Columns 0-2: output-axis direction vectors in input space (cosines).
    # Column 3: origin of output (input-space position of output[0,0,0]).
    axes_mat = vtk.vtkMatrix4x4()

    if plane == 'axial':
        axes_mat.SetElement(0, 0, 1); axes_mat.SetElement(1, 0, 0); axes_mat.SetElement(2, 0, 0)   # X out = X in
        axes_mat.SetElement(0, 1, 0); axes_mat.SetElement(1, 1, 1); axes_mat.SetElement(2, 1, 0)   # Y out = Y in
        axes_mat.SetElement(0, 2, 0); axes_mat.SetElement(1, 2, 0); axes_mat.SetElement(2, 2, 1)   # Z out = Z in
        axes_mat.SetElement(0, 3, ox); axes_mat.SetElement(1, 3, oy); axes_mat.SetElement(2, 3, mid_z)
        out_sp = (sx, sy, sz)
    elif plane == 'coronal':
        axes_mat.SetElement(0, 0, 1); axes_mat.SetElement(1, 0, 0); axes_mat.SetElement(2, 0, 0)
        axes_mat.SetElement(0, 1, 0); axes_mat.SetElement(1, 1, 0); axes_mat.SetElement(2, 1, 1)
        axes_mat.SetElement(0, 2, 0); axes_mat.SetElement(1, 2, 1); axes_mat.SetElement(2, 2, 0)
        axes_mat.SetElement(0, 3, ox); axes_mat.SetElement(1, 3, oz); axes_mat.SetElement(2, 3, mid_y)
        out_sp = (sx, sz, sy)
    else:  # sagittal
        axes_mat.SetElement(0, 0, 0); axes_mat.SetElement(1, 0, 1); axes_mat.SetElement(2, 0, 0)
        axes_mat.SetElement(0, 1, 0); axes_mat.SetElement(1, 1, 0); axes_mat.SetElement(2, 1, 1)
        axes_mat.SetElement(0, 2, 1); axes_mat.SetElement(1, 2, 0); axes_mat.SetElement(2, 2, 0)
        axes_mat.SetElement(0, 3, mid_x); axes_mat.SetElement(1, 3, oy); axes_mat.SetElement(2, 3, oz)
        out_sp = (sy, sz, sx)
    axes_mat.SetElement(3, 3, 1)

    reslice = vtk.vtkImageReslice()
    reslice.SetInputData(image)
    reslice.SetOutputDimensionality(2)
    reslice.SetInterpolationModeToLinear()
    reslice.SetResliceAxes(axes_mat)
    reslice.SetOutputSpacing(out_sp[0], out_sp[1], out_sp[2])
    reslice.SetOutputOrigin(0, 0, 0)

    # Window/level: exact equivalent of the reference numpy formula
    #   low = wl - ww/2; high = wl + ww/2
    #   image = clip(image, low, high)
    #   image = (image - low) / ww * 255
    wl_filter = vtk.vtkImageMapToWindowLevelColors()
    wl_filter.SetInputConnection(reslice.GetOutputPort())
    wl_filter.SetWindow(window)
    wl_filter.SetLevel(level)

    mapper = vtk.vtkImageResliceMapper()
    mapper.SetInputConnection(wl_filter.GetOutputPort())
    mapper.SliceAtFocalPointOff()

    return reslice, wl_filter, mapper


def build_slice_indicator(image, plane='axial'):
    """Create a green wireframe rectangle showing the current slice plane.

    Returns (outline_actor, fill_actor). Both are added to the renderer;
    fill_actor is semi-transparent green for the plane surface.
    """
    x, y, z = image.GetDimensions()
    sx, sy, sz = image.GetSpacing()
    ox, oy, oz = image.GetOrigin()

    wx = float((x - 1) * sx)
    wy = float((y - 1) * sy)
    wz = float((z - 1) * sz)

    # plane corners in patient coordinates
    if plane == 'axial':
        pts = [(ox, oy, 0), (ox + wx, oy, 0),
               (ox + wx, oy + wy, 0), (ox, oy + wy, 0)]
    elif plane == 'coronal':
        pts = [(ox, 0, oz), (ox + wx, 0, oz),
               (ox + wx, 0, oz + wz), (ox, 0, oz + wz)]
    else:  # sagittal
        pts = [(0, oy, oz), (0, oy + wy, oz),
               (0, oy + wy, oz + wz), (0, oy, oz + wz)]

    poly_pts = vtk.vtkPoints()
    poly_pts.SetNumberOfPoints(4)
    for i, pt in enumerate(pts):
        poly_pts.SetPoint(i, pt)

    poly = vtk.vtkPolyData()
    poly.SetPoints(poly_pts)
    cells = vtk.vtkCellArray()
    # quad: 4 points, closed
    cells.InsertNextCell(5)
    for i in range(4):
        cells.InsertCellPoint(i)
    cells.InsertCellPoint(0)
    poly.SetPolys(cells)

    # outline
    outline_mapper = vtk.vtkPolyDataMapper()
    outline_mapper.SetInputData(poly)
    outline_actor = vtk.vtkActor()
    outline_actor.SetMapper(outline_mapper)
    outline_actor.GetProperty().SetColor(0.0, 1.0, 0.0)
    outline_actor.GetProperty().SetLineWidth(2)
    outline_actor.GetProperty().SetRepresentationToWireframe()

    # semi-transparent fill
    fill_actor = vtk.vtkActor()
    fill_actor.SetMapper(outline_mapper)
    fill_actor.GetProperty().SetColor(0.0, 1.0, 0.0)
    fill_actor.GetProperty().SetOpacity(0.15)
    fill_actor.GetProperty().SetRepresentationToSurface()

    return outline_actor, fill_actor


def update_slice_indicator(outline_actor, fill_actor, image, plane, position_mm):
    """Move the slice indicator plane to the given position along its normal axis."""
    x, y, z = image.GetDimensions()
    sx, sy, sz = image.GetSpacing()
    ox, oy, oz = image.GetOrigin()
    wx = float((x - 1) * sx)
    wy = float((y - 1) * sy)
    wz = float((z - 1) * sz)

    if plane == 'axial':
        pts = [(ox, oy, position_mm),
               (ox + wx, oy, position_mm),
               (ox + wx, oy + wy, position_mm),
               (ox, oy + wy, position_mm)]
    elif plane == 'coronal':
        pts = [(ox, position_mm, oz),
               (ox + wx, position_mm, oz),
               (ox + wx, position_mm, oz + wz),
               (ox, position_mm, oz + wz)]
    else:  # sagittal
        pts = [(position_mm, oy, oz),
               (position_mm, oy + wy, oz),
               (position_mm, oy + wy, oz + wz),
               (position_mm, oy, oz + wz)]

    poly_pts = vtk.vtkPoints()
    poly_pts.SetNumberOfPoints(4)
    for i, pt in enumerate(pts):
        poly_pts.SetPoint(i, pt)
    poly = vtk.vtkPolyData()
    poly.SetPoints(poly_pts)
    cells = vtk.vtkCellArray()
    cells.InsertNextCell(5)
    for i in range(4):
        cells.InsertCellPoint(i)
    cells.InsertCellPoint(0)
    poly.SetPolys(cells)

    for actor in (outline_actor, fill_actor):
        actor.GetMapper().SetInputData(poly)


def move_reslice(reslice, axis, value):
    """Shift a reslice plane along its normal axis.

    Parameters
    ----------
    reslice : vtkImageReslice
    axis : int  (0=x, 1=y, 2=z)
    value : float  mm
    """
    m = reslice.GetResliceAxes()   # VTK 9 returns vtkMatrix4x4, no arg needed
    m.SetElement(axis, 3, value)
    reslice.SetResliceAxes(m)
    reslice.Modified()
