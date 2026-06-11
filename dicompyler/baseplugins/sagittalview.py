#!/usr/bin/env python
# -*- coding: utf-8 -*-
# sagittalview.py
"""dicompyler plugin that displays the CT volume in the sagittal plane."""

from dicompyler.baseplugins.mprbase import MPRViewPanel


def pluginProperties():
    """Properties of the plugin."""
    props = {}
    props['name'] = 'Sagittal View'
    props['description'] = "Display the CT volume resliced in the sagittal plane"
    props['author'] = 'dicompyler'
    props['version'] = "0.1.0"
    props['plugin_type'] = 'main'
    props['plugin_version'] = 1
    props['min_dicom'] = ['images']
    props['recommended_dicom'] = ['images']
    return props


def pluginLoader(parent):
    """Function to load the plugin."""
    return MPRViewPanel(parent, 'sagittal')
