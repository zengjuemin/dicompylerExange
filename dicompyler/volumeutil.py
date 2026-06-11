#!/usr/bin/env python
# -*- coding: utf-8 -*-
# volumeutil.py
"""Shared volume utilities for dicompyler 3D / MPR features.

Builds an HU volume from the CT images already loaded in dicompyler
(a list of dicompylercore DicomParser objects), provides coronal/sagittal
reslicing, extracts RTSTRUCT contours, and serializes everything to an
.npz file for the out-of-process Qt/VTK 3D viewer.

No GUI imports here so this module stays headless-testable.
"""

import logging
import numpy as np

logger = logging.getLogger('dicompyler.volumeutil')


def build_hu_volume(images):
    """Build a Hounsfield Unit volume from loaded CT images.

    Parameters
    ----------
    images : list
        List of dicompylercore DicomParser objects (msg['images']).

    Returns
    -------
    dict with keys:
        volume  : int16 ndarray, shape (Z, Y, X), Hounsfield Units
        spacing : float64 ndarray (z, y, x) in mm
        origin  : float64 ndarray (x, y, z) patient coords of first slice
        window  : float, default window
        level   : float, default level

    Raises
    ------
    ValueError
        If fewer than 2 images, or rows/columns are inconsistent.
    """
    if not images or len(images) < 2:
        raise ValueError(
            "Need at least 2 image slices to build a volume (got %d)." %
            (len(images) if images else 0))

    # Sort slices by their physical location along the series normal.
    ordered = sorted(images, key=lambda im: im.GetImageLocation())

    first = ordered[0].GetImageData()
    rows, cols = int(first['rows']), int(first['columns'])
    # PixelSpacing is [row spacing (y), column spacing (x)].
    pix_y, pix_x = float(first['pixelspacing'][0]), float(first['pixelspacing'][1])

    slices = []
    for im in ordered:
        data = im.GetImageData()
        if int(data['rows']) != rows or int(data['columns']) != cols:
            raise ValueError(
                "Inconsistent slice dimensions: expected %dx%d, got %dx%d." %
                (rows, cols, int(data['rows']), int(data['columns'])))
        intercept, slope = im.GetRescaleInterceptSlope()
        hu = im.pixel_array.astype(np.float32) * slope + intercept
        slices.append(hu.astype(np.int16))

    volume = np.stack(slices, axis=0)  # (Z, Y, X)

    # Z spacing from the median of adjacent slice-location differences;
    # warn if the series is not uniformly spaced.
    locations = np.array([im.GetImageLocation() for im in ordered], dtype=np.float64)
    diffs = np.diff(locations)
    if len(diffs):
        spacing_z = float(np.median(np.abs(diffs)))
        if np.ptp(np.abs(diffs)) > 1e-3:
            logger.warning("Non-uniform slice spacing detected (range %.3f mm); "
                           "using median %.3f mm.", float(np.ptp(np.abs(diffs))),
                           spacing_z)
    else:
        spacing_z = 1.0
    if spacing_z <= 0:
        spacing_z = 1.0

    origin = np.array(first['position'], dtype=np.float64)
    window, level = ordered[len(ordered) // 2].GetDefaultImageWindowLevel()
    # Patient z of every volume slice, in volume order (for mapping contours).
    zpos = np.array([im.GetImageData()['position'][2] for im in ordered],
                    dtype=np.float64)
    orientation = np.array(first.get('orientation', [1, 0, 0, 0, 1, 0]),
                           dtype=np.float64)

    return {
        'volume': volume,
        'spacing': np.array([spacing_z, pix_y, pix_x], dtype=np.float64),
        'origin': origin,
        'zpos': zpos,
        'orientation': orientation,
        'window': float(window),
        'level': float(level),
    }


def is_axial_orientation(orientation, tol=1e-3):
    """True if the image orientation is axis-aligned axial (row +x, col +y).

    Structure rasterization for MPR assumes this standard orientation; other
    orientations (e.g. gantry tilt, oblique) are skipped by the caller.
    """
    return np.allclose(orientation, [1, 0, 0, 0, 1, 0], atol=tol)


def rasterize_structure(vol_data, planes):
    """Rasterize an RTSTRUCT's planar contours into a volume-aligned mask.

    Parameters
    ----------
    vol_data : dict
        Output of build_hu_volume (provides origin/spacing/zpos/orientation).
    planes : dict
        Structure planes: {z (str/float): [ {'data': Nx3, 'type': ...}, ...]}.

    Returns
    -------
    bool ndarray (Z, Y, X), or None if the orientation is not standard axial.
    """
    from PIL import Image, ImageDraw

    if not is_axial_orientation(vol_data['orientation']):
        logger.warning("Non-axial orientation; skipping MPR structure overlay.")
        return None

    z, y, x = vol_data['volume'].shape
    origin = vol_data['origin']
    spacing = vol_data['spacing']  # (z, y, x)
    zpos = vol_data['zpos']
    half_z = (spacing[0] / 2.0) + 1e-3

    mask = np.zeros((z, y, x), dtype=bool)
    for contours in planes.values():
        for contour in contours:
            pts = np.asarray(contour['data'], dtype=np.float64)
            if pts.ndim != 2 or pts.shape[0] < 3:
                continue
            zi = int(np.argmin(np.abs(zpos - pts[0, 2])))
            if abs(zpos[zi] - pts[0, 2]) > half_z:
                continue
            xi = (pts[:, 0] - origin[0]) / spacing[2]
            yi = (pts[:, 1] - origin[1]) / spacing[1]
            poly = list(zip(xi.tolist(), yi.tolist()))
            img = Image.new('1', (x, y), 0)
            ImageDraw.Draw(img).polygon(poly, fill=1)
            mask[zi] |= np.array(img, dtype=bool)
    return mask


def reslice_coronal(volume, y_index):
    """Return the coronal (XZ) plane at the given Y index. Shape (Z, X)."""
    y_index = int(np.clip(y_index, 0, volume.shape[1] - 1))
    return volume[:, y_index, :]


def reslice_sagittal(volume, x_index):
    """Return the sagittal (YZ) plane at the given X index. Shape (Z, Y)."""
    x_index = int(np.clip(x_index, 0, volume.shape[2] - 1))
    return volume[:, :, x_index]


def extract_rtss_polylines(rtss, structures):
    """Extract RTSTRUCT contours in patient coordinates.

    Parameters
    ----------
    rtss : DicomParser
        Parsed RT Structure Set.
    structures : dict
        Output of rtss.GetStructures() (id -> structure info).

    Returns
    -------
    list of dict, one per structure:
        {'name': str, 'color': (r, g, b) 0-255, 'contours': [Nx3 ndarray, ...]}
    """
    result = []
    coords = rtss.GetStructureCoordinates  # callable id -> {z: [planes]}
    for roi_id, info in structures.items():
        try:
            planes = coords(roi_id)
        except Exception:
            logger.warning("Could not read coordinates for structure %s", roi_id)
            continue
        contours = []
        for z, plane_list in planes.items():
            for plane in plane_list:
                pts = np.array(plane['data'], dtype=np.float64)
                if pts.ndim == 2 and pts.shape[0] >= 3:
                    contours.append(pts)
        if not contours:
            continue
        color = info.get('color', np.array([255, 0, 0]))
        result.append({
            'name': info.get('name', str(roi_id)),
            'color': tuple(int(c) for c in color[:3]),
            'contours': contours,
        })
    return result


def dump_npz(path, vol_data, structures=None):
    """Serialize volume (+optional structures) to an .npz for the 3D viewer.

    Parameters
    ----------
    path : str
        Output .npz path.
    vol_data : dict
        Output of build_hu_volume.
    structures : list, optional
        Output of extract_rtss_polylines.
    """
    payload = {
        'volume': vol_data['volume'],
        'spacing': vol_data['spacing'],
        'origin': vol_data['origin'],
        'window': np.array([vol_data['window'], vol_data['level']], dtype=np.float64),
    }
    if structures:
        # Stored as an object array of dicts; viewer loads with allow_pickle.
        payload['structs'] = np.array(structures, dtype=object)
    np.savez_compressed(path, **payload)
