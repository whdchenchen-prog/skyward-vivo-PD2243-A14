#!/usr/bin/env python3
"""Build a 14.1.14.6-compatible Skyward recovery for PD2243 (iQOO 11).

Base: Skyward v2.2 for PD2243_A_16.3.13.1.W10.V000L1 (192 MiB recovery img,
      header v4, kernel_size=0, lz4_legacy ramdisk, AVB footer kept as-is).

v1: replace the 14 vendor kernel modules (ADSP chain, cnss/WLAN, tz_log)
    with the 14.1.14.6 official vendor_dlkm copies whose vermagic matches
    the running 5.15.137-gdd77ea7ee2c2-dirty kernel.

v2: on top of v1, fix the three 14-vs-16 userspace mismatches found by
    real-device testing:
      a) decrypt: Skyward's init.recovery.platform.rc never starts the
         vendor gatekeeper HAL (14 stock started gatekeeper-1-0).  Add the
         service definition and start it alongside keystore2/keymint/vold.
      b) touch: the Android 16 touch stack (vts_app_recovery 0.8.12 with
         the atmode_main-gated flow, TP-FW VER0x58) runs against the 14
         vivo_ts.ko.  Replace touch rc/bins/firmware with the stock 14.1.14.6
         ones (vts_app_recovery 0.8.9 --update, TP-FW VER0x57) and re-run
         the touch setup action also once recovery.service=1 fires (after
         Skyward's system-init has loaded vivo_ts).
      c) adb: skyward-mtp.rc gates adbd start and the mtp+adb UDC bind on
         sys.usb.config_disable=0, a property nothing ever sets.  Drop it.
"""
import os, shutil, subprocess, sys
from pathlib import Path

# Paths are configurable for anyone rebuilding this port; defaults keep
# everything inside ./work next to this script.
#   SKYWARD_BASE_IMG       Skyward v2.2 for PD2243 Android 16 (from Type010's
#                          release; not redistributed here)
#   STOCK14_RAMDISK        extracted stock 14.1.14.6 recovery ramdisk tree
#   VENDOR_DLKM14_MODULES  raw/ modules/ directory of stock 14.1.14.6 vendor_dlkm
#   NEW_RECOVERY           our rebuilt system/bin/recovery (cargo build)
#   OUT_IMG                output image
W = Path(os.environ.get("PD2243_WORK", Path(__file__).resolve().parent))
SRC_IMG = Path(os.environ.get("SKYWARD_BASE_IMG", W / "work/skyward-v2.2-PD2243-A16.img"))
ORIG14 = Path(os.environ.get("STOCK14_RAMDISK", W / "work/stock14/ramdisk"))
BUILD = Path(os.environ.get("PD2243_BUILD", W / "work/build"))
ROOT = BUILD / "root"
MOD_SRC = Path(os.environ.get("VENDOR_DLKM14_MODULES", W / "work/vendor_dlkm14/lib/modules"))
OUT_IMG = Path(os.environ.get("OUT_IMG", W / "Skyward_PD2243_14.1.14.6_W10_v3.img"))
NEW_RECOVERY = Path(os.environ.get("NEW_RECOVERY", W / "work/recovery_v3"))

MODULES = [
    "adsp_loader_dlkm", "q6_pdr_dlkm", "q6_notifier_dlkm", "snd_event_dlkm",
    "gpr_dlkm", "spf_core_dlkm", "cnss2", "cnss_nl", "cnss_plat_ipc_qmi_svc",
    "cnss_prealloc", "cnss_utils", "qca_cld3_kiwi_v2", "wlan_firmware_service",
    "tz_log_dlkm",
]

# system/bin/touch is just a symlink to toybox (an applet, not the touch
# daemon), so only the real touch daemon binary is replaced.
TOUCH_FILES = [
    "system/bin/vts_app_recovery",
]


def run(cmd, cwd=None, check=True, **kw):
    print("+", " ".join(str(c) for c in cmd) if isinstance(cmd, list) else cmd)
    return subprocess.run(cmd, cwd=cwd, check=check, **kw)


def patch_svc_rc(path: Path):
    """Do not let init start its own hwservicemanager: patched Skyward reads
    the Android 14 system partition, finds hwservicemanager there and starts
    the installed system's own (with the HIDL manifest it writes first)."""
    text = path.read_text()
    old = "on init\n    start servicemanager\n    start hwservicemanager\n"
    new = "on init\n    start servicemanager\n"
    assert text.count(old) == 1, "svc.rc hwservicemanager start not found"
    path.write_text(text.replace(old, new))


def patch_touch_rc(path: Path):
    """Use stock 14 touch rc, and additionally replay its on-boot action
    on recovery.service=1 (after Skyward's system-init loaded vivo_ts)."""
    raw = (ORIG14 / "init.recovery.touch.rc").read_bytes()
    assert raw.startswith(b"on boot"), "unexpected stock touch rc header"
    marker = b"\r\nservice touchupdate "
    idx = raw.index(marker)
    action = raw[:idx + 2]  # keep CRLF after last command
    extra = b"on property:recovery.service=1" + action[len(b"on boot"):]
    path.write_bytes(raw + b"\r\n" + extra)


def patch_mtp_rc(path: Path):
    text = path.read_text()
    old = "on property:sys.usb.config=mtp,adb && property:sys.usb.config_disable=0\n"
    new = "on property:sys.usb.config=mtp,adb\n"
    assert text.count(old) == 1, "mtp adbd trigger not found"
    text = text.replace(old, new)
    path.write_text(text)


def main():
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)
    print("[1] unpacking Skyward base image ...")
    shutil.copy2(SRC_IMG, BUILD / "base.img")
    run(["magiskboot", "unpack", "-n", "base.img"], cwd=BUILD, stdout=subprocess.DEVNULL)
    # ramdisk.cpio is lz4 legacy compressed
    with open(BUILD / "ramdisk.cpio", "rb") as fi, open(BUILD / "ramdisk_raw.cpio", "wb") as fo:
        p = subprocess.run(["lz4", "-d", "-c"], stdin=fi, stdout=fo)
        if p.returncode != 0:
            sys.exit("lz4 decompress failed")
    ROOT.mkdir()
    with open(BUILD / "ramdisk_raw.cpio", "rb") as f:
        p = subprocess.run(["cpio", "-idmu", "--quiet"], cwd=ROOT, stdin=f,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if p.returncode not in (0, 2):
            sys.exit(f"cpio extract failed rc={p.returncode}")
        if not (ROOT / 'skyward/system-init').is_file():
            sys.exit('cpio extraction incomplete')
    print(f"    extracted entries: {sum(len(d) + len(f) for _, d, f in os.walk(ROOT))}")

    print("[2] replacing 14 vendor kernel modules with 14.1.14.6 official copies ...")
    mdst = ROOT / "vendor/lib/modules"
    mdst.mkdir(parents=True, exist_ok=True)
    for name in MODULES:
        src = MOD_SRC / f"{name}.ko"
        if not src.is_file():
            sys.exit(f"missing module source {src}")
        out = subprocess.check_output(["strings", str(src)]).decode("utf-8", "replace")
        vm = next((ln for ln in out.splitlines() if ln.startswith("vermagic=")), "")
        if "5.15.137-gdd77ea7ee2c2-dirty" not in vm or "vivo aarch64" not in vm:
            sys.exit(f"unexpected vermagic in {src}: {vm}")
        shutil.copy2(src, mdst / f"{name}.ko")
        os.chmod(mdst / f"{name}.ko", 0o644)
        print(f"    {name}.ko  {vm}")

    print("[3] patching init.recovery.svc.rc (leave hwservicemanager to Skyward) ...")
    patch_svc_rc(ROOT / "init.recovery.svc.rc")

    print("[4] replacing touch userspace stack with stock 14.1.14.6 ...")
    patch_touch_rc(ROOT / "init.recovery.touch.rc")
    print("    init.recovery.touch.rc <- stock 14 (+ recovery.service=1 replay)")
    for rel in TOUCH_FILES:
        src = ORIG14 / rel
        dst = ROOT / rel
        if not src.is_file():
            sys.exit(f"missing stock touch file {src}")
        shutil.copy2(src, dst)
        os.chmod(dst, 0o755)
        print(f"    {rel} <- stock 14")
    fw = ROOT / "vendor/firmware"
    old_fw = fw / "TP-FW-PD2243-LCMID32-VER0x58.bin"
    if old_fw.exists():
        old_fw.unlink()
        print("    removed TP-FW-PD2243-LCMID32-VER0x58.bin (16)")
    new_fw = ORIG14 / "vendor/firmware/TP-FW-PD2243-LCMID32-VER0x57.bin"
    if not new_fw.is_file():
        sys.exit(f"missing stock firmware {new_fw}")
    shutil.copy2(new_fw, fw / new_fw.name)
    os.chmod(fw / new_fw.name, 0o644)
    print("    added TP-FW-PD2243-LCMID32-VER0x57.bin (14)")

    print("[5] fixing skyward-mtp.rc (drop inert sys.usb.config_disable gate) ...")
    patch_mtp_rc(ROOT / "system/etc/init/skyward-mtp.rc")

    print("[5b] installing patched Skyward recovery binary (v3) ...")
    if not NEW_RECOVERY.is_file():
        sys.exit(f"missing patched recovery binary {NEW_RECOVERY}")
    dst = ROOT / "system/bin/recovery"
    shutil.copy2(NEW_RECOVERY, dst)
    os.chmod(dst, 0o755)
    print(f"    system/bin/recovery <- {NEW_RECOVERY} ({dst.stat().st_size} bytes)")

    ref = subprocess.check_output(["strings", str(ROOT / "skyward/system-init")]).decode("utf-8", "replace")
    assert "skyward system-init" in ref, "ramdisk sanity check failed"

    print("[6] packing ramdisk.cpio ...")
    files = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames.sort(); filenames.sort()
        for d in dirnames:
            files.append(os.path.relpath(os.path.join(dirpath, d), ROOT))
        for f in filenames:
            files.append(os.path.relpath(os.path.join(dirpath, f), ROOT))
    files.sort()
    lst = "\n".join(files) + "\n"
    cpio_path = BUILD / "ramdisk_new.cpio"
    p = subprocess.run(["cpio", "-o", "-H", "newc", "--owner", "0:0", "-F", str(cpio_path)],
                       cwd=ROOT, input=lst.encode())
    if p.returncode != 0:
        sys.exit("cpio pack failed")
    print(f"    entries: {len(files)}, cpio size: {cpio_path.stat().st_size}")

    print("[7] repacking into Skyward container ...")
    repack = BUILD / "repack"
    repack.mkdir()
    run(["magiskboot", "unpack", str(BUILD / "base.img")], cwd=repack, stdout=subprocess.DEVNULL)
    shutil.copy2(cpio_path, repack / "ramdisk.cpio")
    run(["magiskboot", "repack", str(BUILD / "base.img"), str(OUT_IMG)], cwd=repack)
    print(f"    output: {OUT_IMG} size={OUT_IMG.stat().st_size}")
    print("DONE")


if __name__ == "__main__":
    main()
