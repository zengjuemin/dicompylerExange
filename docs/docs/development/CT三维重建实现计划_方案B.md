# CT 三维重建（Volume Rendering）实现计划 — 方案 B

> 配套需求文档：`关于扩展dicompyler功能实现CT三维重建（Volume Rendering的说明.md`
> 本文为落地实现计划，经多轮评估后定稿。**当前阶段仅规划，不写实现代码。**

---

## 1. 决策记录（为什么是方案 B）

| 议题 | 结论 | 理由 |
|---|---|---|
| GUI 框架 | **主框架保持 wxPython 4.2.5** | dicompyler 现状即 wx；需求文档画的 PyQt6 与现实不符；需求 line 228 要求「在现有架构基础上扩充」 |
| 3D 渲染库 | **VTK 9.x + PyQt5** | VTK 是事实标准；参考项目 `metageologicalmodeling_macos` 用 PyQt5（291 处 import），VTK 渲染逻辑可直接复用 |
| 3D 视图集成方式 | **独立 PyQt5 子进程窗口**（非 wx tab） | macOS 主线程只能一个 native runloop，wx 与 Qt 同进程混跑必崩；跨 toolkit 把 Qt 窗口 reparent 进 wx notebook 在 macOS 基本不可行。独立进程 = 两个事件循环物理隔离，零冲突，最稳 |
| Coronal / Sagittal | **wx tab，纯 numpy + matplotlib(wxmpl)** | MPR 重切片只是 numpy 切片，不需要 VTK，不碰 Qt，可作为 wx notebook tab，符合 line 231「tab 方式新增」 |
| Volume 读取 | **复用内存中已加载 images，不引入 SimpleITK** | dicompyler 已把整套 CT 解析为 dicomparser 对象 list（`msg['images']`），含 `get_pixel_array` / `GetImageData` / `GetRescaleInterceptSlope`，足以拼出 HU volume |

被否方案：
- **方案 A（全迁 Qt）**：净工作量 ≈ 重写 ~5000 行 GUI + 重建 9 套 xrc 布局，全有或全无、无测试兜底，平价迁移一次成功率约 40–55%。风险过大，否决。
- **wx+Qt 同进程混用**：macOS 事件循环冲突，否决。

---

## 2. 目标架构

```
dicompyler (wxPython 主进程)
├── 现有 tabs：2D View / DVH / Tree View ...（不改）
├── 新 wx tab：Coronal View   ← 纯 numpy reslice + wxmpl，无 Qt
├── 新 wx tab：Sagittal View  ← 纯 numpy reslice + wxmpl，无 Qt
└── 新菜单：Tools ▸ "3D Volume View…"
        │  1. 用共享模块把当前患者 images 拼成 HU volume + spacing
        │  2.（可选）收集 RTSTRUCT 轮廓
        │  3. 序列化到临时 .npz
        │  4. subprocess.Popen([python, viewer3d_qt.py, tmp.npz])
        ▼
   独立 PyQt5 进程：viewer3d_qt.py
   └── QVTKRenderWindowInteractor 窗口
        ├── vtkSmartVolumeMapper + vtkPiecewiseFunction（需求方案5）
        ├── 预设 transfer function：骨/软组织/肺
        └── RTSTRUCT 轮廓 → vtkPolyData 叠加（需求可选项）
```

数据单向流动（主进程 → 临时文件 → 子进程）。3D 窗口只读快照，关闭即销毁，不回写主进程，避免双向同步复杂度。

---

## 3. 依赖清单

新增（写入 `requirements.txt`，并在 setup.py `requires` 同步）：

```
vtk>=9.3            # 含 vtkmodules.qt.QVTKRenderWindowInteractor
PyQt5>=5.15         # 仅 3D 子进程使用，主进程不 import
```

- **不**引入 SimpleITK（volume 从内存 images 构建）。
- VTK 9.3+ 兼容 Python 3.12 / numpy 2.x（当前环境 py3.12.13 / numpy 2.4.6）。
- 安装验证：
  ```bash
  python3 -c "import vtk; print(vtk.vtkVersion.GetVTKVersion())"
  python3 -c "from PyQt5.QtWidgets import QApplication; print('qt ok')"
  python3 -c "from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor; print('vtk-qt ok')"
  ```

---

## 4. 新增文件清单

```
dicompyler/
├── volumeutil.py                  # 【共享】images → HU volume + spacing；MPR 重切片；RTSTRUCT 提取
├── baseplugins/
│   ├── coronalview.py             # wx 插件：冠状面 tab
│   ├── coronalview.xrc            # 复制改写自 2dview.xrc
│   ├── sagittalview.py            # wx 插件：矢状面 tab
│   └── sagittalview.xrc
└── viewer3d/
    ├── __init__.py
    ├── viewer3d_qt.py             # 独立 PyQt5+VTK 子进程入口（python viewer3d_qt.py tmp.npz）
    ├── volume_render.py           # vtkImageData 构建 + SmartVolumeMapper + transfer function
    └── struct_mesh.py             # RTSTRUCT 轮廓 → vtkPolyData
```

主进程改动文件：
- `main.py`：Tools 菜单新增 "3D Volume View…" 项 + 回调（导出 npz、起子进程）。仅新增，不改既有逻辑。
- `requirements.txt` / `setup.py`：加依赖。

---

## 5. 共享模块设计：`volumeutil.py`（无 GUI，可 headless 测试）

职责（纯函数，输入 dicompyler 的 images list）：

1. `build_hu_volume(images) -> (volume, spacing, origin)`
   - 按 `ImagePositionPatient` 的 z 排序 images
   - 逐片 `get_pixel_array()`，应用 `GetRescaleInterceptSlope()` → HU
   - 堆叠成 `(Z, Y, X)` int16 ndarray
   - spacing = (z 间距由相邻 position 差推导, pixelspacing_y, pixelspacing_x)
   - 校验：片数 ≥ 2、z 间距一致（不一致告警）、rows/cols 一致

2. `reslice_coronal(volume, y_index) -> 2D ndarray`、`reslice_sagittal(volume, x_index) -> 2D ndarray`
   - 供 Coronal/Sagittal 插件用，纯 numpy 索引

3. `extract_rtss_polylines(rtss_parser, structures) -> dict`
   - 复用现有 `GetStructureCoordinates` / contour 逻辑，输出每个结构的轮廓点（病人坐标系），供 3D 子进程构 mesh

4. `dump_npz(path, volume, spacing, origin, structures=None)` / IPC 约定的 schema

设计要点：volume 构建逻辑只此一份，三个视图 + 3D 全部复用，避免重复与坐标系不一致。

---

## 6. IPC 约定（主进程 ↔ 3D 子进程）

- 格式：`numpy.savez_compressed` 临时文件（`tempfile.mkstemp(suffix='.npz')`）
- 内容 schema：
  ```
  volume   : int16 (Z,Y,X) HU
  spacing  : float64 (3,)  (z, y, x) mm
  origin   : float64 (3,)
  window   : float64 (2,)  默认窗宽窗位（取自 image.GetDefaultImageWindowLevel）
  structs  : (可选) object 数组，每元素 {name, color, contours:[Nx3,...]}
  ```
- 启动：`subprocess.Popen([sys.executable, viewer3d_qt.py, npz_path])`，子进程退出后自删临时文件
- 失败兜底：vtk/PyQt5 未安装时，主进程捕获 ImportError/启动失败，弹 wx 提示「请先 pip install vtk PyQt5」，不影响主程序

---

## 7. 分阶段实施计划

> 每阶段独立可交付、可单独验证。顺序按风险与依赖排，先低风险快速见效。

### Phase 0 — 共享 volume 基础（无 GUI）
- 实现 `volumeutil.build_hu_volume` + `reslice_*` + `dump_npz`
- **verify**：写一个 headless 脚本，用 `testdata/` 里的 CT series 跑 `build_hu_volume`，断言 shape=(Z,512,512)、HU 范围合理（空气 ≈ -1000、骨 > 300）、spacing 为正。
- 产出：可被后续所有阶段复用的纯数据层。

### Phase 1 — Coronal + Sagittal wx tabs（无新依赖）
- 复制 `2dview.py` / `2dview.xrc` 改成 coronal/sagittal 插件
- `OnUpdatePatient` 里调用 `build_hu_volume` 缓存 volume；滚轮/滑块切换 y(冠状)/x(矢状) index，调 `reslice_*` 显示
- 复用 2dview 的窗宽窗位、缩放交互；结构轮廓叠加可后置
- **verify**：加载 CT → 两个新 tab 出现 → 冠状/矢状切片正确（人体上下/左右朝向对）、滚轮切换流畅、窗宽窗位可调。
- 风险最低，不引入 vtk/Qt，先落地见效。

### Phase 2 — 3D Volume Rendering 子进程（核心）
- 新增依赖 vtk + PyQt5（先装、先跑通安装验证）
- `viewer3d_qt.py`：QApplication + QMainWindow + QVTKRenderWindowInteractor，读 npz
- `volume_render.py`：npz → `vtkImageData`（vtkmodules numpy_support，设置 spacing/origin）→ `vtkSmartVolumeMapper` + `vtkVolumeProperty` + `vtkPiecewiseFunction`（不透明度）+ `vtkColorTransferFunction`
  - 预设 transfer function：骨窗(AddPoint -1000→0, -500→0.05, 300→0.4, 1500→1，对应需求方案5)、软组织、肺，下拉切换
- `main.py`：Tools 菜单加 "3D Volume View…"，回调导出 npz + Popen
- **verify**：菜单点击 → 独立窗口弹出 → 看到整个患者 3D 体渲染、可旋转缩放 → 切换预设 transfer function 效果变化 → 关闭窗口主程序正常、临时文件清理。

### Phase 3 — RTSTRUCT 3D mesh 叠加（需求可选项，依赖 Phase 2）
- `volumeutil.extract_rtss_polylines` 收集轮廓写入 npz `structs`
- `struct_mesh.py`：每结构轮廓 → `vtkPolyData`（逐层 contour 连成 polyline / 三角化），按结构颜色，半透明叠加到体渲染场景
- 3D 窗口加结构显隐勾选列表
- **verify**：含 RTSTRUCT 的病例 → 3D 窗口显示 PTV/BODY/LUNG 等结构外形，颜色与 2D 一致，可单独显隐。

### Phase 4 — 集成打磨
- 错误兜底（依赖缺失提示、空 volume / 单片序列保护、非 CT 模态禁用菜单）
- 3D 子进程默认窗位、相机初始视角、坐标轴 widget（参考项目 `axes_widget.py` 可复用）
- 临时文件生命周期、子进程异常退出日志
- README / 本文档更新使用说明
- **verify**：异常路径都有友好提示不崩；正常流程端到端走通。

---

## 8. 关键坐标系/朝向注意点

- HU volume 轴序 `(Z, Y, X)`，与 SimpleITK 习惯一致；VTK `vtkImageData` 需正确设 spacing/origin，否则 3D 比例失真。
- DICOM `PatientPosition`（HFS/FFS 等）影响左右/前后朝向；Coronal/Sagittal 显示与 3D 朝向需按 `ImageOrientationPatient` 校正，复用 2dview 已有的 `is_head_first_orientation` / prone/feetfirst 处理逻辑，避免左右镜像。
- RTSTRUCT 轮廓在病人坐标系，转 VTK 世界坐标要与 volume 的 origin/spacing 对齐。

---

## 9. 风险与回退

| 风险 | 应对 |
|---|---|
| vtk/PyQt5 在目标机装不上 | 主程序不硬依赖，缺失时仅禁用 3D 菜单 + 提示；Coronal/Sagittal 不受影响仍可用 |
| z 间距不均匀（变层厚扫描） | build 时检测并告警；3D 用平均 spacing 或按实际 position 重采样（Phase 4 增强） |
| 大 volume（如 512×512×500）内存/性能 | SmartVolumeMapper 自动选 GPU/CPU；npz 压缩传输；必要时下采样预览 |
| 子进程与主进程 Python 环境不一致 | 用 `sys.executable` 起子进程，保证同解释器同环境 |

---

## 10. 当前状态

- [x] 需求分析、现状架构勘查、框架决策
- [x] Phase 0：`dicompyler/volumeutil.py` 共享层（testdata 验证）
- [x] Phase 1：`baseplugins/mprbase.py` + `coronalview.py` + `sagittalview.py`（冠状/矢状 wx tab，headless wx 渲染验证）
- [x] Phase 2：`viewer3d/`（volume_render + struct_mesh + viewer3d_qt）+ main.py Tools 菜单接入；vtk/PyQt5 加入依赖
- [x] Phase 3：RTSTRUCT 3D 轮廓叠加（viewer 左侧 dock 显隐）
- [x] Phase 4：依赖预检、CT-only 菜单、前位初始相机、README

- [x] MPR 结构叠加（方案 A）：`volumeutil.rasterize_structure` 把勾选结构栅格化为体素 mask，Coronal/Sagittal 取切片半透明 alpha 混合叠加；`mprbase` 订阅 `structures.checked`，按勾选惰性建 mask + 缓存。仅标准轴位 orientation（`is_axial_orientation`），非轴位跳过并告警。

**已知限制/可选未做**：变层厚 CT 的体素重采样（当前用中位 z 间距并告警）；MPR 叠加假设标准轴位。

**待用户验证**：交互式 GUI 实跑（加载 CT → 出 Coronal/Sagittal tab；Tools ▸ 3D Volume View 弹独立窗口可旋转、切预设、显隐结构）。
