# Extensions：引擎扩展管理

`tivelo-extensions` 为 Data、Backtest 和 TSP 共用，负责本地引擎扩展的校验、候选保存、启用、回退及安装身份管理。它本身不提供行情或回测策略，而是管理提供额外能力的发行包。

源码目录：`packages/tivelo-extensions/src/tivelo_extensions/`。Python 导入名：`tivelo_extensions`；命令行入口：`tivelo-extensions`。

## 主要组成

| 模块 | 用途 |
| --- | --- |
| [store.py](../../../packages/tivelo-extensions/src/tivelo_extensions/store.py) | `EnginePackageStore`，保存候选、能力归属、活动版本和切换代际 |
| [activation.py](../../../packages/tivelo-extensions/src/tivelo_extensions/activation.py) | 制品物化、独立进程自检及本机使用凭证核验 |
| [installation.py](../../../packages/tivelo-extensions/src/tivelo_extensions/installation.py) | `EngineInstallation`，安装身份、设备密钥与授权账本 |
| [data_descriptors.py](../../../packages/tivelo-extensions/src/tivelo_extensions/data_descriptors.py) | 数据源扩展的能力描述处理 |
| [cli.py](../../../packages/tivelo-extensions/src/tivelo_extensions/cli.py) | inspect、stage、switch、list 等管理入口 |

## 从导入到可用

1. **检查发行包**：核对发行签名、内容摘要、平台、版本和能力要求。发行公钥由部署者通过 `TIVELO_RELEASE_TRUST_FILE` 配置。
2. **保存候选**：记录这份确定的制品；候选已保存不等于活动版本已经改变。
3. **验证并启用**：完成所需自检及授权检查后切换活动版本，代际检查防止使用过期状态操作。
4. **任务固定版本**：研究任务按制品摘要绑定所用扩展，升级后不能偷偷改用另一版。
5. **回退或停用**：按当前状态选择保留版本，并检查正在使用它的任务。

签名信任、平台兼容、启用状态、本机授权是不同检查。包能导入不等于已启用，发行签名有效也不等于具有某项商业能力的使用权。

## 状态保存在哪里

`EnginePackageStore` 在调用方指定的根目录下使用 `research/engine/extensions/candidates.sqlite3` 保存候选和活动状态；安装身份账本位于 `research/engine/installation/installation.sqlite3`。桌面设备私钥通过受支持的系统凭据存储保管，不应把它与普通行情缓存混为一谈。

TSP 将用户数据目录传给这些组件。独立 CLI 则用 `--state` 选择安装状态根目录。桌面切换到迁移后的工作区时，宿主会把安装身份绑定回原安装数据根目录，让工作区共用同一设备和授权账本；扩展候选与安装身份因此不一定同根。位置依据：[桌面绑定入口](../../../backend/app/desktop_engines/launcher.py)和上述 `installation.py`。

## 与 TSP 插件体系的区别

| 类型 | 用途与入口 |
| --- | --- |
| TSP 原有数据源插件 | 对接工作台 Provider 能力，见[插件开发](../../development/plugin-development.md) |
| 页面或后端扩展包 | 扩展页面及宿主能力，见[统一导入](../../product/extension-packages.md) |
| Tivelo 引擎扩展 | 按引擎契约提供能力，经过发行验证、启用及任务版本固定 |

它们可能从工作台相近的导入界面进入，但格式、加载协议及运行边界不同。任意插件 ZIP 都不能直接当作 Tivelo 引擎扩展。

命令与信任配置见 [Extensions README](../../../packages/tivelo-extensions/README.md)，工作台的具体安装、授权和回退步骤见[引擎扩展和更新](../../development/engine-platform/extensions-and-releases.md)。
