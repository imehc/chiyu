# 武隆道路资源来源

区域中心 WGS84 `(107.72, 29.44)`，核心 6×6 km，外围 12×12 km。道路平面来自真实路网；高程、路宽、设施和植被位置为示例估算，不代表工程测量成果。

## 道路与材质

- 道路：OpenFreeMap / OpenMapTiles / OpenStreetMap，EPSG:4326，快照 `20261115_080022_pt`，提取层级 14。来源明细保存在 `roads.geojson.source`。
- 路线使用提取文件内 Feature 398 和 205＋7；这些编号不是 OSM way ID。道路与漫游共用 ENU 坐标，弯道偏移限制约 1.35 米，车道另偏移 1.5 米。
- [OpenStreetMap © contributors，ODbL 1.0](https://www.openstreetmap.org/copyright)。
- Poly Haven CC0 实拍材质：[沥青](https://polyhaven.com/a/clean_asphalt)、[混凝土](https://polyhaven.com/a/concrete_wall_007)、[岩石](https://polyhaven.com/a/rock_boulder_dry)、[金属](https://polyhaven.com/a/metal_plate_02)，2K 颜色、法线与粗糙度。金属图去除大尺度锈迹和板材接缝。
- Poly Haven CC0 植被：[树木](https://polyhaven.com/a/fir_sapling_medium)、[灌木](https://polyhaven.com/a/shrub_02)、[草丛](https://polyhaven.com/a/grass_medium_02)。树干与叶片共享实例变换；备用树源为 [pine_sapling_small](https://polyhaven.com/a/pine_sapling_small)。[许可](https://polyhaven.com/license)。

## 地形

- Copernicus GLO-30 DSM，约 30 米，可能包含植被和地物表面。
- [源 GeoTIFF](https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N29_00_E107_00_DEM/Copernicus_DSM_COG_10_N29_00_E107_00_DEM.tif)；[开放目录](https://registry.opendata.aws/copernicus-dem/)。
- 使用 [EGM2008 格网](https://cdn.proj.org/us_nga_egm08_25.tif) 完成正高到 WGS84 椭球高转换：`h = H + N`。
- 格式为 Quantized Mesh，EPSG:4326/TMS，0～14 级，含父级与根瓦片；二进制不预压缩。
- Copernicus DEM GLO-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018。[许可](https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM)。

## 影像

- 在线：[Esri World Imagery](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer)，运行时直接请求，不缓存重新发布服务影像。
- 2026-11-23 查询中心点：Vantor Vivid / WV02，0.5 米，标注位置精度 5 米，拍摄日期 2018-10-31；不代表整个区域一致或近期数据。[服务条款](https://goto.arcgisonline.com/maps/World_Imagery)。
- 在线标注：Esri, Vantor, Earthstar Geographics, and the GIS User Community。
- 本地：Sentinel-2 L2A，`S2A_T48RYT_20250613T033926_L2A`，2025-06-13，10 米 RGB。[源 COG](https://e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com/sentinel-2-c1-l2a/48/R/YT/2025/6/S2A_T48RYT_20250613T033926_L2A/TCI.tif)；[开放目录](https://registry.opendata.aws/sentinel-2-c1-l2a/)；[检索目录](https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a)。
- 本地影像为 EPSG:3857/XYZ，8～14 级、256 像素 PNG；实际区域云影检查和来源细节保存在 `imagery/manifest.json`。
- 本地标注：Contains modified Copernicus Sentinel data (2025)。[许可](https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice)。

重建方法见 [制作说明](../../../tools/road-assets/README.md)。高分辨率影像不增加 DEM 几何精度，周边环境尚未使用当地实景三维数据。
