#!/usr/bin/env python
# -*- coding: utf-8 -*-
# mprbase.py
"""Shared base panel for dicompyler MPR (coronal/sagittal) view plugins.

This module has no pluginProperties, so the plugin loader imports it but
main.py skips it (main.py only registers modules exposing pluginProperties).
The coronalview / sagittalview plugins subclass MPRViewPanel.
"""

import wx
from pubsub import pub
import numpy as np
from PIL import Image
from dicompyler import guiutil, util, volumeutil
from dicompyler import crosshair
from dicompyler import ruler


class MPRViewPanel(wx.Panel):
    """Display a coronal or sagittal reslice of the CT volume."""

    def __init__(self, parent, plane):
        wx.Panel.__init__(self, parent)
        # plane is 'coronal' (resliced along Y) or 'sagittal' (along X)
        self.plane = plane
        self.volume = None
        self.vol_data = None
        self.spacing = None
        self.structures = {}
        self._mask_cache = {}
        self.struct_fill_opacity = 0.4
        self.window = 0
        self.level = 0
        self.index = 0
        self.nslices = 0
        self.zoom = 1
        self.pan = [0, 0]
        self.bwidth = 0
        self.bheight = 0
        self.mousepos = wx.Point(0, 0)
        self._origin = None          # patient (x, y, z) of volume corner
        self._sp = None              # spacing (z_sp, y_sp, x_sp)
        self._transx = 0.0
        self._transy = 0.0
        self._crosshair_pt = None    # (px, py, pz) patient mm or None
        self.mouse_in_window = False
        self._ruler_active = False   # True while drawing a measurement
        self._ruler_start = None     # (px, py, pz) patient mm
        self._ruler_end = None       # (px, py, pz) patient mm (None until 2nd click)

        # Toolbar buttons (same bitmaps as 2D View)
        zoominbmp = wx.Bitmap(util.GetResourcePath('magnifier_zoom_in.png'))
        zoomoutbmp = wx.Bitmap(util.GetResourcePath('magnifier_zoom_out.png'))
        toolsbmp = wx.Bitmap(util.GetResourcePath('cog.png'))
        self.tools = []
        self.tools.append({'label': "Zoom In", 'bmp': zoominbmp,
                           'shortHelp': "Zoom In",
                           'eventhandler': self.OnZoomIn})
        self.tools.append({'label': "Zoom Out", 'bmp': zoomoutbmp,
                           'shortHelp': "Zoom Out",
                           'eventhandler': self.OnZoomOut})
        self.tools.append({'label': "Tools", 'bmp': toolsbmp,
                           'shortHelp': "Tools",
                           'eventhandler': self.OnTools})

        self.SetBackgroundColour(wx.Colour(0, 0, 0))
        self.Bind(wx.EVT_PAINT, self.OnPaint)
        self.Bind(wx.EVT_SIZE, self.OnSize)
        self.Bind(wx.EVT_WINDOW_DESTROY, self.OnDestroy)
        self.Bind(wx.EVT_MOUSEWHEEL, self.OnMouseWheel)
        self.Bind(wx.EVT_KEY_DOWN, self.OnKeyDown)
        self.Bind(wx.EVT_LEFT_DOWN, self.OnMouseDown)
        self.Bind(wx.EVT_RIGHT_DOWN, self.OnMouseDown)
        self.Bind(wx.EVT_MOTION, self.OnMotion)
        self.Bind(wx.EVT_ENTER_WINDOW, self.OnMouseEnter)
        self.Bind(wx.EVT_LEAVE_WINDOW, self.OnMouseLeave)

        pub.subscribe(self.OnUpdatePatient, 'patient.updated.parsed_data')
        pub.subscribe(self.OnStructureCheck, 'structures.checked')
        pub.subscribe(self.OnCrosshairChanged, 'crosshair.changed')

    # ------------------------------------------------------------------ data

    def OnUpdatePatient(self, msg):
        """Build the HU volume when patient data is (re)loaded."""
        self.volume = None
        self.vol_data = None
        self._crosshair_pt = None
        self._mask_cache = {}
        if 'images' in msg and len(msg['images']) >= 2:
            try:
                data = volumeutil.build_hu_volume(msg['images'])
            except ValueError:
                self.Refresh()
                return
            self.vol_data = data
            self.volume = data['volume']
            self.spacing = data['spacing']
            self._origin = (float(data['origin'][0]), float(data['origin'][1]),
                            float(data['origin'][2]))
            self._sp = (float(data['spacing'][0]), float(data['spacing'][1]),
                        float(data['spacing'][2]))
            self.window = data['window']
            self.level = data['level']
            axis = 1 if self.plane == 'coronal' else 2
            self.nslices = self.volume.shape[axis]
            self.index = self.nslices // 2
        self.SetFocus()
        self.Refresh()

    def OnStructureCheck(self, msg):
        """Track which structures are checked for MPR overlay."""
        self.structures = msg
        # Drop cached masks for structures that are no longer checked.
        for key in list(self._mask_cache):
            if key not in self.structures:
                del self._mask_cache[key]
        self.Refresh()

    def _get_structure_mask(self, key, structure):
        """Return the volume-aligned mask for a structure, building it once."""
        if key not in self._mask_cache:
            self._mask_cache[key] = volumeutil.rasterize_structure(
                self.vol_data, structure['planes'])
        return self._mask_cache[key]

    def OnCrosshairChanged(self, x, y, z):
        """Navigate slice to the crosshair position from another view."""
        if self._origin is None:
            return
        px, py, pz = float(x), float(y), float(z)
        self._crosshair_pt = (px, py, pz)
        if self.plane == 'coronal':
            target = int(round((py - self._origin[1]) / self._sp[1]))
            if 0 <= target < self.volume.shape[1]:
                self.index = target
        else:  # sagittal
            target = int(round((px - self._origin[0]) / self._sp[2]))
            if 0 <= target < self.volume.shape[2]:
                self.index = target
        self.Refresh()

    def _patient_to_display(self, px, py, pz):
        """Convert patient mm → display pixel (accounting for flip/resize/zoom/pan)."""
        rows = self.volume.shape[0]
        row_mm = self._sp[0]
        if self.plane == 'coronal':
            col_mm = self._sp[2]
            col = (px - self._origin[0]) / self._sp[2]
            zi = (pz - self._origin[2]) / self._sp[0]
        else:
            col_mm = self._sp[1]
            col = (py - self._origin[1]) / self._sp[1]
            zi = (pz - self._origin[2]) / self._sp[0]
        # flip Z: row 0→highest Z (rows-1 in volume)
        row_before_flip = rows - 1 - zi
        new_h = max(1, int(round(rows * row_mm / col_mm)))
        row_disp = row_before_flip * new_h / rows
        dx = col * self.zoom + self._transx * self.zoom
        dy = row_disp * self.zoom + self._transy * self.zoom
        return dx, dy

    def _display_to_patient(self, screen_x, screen_y):
        """Convert display pixel → patient mm (for mouse-to-crosshair publish)."""
        bx = screen_x / self.zoom - self._transx
        by = screen_y / self.zoom - self._transy
        rows = self.volume.shape[0]
        row_mm = self._sp[0]
        col_mm = self._sp[2] if self.plane == 'coronal' else self._sp[1]
        new_h = max(1, int(round(rows * row_mm / col_mm)))
        row_before_flip = by * rows / new_h
        zi = rows - 1 - row_before_flip
        pz = self._origin[2] + zi * self._sp[0]
        if self.plane == 'coronal':
            px = self._origin[0] + bx * self._sp[2]
            py = self._origin[1] + self.index * self._sp[1]
        else:
            py = self._origin[1] + bx * self._sp[1]
            px = self._origin[0] + self.index * self._sp[2]
        return px, py, pz

    def _get_plane(self):
        """Return the current resliced 2D HU plane (rows=Z, cols=in-plane)."""
        if self.plane == 'coronal':
            return volumeutil.reslice_coronal(self.volume, self.index)
        return volumeutil.reslice_sagittal(self.volume, self.index)

    def _apply_window_level(self, plane):
        """Map an HU plane to an 8-bit grayscale array using window/level."""
        low = self.level - self.window / 2.0
        high = self.level + self.window / 2.0
        if high <= low:
            high = low + 1.0
        out = (plane.astype(np.float32) - low) / (high - low)
        np.clip(out, 0, 1, out)
        return (out * 255).astype(np.uint8)

    def _build_bitmap(self):
        """Reslice + window/level + structure overlay + aspect -> wx.Bitmap."""
        plane = self._get_plane()
        # Flip Z so superior is at the top of the view.
        plane = np.flipud(plane)
        gray = self._apply_window_level(plane)
        rgb = np.repeat(gray[:, :, None], 3, axis=2)
        rgb = self._overlay_structures(rgb)
        im = Image.fromarray(rgb, 'RGB')
        # Correct anisotropic spacing: rows are Z, columns are in-plane.
        rows, cols = gray.shape
        row_mm = self.spacing[0]
        col_mm = self.spacing[2] if self.plane == 'coronal' else self.spacing[1]
        new_h = max(1, int(round(rows * row_mm / col_mm)))
        im = im.resize((cols, new_h), Image.BILINEAR)
        return wx.Bitmap(guiutil.convert_pil_to_wx(im))

    def _overlay_structures(self, rgb):
        """Alpha-blend checked structure masks onto the resliced RGB plane."""
        if not self.structures:
            return rgb
        a = self.struct_fill_opacity
        out = rgb.astype(np.float32)
        for key, structure in self.structures.items():
            mask = self._get_structure_mask(key, structure)
            if mask is None:
                continue
            if self.plane == 'coronal':
                m = mask[:, self.index, :]
            else:
                m = mask[:, :, self.index]
            m = np.flipud(m)
            if not m.any():
                continue
            color = np.array(structure['color'][:3], dtype=np.float32)
            out[m] = out[m] * (1 - a) + color * a
        return np.clip(out, 0, 255).astype(np.uint8)

    # ----------------------------------------------------------------- paint

    def OnPaint(self, evt):
        dc = wx.PaintDC(self)
        width, height = self.GetClientSize()
        try:
            gc = wx.GraphicsContext.Create(dc)
        except NotImplementedError:
            return
        if self.volume is None:
            font = wx.SystemSettings.GetFont(wx.SYS_DEFAULT_GUI_FONT)
            gc.SetFont(font, wx.WHITE)
            gc.DrawText("Load a CT series to view the %s plane." % self.plane,
                        25, 25)
            return

        bmp = self._build_bitmap()
        self.bwidth, self.bheight = bmp.GetWidth(), bmp.GetHeight()

        gc.PushState()
        gc.Scale(self.zoom, self.zoom)
        transx = self.pan[0] + (width - self.bwidth * self.zoom) / (2 * self.zoom)
        transy = self.pan[1] + (height - self.bheight * self.zoom) / (2 * self.zoom)
        self._transx = transx
        self._transy = transy
        gc.Translate(transx, transy)
        gc.DrawBitmap(bmp, 0, 0, self.bwidth, self.bheight)
        gc.PopState()

        # Crosshair overlay (screen coords, after PopState).
        if self._crosshair_pt is not None:
            cx, cy = self._patient_to_display(*self._crosshair_pt)
            w, h = self.bwidth, self.bheight
            if 0 <= cx and cx < w * self.zoom and 0 <= cy and cy < h * self.zoom:
                gc.SetPen(wx.Pen(wx.Colour(0, 255, 0), 1, wx.PENSTYLE_DOT))
                gc.StrokeLine(int(cx), 0, int(cx), height)
                gc.StrokeLine(0, int(cy), width, int(cy))

        # Ruler overlay (red line).
        if self._ruler_start is not None:
            sx, sy = self._patient_to_display(*self._ruler_start)
            if self._ruler_end is not None:
                ex, ey = self._patient_to_display(*self._ruler_end)
            else:
                # Drag endpoint: screen-relative mouse position.
                mp = self.ScreenToClient(wx.GetMousePosition())
                ex, ey = mp[0], mp[1]
            gc.SetPen(wx.Pen(wx.Colour(255, 0, 0), 2))
            gc.StrokeLine(int(sx), int(sy), int(ex), int(ey))
            # Draw end markers
            gc.SetBrush(wx.Brush(wx.Colour(255, 0, 0)))
            gc.DrawEllipse(int(sx)-3, int(sy)-3, 6, 6)
            gc.DrawEllipse(int(ex)-3, int(ey)-3, 6, 6)
            # Distance label
            if self._ruler_end is not None:
                d = ruler.distance_mm(self._ruler_start, self._ruler_end)
                midx = (sx + ex) / 2
                midy = (sy + ey) / 2
                gc.SetFont(wx.Font(11, wx.FONTFAMILY_DEFAULT,
                                   wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD),
                           wx.Colour(255, 0, 0))
                txt = "%.1f mm" % d
                te = gc.GetFullTextExtent(txt)
                gc.DrawText(txt, int(midx - te[0] / 2),
                            int(midy - te[1] - 5))

        font = wx.SystemSettings.GetFont(wx.SYS_DEFAULT_GUI_FONT)
        if guiutil.IsMac():
            font.SetPointSize(10)
        gc.SetFont(font, wx.WHITE)
        label = self.plane.capitalize()
        gc.DrawText("%s: %d/%d" % (label, self.index + 1, self.nslices), 10, 7)
        gc.DrawText("W/L: %g / %g" % (self.window, self.level), 10, height - 17)

    def OnSize(self, evt):
        self.Refresh()
        evt.Skip()

    # ---------------------------------------------------------------- events

    def OnMouseWheel(self, evt):
        if self.volume is None:
            return
        rot = evt.GetWheelRotation() / evt.GetWheelDelta()
        if rot >= 1 and self.index > 0:
            self.index -= 1
            self.Refresh()
        elif rot <= -1 and self.index < self.nslices - 1:
            self.index += 1
            self.Refresh()

    def OnMouseEnter(self, evt):
        self.mouse_in_window = True
        self.SetFocus()

    def OnMouseLeave(self, evt):
        self.mouse_in_window = False

    def OnKeyDown(self, evt):
        if self.volume is None:
            return
        key = evt.GetKeyCode()
        if key in (wx.WXK_UP, wx.WXK_PAGEUP) and self.index > 0:
            self.index -= 1
            self.Refresh()
        elif key in (wx.WXK_DOWN, wx.WXK_PAGEDOWN) and self.index < self.nslices - 1:
            self.index += 1
            self.Refresh()
        elif key == wx.WXK_HOME:
            self.index = 0
            self.Refresh()
        elif key == wx.WXK_END:
            self.index = self.nslices - 1
            self.Refresh()

    def OnMouseDown(self, evt):
        self.mousepos = evt.GetPosition()
        self.SetFocus()
        if self.volume is None:
            return
        # Ruler mode: left-click = start or finalize measurement
        if self._ruler_active and evt.LeftDown():
            px, py, pz = self._display_to_patient(evt.GetPosition()[0],
                                                   evt.GetPosition()[1])
            if self._ruler_start is None:
                self._ruler_start = (px, py, pz)
                self._ruler_end = None
            else:
                self._ruler_end = (px, py, pz)
                self._ruler_active = False  # measurement finalized
            self.Refresh()
        elif evt.LeftDown():
            px, py, pz = self._display_to_patient(evt.GetPosition()[0],
                                                   evt.GetPosition()[1])
            crosshair.publish(px, py, pz)

    def OnZoomIn(self, evt):
        self.zoom = self.zoom * 1.1
        self.Refresh()

    def OnZoomOut(self, evt):
        if self.zoom > 1:
            self.zoom = self.zoom / 1.1
            self.Refresh()

    def OnTools(self, evt):
        """Show a context menu for the built-in measurement tool."""
        menu = wx.Menu()
        rid = wx.NewId()
        label = u"✓ Measure Distance" if self._ruler_active else "Measure Distance"
        self.Bind(wx.EVT_MENU, self.OnRuler, id=rid)
        menu.Append(rid, label)
        cid = wx.NewId()
        self.Bind(wx.EVT_MENU, self.OnClearRuler, id=cid)
        menu.Append(cid, "Clear Measurement")
        self.PopupMenu(menu)
        menu.Destroy()

    def OnRuler(self, evt):
        """Toggle ruler measurement mode."""
        self._ruler_active = not self._ruler_active
        self._ruler_start = None
        self._ruler_end = None
        self.Refresh()

    def OnClearRuler(self, evt):
        """Clear the completed measurement."""
        self._ruler_start = None
        self._ruler_end = None
        self.Refresh()

    def OnMotion(self, evt):
        if self.volume is None:
            return
        if evt.LeftIsDown():
            delta = self.mousepos - evt.GetPosition()
            self.pan[0] -= delta[0] / self.zoom
            self.pan[1] -= delta[1] / self.zoom
            self.mousepos = evt.GetPosition()
            self.Refresh()
        elif evt.RightIsDown():
            delta = self.mousepos - evt.GetPosition()
            self.window -= delta[0]
            self.level -= delta[1]
            self.mousepos = evt.GetPosition()
            self.Refresh()
        # Ruler mode: update live endpoint while dragging (no pan/wl).
        if self._ruler_active and self._ruler_start is not None:
            self.Refresh()
            return
        # Always publish crosshair on mouse motion (follows cursor in realtime).
        if self.mouse_in_window:
            try:
                px, py, pz = self._display_to_patient(
                    evt.GetPosition()[0], evt.GetPosition()[1])
                crosshair.publish(px, py, pz)
            except Exception:
                pass

    def OnDestroy(self, evt):
        pub.unsubscribe(self.OnUpdatePatient, 'patient.updated.parsed_data')
        pub.unsubscribe(self.OnStructureCheck, 'structures.checked')
        pub.unsubscribe(self.OnCrosshairChanged, 'crosshair.changed')
