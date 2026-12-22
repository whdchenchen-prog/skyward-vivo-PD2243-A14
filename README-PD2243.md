# Skyward-vivo for iQOO 11 (PD2243) on OriginOS 4 / Android 14

本分支把 [Type010/skyward-vivo](https://github.com/Type010/skyward-vivo) 的
**iQOO 11（PD2243 / V2243A，SM8550）OriginOS 6 / Android 16** 适配移植到
**OriginOS 4 / Android 14（PD2243_A_14.1.14.6.W10）**，并修复了在 14 系统上
出现的解密、触摸、USB/adb、WiFi 问题。协议 GPL-3.0-or-later（保留原仓库
`LICENSE` 与署名）；非官方移植，与原作者、vivo 无隶属关系。

基于上游 `v2.1` 标签（代码结构与 Android 16 版 Skyward v2.2 成品一致），
使用本机 Rust + NDK 交叉编译 `skyward` 二进制并重新打包进 14 系统的 recovery
ramdisk。

## 实测功能（iQOO 11 / PD2243_A_14.1.14.6.W10）

- data 解密：锁屏 PIN 正常解密并挂载 `/data`
- 触摸：vivo_ts 触摸稳定连续，不再出现点按无反应只能用音量键的情况
- USB：adb 正常在线，拔插后可以重新连接
- WLAN：可启用、扫描并连接（14.1.14.6 官方模块 + Skyward 自带 supplicant）
- 其余 Skyward 页面/备份/恢复/清除数据等基于 recovered 14 官方的硬件层

## 它和 Android 16 原版差在哪里（改动清单）

1. **内核模块换回 14 官方版本**（`build_skyward.py` 步骤 2）
   - 新版 Skyward 的 ramdisk 带着 16.3.13.1 的 14 个模块（ADSP/WLAN/tz_log，
     vermagic `5.15.197-…`），14 系统内核是 `5.15.137-gdd77ea7ee2c2-dirty`，
     `insmod` 直接失败。构建脚本把它们换成 14.1.14.6 官方 `vendor_dlkm` 里的同名模块。
   - 这是 14 上 ADSP/充电/电量、**WiFi 无法启用/连接**、依赖 ADSP 的解密链路问题的基础。
2. **源程序改动**（本仓库 vs 上游 v2.1）
   - `crates/skyward/src/input.rs`：触摸面板 `Panel` 改为跟踪**任一活跃的 MT slot**
     （synaptics 驱动会在 slot 1/3 等之间轮转，原实现只认 slot 0，导致触摸时断时续、
     点了没反应）；resync 时用 `EVIOCGMTSLOTS` 读取全部 slot。
   - `crates/skyward-programs/src/phone.rs`：`PARTITIONS` 加入 `"system"`。
     14 的 `hwservicemanager.rc` 在 system 分区（16 才移到 system_ext），且 14 是
     legacy SAR 布局（`/mnt/system/system/...`）。
   - `crates/skyward/src/keys.rs`：`system` 分区程序路径取 `mount_point/system`
     （`/mnt/system/system`），用于启动已安装系统的 gatekeeper / hwservicemanager。
   - `crates/skyward-programs/src/secure.rs`：`one()` 候选不唯一时优先 `/vendor/`、
     `/odm/` 下的程序，解决 14 system 分区的 `gatekeeperd` 与 vendor HIDL
     gatekeeper HAL 同名冲突。
   - `crates/skyward-block/src/tools.rs`：运行已安装系统的工具（如 `fsck.f2fs`）时用
     `/system/bin/bootstrap/linker64` 启动，避免 16 linker + 14 libc 的 SIGSEGV。
   - Rust 1.99 语法兼容小改（`Result<!>`、`trim_suffix`/`trim_prefix`、`bool::toggle()`、
     `Vec::from_fn` 等，见 `cargo diff`）。
3. **ramdisk 内脚本/用户态**（`build_skyward.py` 步骤 3–5）
   - 触摸用户态整套换回 14 官方：`init.recovery.touch.rc`（并额外追加一份挂在
     `property:recovery.service=1` 的 action，等 `vivo_ts` 加载后重放）、
     `system/bin/vts_app_recovery`（0.8.9）、`TP-FW-PD2243-LCMID32-VER0x57.bin`
     （删除 16 的 VER0x58）。
   - `init.recovery.svc.rc` 的 `on init` 去掉 `start hwservicemanager`，让 Skyward
     自己按 14 系统脚本启动已安装系统的 hwservicemanager 与 gatekeeper HAL。
   - `system/etc/init/skyward-mtp.rc` 去掉永假的 `sys.usb.config_disable=0` 门控
     （该属性在 recovery 中无人设置，导致 `mtp,adb` 下 adbd 不启动/不绑定，
     adb 与拔插重连异常）。
   - 换入用本仓库源码编译的 `system/bin/recovery`。

## 构建 recovery 二进制

依赖 NDK r26d、Rust（edition 2024，源码已做 1.99 兼容补丁）：

```sh
NDK=$HOME/android-ndk-r26d
BIN=$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin
export CC_aarch64_linux_android=$BIN/aarch64-linux-android30-clang
export CXX_aarch64_linux_android=$BIN/aarch64-linux-android30-clang++
export AR_aarch64_linux_android=$BIN/llvm-ar
export RANLIB_aarch64_linux_android=$BIN/llvm-ranlib
export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER=$BIN/aarch64-linux-android30-clang
export CARGO_TARGET_AARCH64_LINUX_ANDROID_AR=$BIN/llvm-ar
export RUSTUP_TOOLCHAIN=stable
cargo build --release --target aarch64-linux-android -p skyward
cp target/aarch64-linux-android/release/skyward work/recovery_v3
```

## 打包 14.1.14.6 镜像

`build_skyward.py` 需要这些输入（均不随仓库分发，请用自己设备/官方包准备）：

| 环境变量 | 默认路径 | 内容 |
| --- | --- | --- |
| `SKYWARD_BASE_IMG` | `work/skyward-v2.2-PD2243-A16.img` | Type010 发布的 PD2243 Android 16 Skyward v2.2 镜像（192 MiB，如 `skyward-v2.2-PD2243-PD2243_A_16.3.13.1.W10.V000L1.img`） |
| `STOCK14_RAMDISK` | `work/stock14/ramdisk` | 从本机 14.1.14.6 官方 `recovery_a.img` 解出的 ramdisk 根目录（含 `init.recovery.touch.rc`、`system/bin/vts_app_recovery`、`vendor/firmware/TP-FW-…VER0x57.bin`） |
| `VENDOR_DLKM14_MODULES` | `work/vendor_dlkm14/lib/modules` | 官方 14.1.14.6 全量包 `vendor_dlkm.img` 里 `/lib/modules` 下的 14 个模块 |
| `NEW_RECOVERY` | `work/recovery_v3` | 上面 cargo 编译出的 `skyward` 二进制 |
| `OUT_IMG` | `Skyward_PD2243_14.1.14.6_W10_v3.img` | 输出镜像 |

依赖宿主机命令：`magiskboot`、`lz4`、`cpio`、`strings`、`python3`。
运行 `python3 build_skyward.py`，脚本会：解包 base 镜像 → 替换 14 个模块 →
打触摸/svc/mtp 补丁、换入 14 触摸栈与固件 → 装入新 `recovery` 二进制 →
重打 `ramdisk.cpio` → 用 `magiskboot` 重打包进原 192 MiB 容器（保留 header/AVB footer）。

已验证产物的 sha256：`9ac6b6b58ef43d038ce89cce6f4998e4d924b4bdafaf4e428da8fc171c4e23c3`
（`Skyward_PD2243_14.1.14.6_W10_v3.img`，201326592 字节）。
更详细的调试过程见 [docs/移植日志.md](docs/移植日志.md)。

## 刷入 / 回退

本机当前在 A 槽，只刷 `recovery_a`（不要碰 `boot`/`vendor_boot`/`vbmeta`）：

```sh
fastboot flash recovery_a Skyward_PD2243_14.1.14.6_W10_v3.img
fastboot reboot recovery
```

回退：刷回官方 `recovery_a.img`（或原 OrangeFox 镜像）。

## 已知限制

- 仅适配 `PD2243_A_14.1.14.6.W10`（Android 14 / 内核 5.15.137）；其他 14 版本
  的官方 recovery/固件版本可能不同，需要核对模块 vermagic 与 `TP-FW-*` 版本。
- 原版 Android 16 镜像里的 `recovery_a` 硬件层（手机 16 版官方 recovery）不再
  适用，本移植以 14 官方的硬件/固件为准。
- 不包含 Type010 的成品镜像、vivo 原厂镜像/模块/固件与字体；字体仍是 vivo
  `HYQiHei`/上游 `MiSansVF`，版权归各自所有者。
