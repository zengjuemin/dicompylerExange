#!/usr/bin/env python
# -*- coding: utf-8 -*-
# crosshair.py
"""Crosshair linkage manager for the 2D / Coronal / Sagittal triad.

Publishes a single patient-coordinate position (x, y, z in mm) over pubsub
so every view can show a crosshair at the same anatomical point. The
reference PyQt6 signal-based design is re-expressed here with wx pubsub.

Topic: ``crosshair.changed`` — payload ``{'x': float, 'y': float, 'z': float}``
"""

from pubsub import pub


def publish(x, y, z):
    """Notify all views that the crosshair position has moved."""
    pub.sendMessage('crosshair.changed', x=float(x), y=float(y), z=float(z))
