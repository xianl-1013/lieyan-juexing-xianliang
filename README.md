# 烈焰觉醒贤良版

在自己的电脑上启动游戏服务，即可用桌面浏览器或 MuMu 模拟器进入比奇省。当前可以创建角色、在地图中行走、与迎新使者对话并领取见面礼。坐标、任务和行囊保存在本机 SQLite 数据库中。客户端与服务端均使用本地测试账号，适合单机体验。

领取见面礼后，打开「行囊」，选择回城石或随机石，点击「使用一个」。本地服务端将回城目的地设为比奇省配置的传送点（89，100），随机石的落点从与该点连通的可行走格子中抽取。道具扣减和坐标更新一起存档。

原客户端基础版主脚本 `assets/assets/main/index.78fec.js` 含有 `ItemUseFunc` 和单件道具入口 `IBag.use`。209018 版的 `t_task.json`、`t_item.json` 和 `t_map.json` 分别提供见面礼数量、道具用途和地图传送点。原服实际选点、消耗及冷却细节仍待核对。

本地版领完见面礼后会开放「征战玛法1」。再次点击任务按钮，与迎新使者对话即可领取四本本职业技能书，打开行囊可查看说明。任务 1001 的奖励和提交 NPC 来自 209018 配置，表中前置编号 888888 的触发方式尚待核实。

## 在线赐福与法师属性

角色进图后，每在线一秒获得 100,000 经验。服务端按 209018 的 `t_career_exp.q_exp` 扣除当前等级所需经验，够升数级时连续升级，剩余经验存档。实例 1 新法师连续 551 次赐福的等级和余额均与该算法一致，最后为 545 级、余 100,000 经验。原生界面接收经验推送，网页和开发客户端读取同一份服务端进度。本地将 6 秒以内的短暂重连算作连续在线，超过 6 秒没有心跳则从恢复时重新计时。本地按 `t_const[312]` 在 30000 级封顶，满级后经验条最多再存一条。

0 转新法师使用同一次进图实测的两份 1 级面板和后续 12 次属性更新。1 级加载完毕时生命上限为 148,573、法力上限为 33,990，魔攻为 2,323～4,019。540 级实测为 165,140、36,668、3,543～5,753，一直到录制结束的 545 级都没有再收到面板更新。继续练级的本地法师沿用自己达到的最后一个实测档。原有高转角色仍按自己的历史存档和 `t_reincarnate.q_attr` 计算转生加成。该记录期间含礼包和物品使用，30000 级裸装属性公式仍待核实。

### 进图后的新手奖励

在原版界面的「神魔开局礼」或本地网页菜单领取三档礼包。服务端按 `t_new_player_gift_config.q_reward` 发放绑定元宝、特权、称号和本职业四本技能书，每个角色每档只入账一次。领取记录、余额和背包随角色存档。首次领取的宠物蛋按 `t_const[493]` 直接进入 1 号孵化位，保存开始和结束时间，孵化时长为 1,800 秒。AI 伴侣奖励、宠物孵化后的随机产出和高级巡航尚未开放。

## 比奇省 NPC

比奇省的地图配置收录了 62 个 NPC。可从地图选择目的地寻路，到达后查看 NPC 的配置对白和目的地介绍。61 个 NPC 附近有可达的对话位置。毒蛇山谷入口在当前网格中距最近可通行点 3 格，超过旧客户端显示对话按钮的 2.5 格范围。迎新使者的任务仍可通过任务按钮接取。

治疗师位于（77，96）。本地角色满血时会收到提示；受伤时可免费治疗，冷却 80 秒。冷却期间可以花费 10000 钻石治疗。余额、生命值和剩余清除次数随角色存档。旧客户端 `HuiXueTalkPanel` 和 209018 的 `t_const`（164、170、171）给出了操作、价格、次数上限与冷却时间。服端重置清除次数的周期尚待核实，本地记录角色累计使用次数。

## 在 Windows 上运行

### 换机与本次交接

另一台电脑接续请先读 [交接首页.md](交接首页.md)，按版本清单恢复原版 APK、启动文件、美术和缓存，再恢复加密存档。仅拉取代码不会自动取得资源或玩家数据。当前交接标签为 `209018-handoff-20261229`，原版升级与兑换接口的脱敏记录见 [实测目录](docs/observations/2026-12-29/)。

### 项目管理后台

开发、启动和发布前先阅读 [开发笔记.md](开发笔记.md)。安装依赖后，双击根目录的「启动项目后台.cmd」，或运行 `python local_server/admin.py`。浏览器打开 http://127.0.0.1:18394/。

首次启动时，在页面输入 `local_server/data/admin/setup-key.txt` 中的设置密钥，建立独立的管理员账号。当前本机已建立 `admin`，初始随机密码保存在 `local_server/data/admin/initial-admin.json`。管理员与游戏公共测试账号分别使用。管理数据库、凭据、日志和备份均在已被 Git 忽略的 `local_server/data/` 内。

首版支持真实本机服务查询、固定模板启动、所选进程停止、账号角色搜索、SQLite 在线备份、启动日志、操作记录、MuMu 已安装 APK 校验和开发笔记查看。页面中的逻辑测试服与运行进程分别统计。自动开服、合服、存档恢复和 OIDC 单点登录仍待实施。

AMP 安装后，将配置保存为 `local_server/data/admin/amp.json`，字段为 `url`、`username`、`password`，也可使用已安装 AMP 版本支持的 `token`。通过 `python local_server/admin.py --amp-config local_server/data/admin/amp.json` 启动。当前适配器已覆盖实例查询、游戏应用启停、重启和控制台读取，已通过模拟 API 测试，真实 AMP 联调仍待完成。远程 AMP 地址需要 HTTPS。后续 Pterodactyl 将使用同一部署接口边界。

安装 Python 3.11 或更高版本。在仓库根目录打开 PowerShell，执行以下命令。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r local_server\requirements.txt
.\.venv\Scripts\python.exe local_server\server.py
```

用浏览器打开 [本地游戏](http://127.0.0.1:18390/)。创建角色后，点击地面移动，点击右上方任务进入对话。下次启动服务时会继续读取 `local_server/data/world.sqlite3` 里的存档。

本地服务默认匹配这次 MuMu 录像中角色约 195 毫秒一格的步速。用旧客户端的公式 `233000 / speed` 拟合，取 `speed=1200` 后是 194.17 毫秒一格。浏览器、WebView 和两个 Cocos 入口都使用服务端下发的值。要体验配置表中的初始步速，启动 `local_server/server.py` 时加 `--movement-profile base`，此时使用 `t_const.json` 第 13 项 `PlayerSpeed` 的值 350，约 666 毫秒一格。切换参数后重启服务并重新进入角色即可。

## 在 MuMu 里玩

[209018 在线成长更新](https://github.com/xianl-1013/lieyan-juexing-xianliang/releases/tag/209018-online-growth-1) 对应当前服务端、网页端与自制 Cocos 客户端。已安装原版界面的实例 2 可以直接更新服务端，重新运行 `启动209018离线版.cmd`。使用自制界面时，可从本次发布下载 `xianliang-client-update.zip`，按包内说明用自己保留的 `xianliang-cocos.apk` 生成新版 APK。两种 Cocos 客户端使用同一 Android 包名。

[209018 发布页](https://github.com/xianl-1013/lieyan-juexing-xianliang/releases/tag/209018-20261228-151344) 提供完整 MuMu 备份、分卷校验与恢复命令、设备热更新目录及 APK。整机备份记录的是导出时的状态。

在新电脑运行贤良测试服时，把发布附件 `cocos-packaged-assets.zip` 和 `cocos-local-cache.zip` 都解压到仓库根目录。安装 `xianliang-original-ui.apk` 后，打开下面的实例启动脚本。WebView 版对应 `xianliang-webview.apk`，使用下文安装命令时将其保存为 `烈焰觉醒贤良版.apk`。

### 实例 2 的「烈焰觉醒贤良版」

当前日常测试统一使用名为「贤良版烈焰觉醒测试」的 MuMu 设备，双击根目录「启动贤良版测试.cmd」。脚本按设备名称查找实例，恢复 tcp:18401 到电脑 tcp:18413 的转发，并启动或复用项目管理后台（18394）。同一存档只允许运行一个游戏服务。当前默认使用已恢复的原版 1.0.209018.1022 热更新。

首次使用空存档时，先按上文启动浏览器服务，在网页选择「注册新版账号」。原生端用相同的本地账号和密码登录，两端默认共用 `local_server/data/world.sqlite3`。GitHub Release 提供的是程序和资源，自己的账号与角色从这份本地存档读取。

本机后续联调统一使用公共测试账号 `xianl_520`，密码 `177587`。账号保存在本机数据库中，重启服务后继续使用。该测试账号支持 6 位密码，其他注册账号仍要求至少 8 位。

打开 MuMu 实例 2，在项目根目录用装好依赖的 Python 运行 `python android-client/start_mumu.py`。脚本识别完整的 `MuMu-209018` 资源目录，把模拟器端口 `18401` 转发到本机 `18413`，并打开已安装的 `local.xianliang.cocos`。模拟器重启后重新执行即可。资源另存时可以显式指定路径：

```powershell
python android-client/start_mumu.py --native-assets "E:\烈焰觉醒内部版\MuMu-209018"
```

完整目录需含 209018 热更新清单和主脚本、`remote/bundle.manifest` 及 `gamecaches-209018.zip`。测试副本会按清单更新到 `1.0.209018.1022`，使用 `2.0.3.8` 协议登录本地服。已在实例 2 验证选角进图、原版背包以及回城石详情。服务端提供角色和物品数据，客户端用原版预制体、图集和图标绘制界面。已安装的 100588 基础副本仍可通过 `--base-client` 使用电脑端口 `18413`。

在「贤良测试服」选择角色进入比奇省，点击空地即可自动寻路，也可以拖动左下摇杆移动。右上角小地图显示当前位置。

### 209018 原版美术离线库

打开 MuMu 实例 2，双击 [启动209018离线版.cmd](启动209018离线版.cmd) 即可登录本地服。模拟器需要保持与电脑的 ADB 连接。离线库随资源目录保存。道具和活动图标、背包、界面预制体、角色动画和地图块均使用原客户端的文件名及版本。迁移时复制整个 `MuMu-209018`（包括 `remote`、`hotupdate-asset`、`tables` 和 `gamecaches-209018.zip`），并保留解出的 `原烈焰觉醒/assets` 及补充缓存。个人角色另存于 `local_server/data/world.sqlite3`。

原生服务先核对本版热更新清单，并按请求查找热更新、APK 内置包、`remote` 目录、APK 内置缓存、MuMu 缓存及 Release 补充缓存。若资源在其他包里，只有资源标识、版本和内容校验相符时才跨包复用。资源服务只读本地文件。已归档的音频也由本地提供。

重新制作离线库时，在仓库根目录用含 Pillow 的 Python 执行下列 PowerShell 命令。将第一行改为实际资源目录。预取工具根据该版本的清单从原静态更新源下载美术，`--include-fallback` 同时检查其他设备使用的备用纹理。

```powershell
$assets = (Resolve-Path 'E:\烈焰觉醒内部版\MuMu-209018').Path
python local_server/audit_native.py --native-assets $assets --output offline-before --verify-bytes
python local_server/prefetch_art.py --native-assets $assets --missing offline-before/missing.csv --ledger offline-before/downloads.sqlite3 --include-fallback --workers 32
python local_server/audit_native.py --native-assets $assets --output offline-after --verify-bytes
```

在同一份账本上重复执行预取可以续传，并能重新取得被删改的已保存文件。使用 `--retry` 重试网络故障。验证器更新后，可将修复所涉及的行单独保存为相同格式的 CSV，加 `--retry-unverified` 重查。地图和动画中部分编码共用版本号，这类文件按清单地址、实际纹理结构和本地 SHA-256 登记。动画索引及其二进制分块按整组校验。

基础包的 `jijia/63000_1/anim` 与 `jijia/63001_1/anim` 在相邻帧之间各缺一个逗号。离线库完整保存两份原件。服务在原路径和完整 SHA-256 均吻合时，向客户端返回补好分隔符的数据，分别包含 22 帧和 21 帧。这两项在账本中标作 `original-json-repair`。21 个版本为 `d41d8` 的空动画描述按原样保留，标作 `manifest-empty-md5`。

验收结果在 `offline-after/复用核对.md`，每项响应的 SHA-256 在 `assets.csv`。MuMu 使用的 ASTC 主资源、备用 WebP 和 iOS 入口分开计数。`missing.csv` 可查缺件的逻辑名称，`unresolved.csv` 记录清单中缺少有效运行时格式的声明。活动是否开放、角色资产和奖励由本地服务端与存档决定。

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

### REA 解析与拆包

本项目的所有解析、拆包都优先使用 REA。继续核对旧客户端时，先阅读 `REA证据.json` 和 `MuMu-209018/恢复报告.md`，确认样本版本。仓库内的「烈焰觉醒 REA」Codex 插件提供资源清单、定向提取和 MuMu 交互核对流程。

插件通过 PATH 中已安装的 `rea` 启动 MCP 服务。在仓库根目录运行以下命令，随后打开新的 Codex 会话，选择「烈焰觉醒 REA」并说明要核对的资源或界面。

```powershell
rea --version
codex plugin marketplace add .
codex plugin add lieyan-rea@lieyan-juexing
```

例如，可以要求“用烈焰觉醒 REA 比对 209018 配置与旧客户端领取见面礼前后的行囊数量”。插件及工作流位于 [plugins/lieyan-rea](plugins/lieyan-rea)。

### 文件索引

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
