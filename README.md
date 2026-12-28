# 烈焰觉醒贤良版

在自己的电脑上启动游戏服务，即可用桌面浏览器或 MuMu 模拟器进入比奇省。当前可以创建角色、在地图中行走、与迎新使者对话并领取见面礼。坐标、任务和行囊保存在本机 SQLite 数据库中。客户端与服务端均使用本地测试账号，适合单机体验。

领取见面礼后，打开「行囊」，选择回城石或随机石，点击「使用一个」。本地服务端将回城目的地设为比奇省配置的传送点（89，100），随机石的落点从与该点连通的可行走格子中抽取。道具扣减和坐标更新一起存档。

原客户端基础版主脚本 `assets/assets/main/index.78fec.js` 含有 `ItemUseFunc` 和单件道具入口 `IBag.use`。209018 版的 `t_task.json`、`t_item.json` 和 `t_map.json` 分别提供见面礼数量、道具用途和地图传送点。原服实际选点、消耗及冷却细节仍待核对。

本地版领完见面礼后会开放「征战玛法1」。再次点击任务按钮，与迎新使者对话即可领取四本本职业技能书，打开行囊可查看说明。任务 1001 的奖励和提交 NPC 来自 209018 配置，表中前置编号 888888 的触发方式尚待核实。

## 在 Windows 上运行

安装 Python 3.11 或更高版本。在仓库根目录打开 PowerShell，执行以下命令。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r local_server\requirements.txt
.\.venv\Scripts\python.exe local_server\server.py
```

用浏览器打开 [本地游戏](http://127.0.0.1:18390/)。创建角色后，点击地面移动，点击右上方任务进入对话。下次启动服务时会继续读取 `local_server/data/world.sqlite3` 里的存档。

## 在 MuMu 里玩

[209018 发布页](https://github.com/xianl-1013/lieyan-juexing-xianliang/releases/tag/209018-20261228-151344) 提供完整 MuMu 备份、分卷校验与恢复命令、设备热更新目录及 APK。整机备份记录的是导出时的状态。

在新电脑运行贤良测试服时，把发布附件 `cocos-packaged-assets.zip` 和 `cocos-local-cache.zip` 都解压到仓库根目录。安装 `xianliang-original-ui.apk` 后，打开下面的实例启动脚本。WebView 版对应 `xianliang-webview.apk`，使用下文安装命令时将其保存为 `烈焰觉醒贤良版.apk`。

### 实例 2 的「烈焰觉醒贤良版」

打开已导入的 MuMu 实例 2，在项目根目录运行 `python android-client/start_mumu.py`。使用已安装 `local_server/requirements.txt` 依赖的 Python。脚本检查本机 Cocos 服务，按需启动它，恢复模拟器端口 `18401` 到电脑 `18411` 的转发，并打开已安装的 `贤良版-原客户端.apk`。模拟器重启后再次运行同一命令即可。此副本的渲染模式为 DirectX。

在「贤良测试服」选择角色进入比奇省，点击空地即可自动寻路，也可以拖动左下摇杆移动。右上角小地图显示当前位置。

### WebView 客户端

保持电脑上的服务运行，开启模拟器的 ADB 调试。另开 PowerShell，使用 MuMu 自带的 adb.exe 或 Android SDK 的 adb 连接模拟器。下面的命令适用于只连接了一个 Android 设备的情况。有多个设备时，在每条命令的 adb 后加上 `-s 模拟器序列号`。

```powershell
adb devices
adb reverse tcp:18390 tcp:18390
adb install -r "烈焰觉醒贤良版.apk"
adb shell am start -n local.xianliang.lyjx/.GameActivity
```

服务监听电脑的回环地址。重启模拟器之后，需要再次执行 `adb reverse`。

## 项目内容

| 路径 | 用途 |
| --- | --- |
| `android-client/` | Android WebView 客户端源码、图标与 Windows 构建脚本 |
| `烈焰觉醒贤良版.apk` | 可安装的 Android 客户端，最低支持 Android 7.0 |
| `local_server/` | Python 服务端、浏览器客户端、RPC 模块、地图和角色图像 |
| `MuMu-209018/tables/` | 热更新版本中恢复的 896 张配置表 |
| `MuMu-209018/remote/` | 启动包资源、资源索引和比奇省通行数据 |
| `MuMu-209018/hotupdate-asset/` | 精选美术与资源元数据，以及与这些文件相符的本地清单 |
| `服务端恢复分析.md`、`MuMu-209018/恢复报告.md` | 分别记录安装包与设备热更新版本的恢复过程；配套 CSV 可查协议、配置和版本差异 |

日常游戏直接使用仓库中的资源。恢复报告记录了原始采集范围，其中的大体积缓存、旧版 APK 和整个热更新主脚本与本地运行所需的文件分开保存。公开证据索引保留采集方法和证据编号。已实现的服务端业务覆盖上面的单机场景，配置表和协议索引还记录了其他游戏系统。

## 重新构建 Android 客户端

在 Windows 上安装 JDK 17、Android SDK Platform 35 和 Build Tools 35.0.0，设置 `JAVA_HOME` 和 `ANDROID_HOME` 后运行下列命令。生成的 APK 位于仓库根目录。脚本首次运行时会在当前用户的 `.android` 目录创建本地调试签名。

```powershell
.\.venv\Scripts\python.exe android-client\build.py
```
