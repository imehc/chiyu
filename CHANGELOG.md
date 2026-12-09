## [1.3.1](https://github.com/imehc/chiyu/compare/v1.3.0...v1.3.1) (2026-12-09)


### Bug Fixes

* **ci:** 修正 Cesium 回归测试缺少 asset 依赖 ([#227](https://github.com/imehc/chiyu/issues/227)) ([be032dd](https://github.com/imehc/chiyu/commit/be032dd5db976a68e68d3d3f59e412efe1cd7245))

# [1.3.0](https://github.com/imehc/imehc.github.io/compare/v1.2.2...v1.3.0) (2026-11-18)


### Bug Fixes

* 修正 Cesium 测量计算与结束交互 ([026424e](https://github.com/imehc/imehc.github.io/commit/026424eb839476c84aa8a34682bb59f421b2938e))
* 修正 Cesium 示例加载与资源清理 ([2adbdb7](https://github.com/imehc/imehc.github.io/commit/2adbdb714a28602e4ff6fdea98d4281a2ceaa11b))
* 修正 Three.js 示例交互与场景清理 ([2c8ca9b](https://github.com/imehc/imehc.github.io/commit/2c8ca9b92deb357f49dc6b28da83998766acd92a))
* 修正场景背景切换的加载提示清理 ([c1e1773](https://github.com/imehc/imehc.github.io/commit/c1e1773f3e512a7c592641d45a7d844b9d19d92a))
* 修正房子示例加载与标注清理 ([479247b](https://github.com/imehc/imehc.github.io/commit/479247b14d61ca2dfdabec841b5ba0b5e678c4b6))
* 修正物料拾取示例加载提示清理 ([9cc1599](https://github.com/imehc/imehc.github.io/commit/9cc1599d90b12db689476ea3f0e31ec2f653583d))
* 缩小源码弹窗标签栏高度 ([525689e](https://github.com/imehc/imehc.github.io/commit/525689ee89348844faa6c029dd5bc920057e34fc))
* 默认折叠操作面板并移除空面板 ([0234322](https://github.com/imehc/imehc.github.io/commit/0234322c5ca1abc77aedd48fbb4e8ab73d2fed83))


### Features

* 为图形示例添加全屏展示 ([3bfa43e](https://github.com/imehc/imehc.github.io/commit/3bfa43e1df7fafe3b4affcb3f6bab0f0986fa0df))
* 为图形示例添加源码查看弹窗 ([fa38ff5](https://github.com/imehc/imehc.github.io/commit/fa38ff54e93ca3694446053f1ffd27ccfbd1f9aa))
* 完善示例操作面板与画布布局 ([c9f907e](https://github.com/imehc/imehc.github.io/commit/c9f907eca5047359f50d10d576491fcf13c5c41a))
* 按开发领域整理知识库与博客 ([499abd9](https://github.com/imehc/imehc.github.io/commit/499abd9c99241eac1e93895bd58be1ddc1eb0f3a))
* 添加可视化大屏示例与分支预览同步 ([962bb22](https://github.com/imehc/imehc.github.io/commit/962bb223b01abc3d021801f84721e99ca86db768))
* 添加图形示例画廊与筛选 ([9f22da8](https://github.com/imehc/imehc.github.io/commit/9f22da894b779f8253cee5e1c5a4671b55d5997b))
* 添加示例源码 GitHub 入口 ([f109187](https://github.com/imehc/imehc.github.io/commit/f1091877c079ddf7fc749a54ccf0c95b0bb0a15f))
* 调整 StackBlitz 示例入口与主题样式 ([6a10df5](https://github.com/imehc/imehc.github.io/commit/6a10df55b33138b09a64ac2c4f3adeef3983fa70))

## [1.2.2](https://github.com/imehc/imehc.github.io/compare/v1.2.1...v1.2.2) (2026-10-20)


### Bug Fixes

* **deps:** 固定 @spz-loader/core 至 0.3.0 修复 Cesium 示例白屏 ([b0f9556](https://github.com/imehc/imehc.github.io/commit/b0f9556057bb0e9e86939a848aebb41b24776e43)), closes [CesiumGS/cesium#13379](https://github.com/CesiumGS/cesium/issues/13379)

## [1.2.1](https://github.com/imehc/imehc.github.io/compare/v1.2.0...v1.2.1) (2026-10-19)


### Bug Fixes

* **ci:** 改用 cp -al 预填充硬链接，避免 rsync --link-dest 不生效导致磁盘翻倍 ([52c9556](https://github.com/imehc/imehc.github.io/commit/52c95568378cd59e2eb08cc80ef1c0d6af55f66a))

# [1.2.0](https://github.com/imehc/imehc.github.io/compare/v1.1.2...v1.2.0) (2026-07-24)


### Features

* 添加一些常用命令 ([58858ae](https://github.com/imehc/imehc.github.io/commit/58858ae443e7ce4861b66a547a92ba351e122a47))
* 添加清理AI工具本地对话记录 ([904d543](https://github.com/imehc/imehc.github.io/commit/904d5436f552b2f7c5fb0fe3224b2b8621bca1d9))
* 调整默认重定向地址 ([771bfac](https://github.com/imehc/imehc.github.io/commit/771bface757086878d37d93e49d5815ce6b6ab7a))

## [1.1.2](https://github.com/imehc/imehc.github.io/compare/v1.1.1...v1.1.2) (2026-07-03)


### Bug Fixes

* 更新pnpm工作区配置并修改Cesium模块URL处理 ([a8d2fa1](https://github.com/imehc/imehc.github.io/commit/a8d2fa104e20ab03233170eba2d37e919d12df50))

## [1.1.1](https://github.com/imehc/imehc.github.io/compare/v1.1.0...v1.1.1) (2026-02-25)


### Bug Fixes

* 笔记图片未能正常加载 ([fe04ca8](https://github.com/imehc/imehc.github.io/commit/fe04ca8545a60dcd4f0c42b83986aad067f32521))

# [1.1.0](https://github.com/imehc/imehc.github.io/compare/v1.0.0...v1.1.0) (2026-02-04)


### Features

* canvas 文本拖拽 ([f1e43e8](https://github.com/imehc/imehc.github.io/commit/f1e43e861c3a19f8ce98e01256e9e16d8f3c74c2))

# 1.0.0 (2026-02-04)


### Bug Fixes

* build error ([06e6742](https://github.com/imehc/imehc.github.io/commit/06e6742daa39d48768963c10467c14acbf8527aa))
* build 错误 ([67fde6f](https://github.com/imehc/imehc.github.io/commit/67fde6f894f1c01ebd1e357228cf8de50fb48abc))
* build 错误 ([e9ccba9](https://github.com/imehc/imehc.github.io/commit/e9ccba92eb272ecbbfa49facced6cd3787540e1f))
* cesium 场景 gui未正常销毁 ([9bf8795](https://github.com/imehc/imehc.github.io/commit/9bf8795312561cdc1f0769a85b8d3bead698e55b))
* github deploy ([5373146](https://github.com/imehc/imehc.github.io/commit/537314635abdbcfc86919c694d7980a9a874f3ff))
* github deploy ([b26f7a8](https://github.com/imehc/imehc.github.io/commit/b26f7a8e22b361fcf6ad3e76a29b525a9b898e38))
* 使用正确的sidebar_position ([94b107a](https://github.com/imehc/imehc.github.io/commit/94b107ad5bd2173945aac85e8906c7cc76466ad8))
* 使用正确的sidebar_position ([aff09d3](https://github.com/imehc/imehc.github.io/commit/aff09d3d3139d4c32b6f553d138720d97604e5b1))
* 修复切换页面可能导致页面崩溃 ([9e3f72a](https://github.com/imehc/imehc.github.io/commit/9e3f72ae70ee46f5531c05a49ce316274897e4e2))
* 样式冲突 ([202212f](https://github.com/imehc/imehc.github.io/commit/202212f7a63c564c03e3a609dd08dae53360d1b1))


### Features

* 3D Tiles demo ([50e311e](https://github.com/imehc/imehc.github.io/commit/50e311e06d7b17246bbdd14faa34372bb4f75c32))
* cesium CZML ([57904c3](https://github.com/imehc/imehc.github.io/commit/57904c3c2f0c6288ac470af35a72a241a6b310d4))
* Cesium demo ([e999ab4](https://github.com/imehc/imehc.github.io/commit/e999ab4bfb57dc86d9d25fecc384d3b0011b204f))
* cesium 光照分析 ([ad7bbcd](https://github.com/imehc/imehc.github.io/commit/ad7bbcd106e28133df0731de6591591660462376))
* cesium 场景 ([a952ec6](https://github.com/imehc/imehc.github.io/commit/a952ec6cfad776f42d91968bff5ab570dc80ef65))
* cesium 坐标系转换 ([fc92bec](https://github.com/imehc/imehc.github.io/commit/fc92bec9ac04f3e3b5aac78365d1c7e86073f051))
* cesium 模型加载 ([2e6fb10](https://github.com/imehc/imehc.github.io/commit/2e6fb1029b4073155ac6a2f9e2ec1d0ca13f4600))
* cesium 淹没分析 ([651ed58](https://github.com/imehc/imehc.github.io/commit/651ed58e8a20213f7ef7bda48deb9754c348d74c))
* cesium 点线面图标与弹窗 ([3f0af47](https://github.com/imehc/imehc.github.io/commit/3f0af4779fa3fda7380a135176e4ed63260491c4))
* cesium 视频投影 ([11ad993](https://github.com/imehc/imehc.github.io/commit/11ad993c2d57e417e0479ef20ff459b27a72a7f2))
* cesium 空间测量 ([eab5d3b](https://github.com/imehc/imehc.github.io/commit/eab5d3bc0c083e5a1556bab90a027090319a5552))
* cesium 聚合 ([1bd2886](https://github.com/imehc/imehc.github.io/commit/1bd2886a1ea378063fd74169f1d5b6feeb5fe305))
* cesium 自定义 Shader ([48afa5f](https://github.com/imehc/imehc.github.io/commit/48afa5fbbc627f98ea7e0115749fc5e8c47944a1))
* cesium 获取点属性 ([498bf4e](https://github.com/imehc/imehc.github.io/commit/498bf4ed13b81ac4d9567ff7da10b2d135285e35))
* cesium 通视分析 ([c87b1e4](https://github.com/imehc/imehc.github.io/commit/c87b1e45255be2be792ec935a82efccf2996eaaa))
* github action ([7565131](https://github.com/imehc/imehc.github.io/commit/756513126be76b1597d5a6f3495b5bf7ec4e371c))
* init commit ([2d6e8c4](https://github.com/imehc/imehc.github.io/commit/2d6e8c4584a1f7a7382996844c0a001196e6437c))
* three Globe.gl ([1642615](https://github.com/imehc/imehc.github.io/commit/164261579cac1075c493977d60118bfe3311cbf0))
* webrtc demo ([f03a7b0](https://github.com/imehc/imehc.github.io/commit/f03a7b00655fc5235e7972db559a7f5abe5caf30))
* WKT相互转换GEOJSON ([44cd2cd](https://github.com/imehc/imehc.github.io/commit/44cd2cd8885e53da8db958e81833a02323ad52f5))
* 丰富container配置 ([cc89e1e](https://github.com/imehc/imehc.github.io/commit/cc89e1ee2efcb5d5a3dc2a7705c958ad8ffe1f02))
* 丰富loading配置 ([0ec7cb3](https://github.com/imehc/imehc.github.io/commit/0ec7cb36ce4669a52f073606e2d5ee39159d693d))
* 修改cesium源码以修复近地天空盒角度错误问题 ([3ceceb0](https://github.com/imehc/imehc.github.io/commit/3ceceb0c3342e8d65af2cc70c77a879a6e8e124c))
* 加载SNP ([896bbac](https://github.com/imehc/imehc.github.io/commit/896bbacaf93c79a9dd2927b67b4cd9d4049cc5c2))
* 完善 cesium 视频投影 ([067bd92](https://github.com/imehc/imehc.github.io/commit/067bd927b6aa96e530a6b1f3b379b943e8a331bd))
* 完善cesium 底图demo ([d84f26d](https://github.com/imehc/imehc.github.io/commit/d84f26dc6f64be586e2ec62722643b0bacdf83bf))
* 截断章节避免过长 ([95c1d71](https://github.com/imehc/imehc.github.io/commit/95c1d717b3b1bf9a0f141a7451add93143a5e658))
* 支持以纯文本的形式导入 ([1023bfa](https://github.com/imehc/imehc.github.io/commit/1023bfa984f920fc61aeb1cc0a24a8427a518a55))
* 显示包围盒 ([d231610](https://github.com/imehc/imehc.github.io/commit/d23161041752283ec62a3166b74f2eb53b77a727))
* 添加playground ([ee0cbde](https://github.com/imehc/imehc.github.io/commit/ee0cbde8616ad2774bd916e3adc13a08a7e862fe))
* 添加Stats ([394c1fa](https://github.com/imehc/imehc.github.io/commit/394c1fa47a22a11ea27c28071c20cb13b9a9b661))
* 添加toast ([f4023fe](https://github.com/imehc/imehc.github.io/commit/f4023fe1eda7a0e75c67f3994b26c637c781a466))
* 补充文档 ([317a0f1](https://github.com/imehc/imehc.github.io/commit/317a0f199ddcc1b511b624a5b46a6395dac5503c))
* 补充销毁时执行的清理函数 ([50eb83b](https://github.com/imehc/imehc.github.io/commit/50eb83b6d309c55b14e20f46746e33dc15630fbb))
* 调整导入方式 ([f115fb2](https://github.com/imehc/imehc.github.io/commit/f115fb24045e3c45286d80b01327c33c504bcb13))


### Performance Improvements

* 完善 cesium 底图 ([824bdd6](https://github.com/imehc/imehc.github.io/commit/824bdd6abb3815b904c75a4a402e2931d8dd943f))
* 完善 cesium 底图 ([61787c3](https://github.com/imehc/imehc.github.io/commit/61787c32fa8024808fc0cdb789192b0e461f90cb))
* 完善 cesium聚合 ([65e8bc0](https://github.com/imehc/imehc.github.io/commit/65e8bc0ce59200f134a2733dca52ce1412d4f1c1))
