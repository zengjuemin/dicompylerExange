- dicompyler 的定位是：
```
DICOM RT Viewer
├── CT浏览
├── RT Structure显示
├── RT Dose显示
├── DVH计算
└── 放疗计划分析
```
- 它内部主要使用：  
- pydicom  
- numpy  
- matplotlib
- 进行二维切片显示。

- 真正的 3D 重建通常需要：
- SimpleITK（读取与重采样）  
- VTK（Marching Cubes / Volume Rendering）  
- PyVista（VTK封装）  

## 方案分层关系
```
DICOM CT Series
      │
      ▼
SimpleITK读取
(方案1)
      │
      ▼
Volume构建
(方案2)
      │
      ▼
HU处理
(方案3)
      │
      ▼
┌───────────────┬─────────────────┐
│               │                 │
▼               ▼                 ▼
MarchingCubes   Surface Mesh      Volume Rendering
(方案4)         (方案4变体)        (方案5)
```
### 方案1：从 dicompyler 获取 CT Series
- dicompyler 已经能加载 CT Series：  
```
from dicompylercore import dicomparser
dp = dicomparser.DicomParser("ct.0.dcm")
ds = dp.ds
print(ds.SeriesInstanceUID)
```
- 但它不会直接生成 Volume。  
- 通常要自己读取整个目录：  
```
 import SimpleITK as sitk

reader = sitk.ImageSeriesReader()

series_ids = reader.GetGDCMSeriesIDs("./CT")

series_files = reader.GetGDCMSeriesFileNames(
    "./CT",
    series_ids[0]
)

reader.SetFileNames(series_files)

image = reader.Execute()
```
- 得到：  
```
image.GetSize()
```
- 如：
```
(512, 512, 280)
```
- 这才是真正的三维 CT。
### 方案2：生成 Volume
- 转换为 numpy：  
```
import SimpleITK as sitk

volume = sitk.GetArrayFromImage(image)

print(volume.shape)
```
- 输出：
```
(280,512,512)
```
- 对应：
```
Z = 280 slices
Y = 512
X = 512
```
### 方案3：HU值转换
- CT重建必须使用 Hounsfield Unit。
- 读取 DICOM：  
```
import pydicom

ds = pydicom.dcmread("ct.0.dcm")

slope = ds.RescaleSlope
intercept = ds.RescaleIntercept
```
- 转换：
```
hu = pixel_array * slope + intercept
```
- SimpleITK 通常已经自动处理。  

### 方案4：VTK 三维重建
- 最常见：
```
import vtk

mc = vtk.vtkMarchingCubes()

mc.SetInputData(vtk_image)

mc.SetValue(0,300)

mc.Update()
```
- 生成：骨骼表面模型
- 类似
```
CT
 ↓
HU阈值
 ↓
Marching Cubes
 ↓
Mesh
 ↓
STL/OBJ
```
### 方案5：Volume Rendering
- 现代阅片软件不用 Marching Cubes。 而是：
```
 vtkSmartVolumeMapper
```
- 如：
```
mapper = vtk.vtkSmartVolumeMapper()

mapper.SetInputData(vtk_image)
```
- 设置透明度
```
opacity = vtk.vtkPiecewiseFunction()

opacity.AddPoint(-1000,0)
opacity.AddPoint(-500,0.05)
opacity.AddPoint(300,0.4)
opacity.AddPoint(1500,1)
```
- 效果类似：  
- 3D Slicer  
- MIM  
- Eclipse  
- RayStation  
- 看到整个患者身体。  

### 如果是 dicompyler + RTSTRUCT
- 更有价值的是：
```
CT Volume
+
RT Structure
```
- 流程：  
```
RTSTRUCT
    ↓
轮廓ContourSequence
    ↓
Mask
    ↓
VTK PolyData
    ↓
3D显示
```
- 例如：
```
PTV
CTV
BODY
LUNG
HEART
```
-都能变成三维模型。  

### dicompyler 生态中的标准方案
- 很多项目实际上这样做：
```
dicompyler-core
    ↓
读取RTSTRUCT
    ↓
SimpleITK
    ↓
CT Volume

VTK
    ↓
Volume Rendering

PyQt6
    ↓
UI显示
```
- 架构
```
PyQt6
├── Axial View
├── Coronal View
├── Sagittal View
├── 3D Volume
└── RT Structure
```
- 现在工程中已经有了RT Structure，需要相机加上前面的几个view，如有现在相似的，侧以现在已的为准

### 关于新架构的相关事宜
- 1：新增功能模块，要充分考虑现在整个结构，尽量保持现有架构基础上进行合理的扩充  
- 2：关于引进vtk相关包及功能实现，可以参考 @/Users/zengjuemin/Documents/python_workspace/sdy_workspace/20251110dev/metageologicalmodeling_macos
- 的相关部分  
- 3：对于已有界面，需要新增的view，同样以tab方式新增加载，对于需要新增的功能与菜单也是现有位置上增加





