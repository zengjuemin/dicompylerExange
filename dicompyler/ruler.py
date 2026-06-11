#!/usr/bin/env python
# -*- coding: utf-8 -*-
# ruler.py
"""Ruler measurement tool for 2D / Coronal / Sagittal views.

Calculate Euclidean distance in patient mm between two points. The view
layer drives interaction (click-to-start, drag-to-extend, click-to-finalize)
and draws the line; this module is a pure distance computer.
"""

import math


def distance_mm(p1, p2):
    """Return the 3D Euclidean distance (mm) between two patient-coord points.

    Parameters
    ----------
    p1, p2 : (x, y, z) in mm
    """
    return math.sqrt((p2[0] - p1[0]) ** 2 +
                     (p2[1] - p1[1]) ** 2 +
                     (p2[2] - p1[2]) ** 2)
