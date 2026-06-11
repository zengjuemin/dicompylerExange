#!/usr/bin/env python
# -*- coding: utf-8 -*-
# struct_mesh.py
"""Convert RTSTRUCT contour polylines into VTK actors for the 3D viewer.

Each structure is a list of planar contours (Nx3 patient-coordinate points).
We render them as stacked closed polylines, which is cheap and robust and
keeps every structure visible over the volume rendering.
"""

import vtk


def build_structure_actor(structure):
    """Build a vtkActor of stacked contour polylines for one structure.

    Parameters
    ----------
    structure : dict
        {'name': str, 'color': (r, g, b) 0-255, 'contours': [Nx3 ndarray, ...]}
    """
    points = vtk.vtkPoints()
    lines = vtk.vtkCellArray()

    for contour in structure['contours']:
        n = len(contour)
        if n < 2:
            continue
        start = points.GetNumberOfPoints()
        for p in contour:
            points.InsertNextPoint(float(p[0]), float(p[1]), float(p[2]))
        # Closed polyline: connect back to the first point.
        lines.InsertNextCell(n + 1)
        for k in range(n):
            lines.InsertCellPoint(start + k)
        lines.InsertCellPoint(start)

    polydata = vtk.vtkPolyData()
    polydata.SetPoints(points)
    polydata.SetLines(lines)

    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(polydata)

    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    r, g, b = structure['color']
    actor.GetProperty().SetColor(r / 255.0, g / 255.0, b / 255.0)
    actor.GetProperty().SetLineWidth(2)
    return actor
