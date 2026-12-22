#!/usr/bin/env python3
"""きつねRufus for Ubuntu v0.1 — USB書き込みツール（Ubuntu/きつねOS用）。

オリジナル実装。破壊的操作は必ず:
- システムディスク（/ を含むディスク）を拒否
- 明示的な YES 確認（CLIでは --yes）
を通過した場合のみ実行する。
"""
import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

VERSION = "0.1.3"

# macrecovery board ID（OpenCorePkg 1.0.8 recovery_urls.txt で確認済み）
MACOS_RECOVERY = {
    "high-sierra": ("Mac-7BA5B2D9E42DDD94", "00000000000J80300", None),
    "mojave": ("Mac-7BA5B2DFE22DDD8C", "00000000000KXPG00", None),
    "catalina": ("Mac-00BE6ED71E35EB86", "00000000000000000", None),
    "big-sur": ("Mac-2BD1B31983FE1663", "00000000000000000", None),
    "monterey": ("Mac-E43C1C25D4880AD6", "00000000000000000", None),
    "ventura": ("Mac-B4831CEBD52A0C4C", "00000000000000000", None),
    "sonoma": ("Mac-827FAC58A8FDFA22", "00000000000000000", None),
    "sequoia": ("Mac-7BA5B2D9E42DDD94", "00000000000000000", None),
    "tahoe": ("Mac-CFF7D910A743CAAF", "00000000000000000", "latest"),
}
OPENCORE_VERSION = "1.0.8"


def system_disk(runner=subprocess.run):
    """'/' を含むディスク名（例 sda / nvme0n1）を返す。分からなければ None。"""
    try:
        src = runner(["findmnt", "-no", "SOURCE", "/"],
                     capture_output=True, text=True, timeout=10).stdout.strip()
        if not src:
            return None
        pk = runner(["lsblk", "-no", "PKNAME", src],
                    capture_output=True, text=True, timeout=10).stdout.strip()
        if pk:
            return pk.splitlines()[0].strip()
        return Path(src).name
    except (OSError, subprocess.SubprocessError):
        return None


def list_devices(lsblk_json=None, runner=subprocess.run):
    """ブロックデバイス一覧。システムディスクには印を付ける。"""
    if lsblk_json is None:
        out = runner(["lsblk", "-J", "-d", "-o",
                      "NAME,SIZE,TRAN,RM,MODEL,TYPE"],
                     capture_output=True, text=True, timeout=10).stdout
        lsblk_json = out
    data = json.loads(lsblk_json) if isinstance(lsblk_json, str) else lsblk_json
    sys_disk = system_disk(runner) if runner is subprocess.run else None
    devices = []
    for d in data.get("blockdevices", []):
        if d.get("type") != "disk":
            continue
        devices.append({
            "name": d.get("name", ""),
            "path": f"/dev/{d.get('name', '')}",
            "size": d.get("size", ""),
            "tran": d.get("tran") or "",
            "removable": str(d.get("rm")) in ("1", "True", "true"),
            "model": (d.get("model") or "").strip(),
            "is_system": d.get("name") == sys_disk,
            "is_usb": (d.get("tran") == "usb"
                       or str(d.get("rm")) in ("1", "True", "true")),
        })
    return devices


def guard_device(device, yes=False, runner=subprocess.run, allow_file=False):
    """破壊的操作の安全確認。問題があれば例外。"""
    if not yes:
        raise PermissionError(
            "確認がありません。CLIでは --yes、画面では YES 入力が必要です")
    name = Path(device).name
    sys_disk = system_disk(runner)
    # パーティション名 (sda1 / nvme0n1p1) も親ディスクで判定
    base = name.rstrip("0123456789")
    if name.startswith("nvme") or name.startswith("mmcblk"):
        base = name.split("p")[0]
    if sys_disk and name in (sys_disk,) or (sys_disk and base == sys_disk):
        raise PermissionError(
            f"{device} はシステムディスク（きつねOS/Ubuntu本体）なので拒否します")
    p = Path(device)
    if allow_file:
        return True
    try:
        mode = p.stat().st_mode
    except OSError:
        raise ValueError(f"デバイスが存在しません: {device}")
    if not stat.S_ISBLK(mode):
        raise ValueError(f"ブロックデバイスではありません: {device}")
    return True


def ensure_sudo(runner=subprocess.run):
    """sudoパスワードを先にターミナルで入力してもらう（後段で固まらないため）。"""
    if runner is not subprocess.run:
        return
    print("管理者パスワードを入力してね（打っても画面には出ないよ）")
    r = runner(["sudo", "-v"], timeout=180)
    if getattr(r, "returncode", 0) != 0:
        raise PermissionError("管理者パスワードが確認できませんでした")


def write_image(image, device, yes=False, progress=None, runner=subprocess.run,
                allow_file=False):
    """ISO/IMGをDD方式で書き込む。進捗%をコールバックする。"""
    guard_device(device, yes=yes, runner=runner, allow_file=allow_file)
    image = Path(image)
    if not image.is_file():
        raise ValueError(f"イメージファイルがありません: {image}")
    total = image.stat().st_size
    done = 0
    with open(image, "rb") as src, open(device, "wb") as dst:
        while True:
            chunk = src.read(1024 * 1024)
            if not chunk:
                break
            dst.write(chunk)
            done += len(chunk)
            if progress and total:
                progress(done * 100 // total)
        dst.flush()
        os.fsync(dst.fileno())
    if progress:
        progress(100)
    return done


def format_fat32(device, label="MACUSB", yes=False, runner=subprocess.run):
    """GPT + FAT32 1パーティションにフォーマットする。"""
    guard_device(device, yes=yes, runner=runner)
    ensure_sudo(runner)
    def run(cmd, **kw):
        r = runner(cmd, capture_output=True, text=True, timeout=120, **kw)
        if getattr(r, "returncode", 0) != 0:
            raise RuntimeError(f"コマンド失敗: {' '.join(cmd)}\n{r.stderr}")
        return r
    # マウント解除（失敗しても続行）
    parts = runner(["lsblk", "-lno", "NAME", device],
                   capture_output=True, text=True, timeout=10).stdout.splitlines()
    for part in parts[1:]:
        runner(["sudo", "umount", f"/dev/{part.strip()}"],
               capture_output=True, text=True, timeout=30)
    run(["sudo", "wipefs", "-a", device])
    table = ('label: gpt\nstart=2048, '
             'type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B, '
             f'name="{label}"\n')
    run(["sudo", "sfdisk", device], input=table)
    runner(["sudo", "partprobe", device], capture_output=True, text=True,
           timeout=30)
    part = f"{device}1"
    if not Path(part).exists() and Path(f"{device}p1").exists():
        part = f"{device}p1"
    run(["sudo", "mkfs.vfat", "-F", "32", "-n", label, part])
    return part


def download_macrecovery(work_dir, log=print):
    """公式OpenCorePkgからmacrecovery.pyを取り出す。"""
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    url = (f"https://github.com/acidanthera/OpenCorePkg/releases/download/"
           f"{OPENCORE_VERSION}/OpenCore-{OPENCORE_VERSION}-RELEASE.zip")
    zip_path = work / "OpenCorePkg.zip"
    log("公式OpenCorePkgをダウンロード中...")
    req = urllib.request.Request(url, headers={"User-Agent": "kitsune-rufus"})
    with urllib.request.urlopen(req, timeout=180) as resp, open(zip_path, "wb") as f:
        shutil.copyfileobj(resp, f)
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.endswith("macrecovery.py")]
        if not names:
            raise RuntimeError("macrecovery.pyが見つかりません")
        z.extract(names[0], work)
        return work / names[0]


def download_recovery(macos_key, dest_dir, macrecovery_py=None, runner=subprocess.run,
                      log=print):
    """Apple公式からrecoveryイメージをダウンロードする。"""
    if macos_key not in MACOS_RECOVERY:
        raise ValueError(f"未知のmacOS: {macos_key}")
    board, mlb, os_flag = MACOS_RECOVERY[macos_key]
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    if macrecovery_py is None:
        macrecovery_py = download_macrecovery(dest, log=log)
    cmd = [sys.executable, str(macrecovery_py), "-b", board, "-m", mlb]
    if os_flag:
        cmd += ["-os", os_flag]
    cmd += ["download"]
    log(f"Apple公式から{macos_key}インストーラーをダウンロード中...")
    r = runner(cmd, cwd=str(dest), capture_output=True, text=True, timeout=1800)
    if getattr(r, "returncode", 0) != 0:
        raise RuntimeError(f"ダウンロード失敗:\n{r.stdout}\n{r.stderr}")
    # macrecoveryは cwd/com.apple.recovery.boot/ の中に保存する
    found = [p for p in dest.rglob("*.dmg")] + \
            [p for p in dest.rglob("*.chunklist")]
    if not found:
        raise RuntimeError("ダウンロードしたファイルが見つかりません")
    flat = []
    for p in found:
        target = dest / p.name
        if p.resolve() != target.resolve():
            shutil.move(str(p), str(target))
        flat.append(target)
    return flat


def make_macos_usb(macos_key, efi_dir, device, yes=False, runner=subprocess.run,
                   log=print, progress=None):
    """macOSインストールUSBを作る（フォーマット→recovery+EFIコピー）。"""
    guard_device(device, yes=yes, runner=runner)
    efi = Path(efi_dir)
    if not (efi / "OC/config.plist").is_file() and (efi / "EFI/OC/config.plist").is_file():
        efi = efi / "EFI"
    if not (efi / "OC/config.plist").is_file():
        raise ValueError(f"EFIフォルダではありません: {efi_dir}")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        recovery_dir = Path(tmp) / "com.apple.recovery.boot"
        download_recovery(macos_key, recovery_dir, runner=runner, log=log)
        part = format_fat32(device, yes=yes, runner=runner)
        mnt = Path(tmp) / "mnt"
        mnt.mkdir()
        r = runner(["sudo", "mount", part, str(mnt)],
                   capture_output=True, text=True, timeout=60)
        if getattr(r, "returncode", 0) != 0:
            raise RuntimeError(f"マウント失敗: {r.stderr}")
        try:
            runner(["sudo", "cp", "-r", str(efi), str(recovery_dir), str(mnt) + "/"],
                   capture_output=True, text=True, timeout=600)
            runner(["sync"], capture_output=True, text=True, timeout=120)
        finally:
            runner(["sudo", "umount", str(mnt)],
                   capture_output=True, text=True, timeout=60)
    if progress:
        progress(100)
    log("macOSインストールUSBが完成しました")
    return True


def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    root = tk.Tk()
    root.title("きつねRufus for Ubuntu")
    root.geometry("720x560")
    box = tk.Text(root, height=14)
    box.pack(fill="both", expand=True, padx=8, pady=8)
    bar = ttk.Progressbar(root, maximum=100)
    bar.pack(fill="x", padx=8)

    def log(msg):
        box.insert("end", str(msg) + "\n")
        box.see("end")
        root.update_idletasks()

    def confirm(device):
        ans = simpledialog.askstring(
            "確認", f"{device} の中身を全部消します。\nよければ YES と入力してね")
        return ans == "YES"

    def pick_device():
        devices = [d for d in list_devices() if d["is_usb"] and not d["is_system"]]
        if not devices:
            messagebox.showwarning("注意", "USBメモリが見つかりません")
            return None
        if len(devices) == 1:
            return devices[0]["path"]
        names = "\n".join(f"{i+1}) {d['path']} {d['size']} {d['model']}"
                          for i, d in enumerate(devices))
        ans = simpledialog.askstring("USB選択", names + "\n番号を入力してね")
        try:
            return devices[int(ans) - 1]["path"]
        except (ValueError, IndexError, TypeError):
            return None

    def on_list():
        for d in list_devices():
            mark = " ★システム（触らない）" if d["is_system"] else ""
            log(f"{d['path']} {d['size']} {d['tran']} {d['model']}{mark}")

    def on_write():
        image = filedialog.askopenfilename(
            filetypes=[("イメージ", "*.iso *.img"), ("すべて", "*.*")])
        if not image:
            return
        device = pick_device()
        if device and confirm(device):
            try:
                write_image(image, device, yes=True,
                            progress=lambda p: bar.configure(value=p))
                messagebox.showinfo("完成", "書き込みが終わりました")
            except Exception as e:
                messagebox.showerror("エラー", str(e))

    def on_format():
        device = pick_device()
        if device and confirm(device):
            try:
                format_fat32(device, yes=True)
                messagebox.showinfo("完成", "FAT32でフォーマットしました")
            except Exception as e:
                messagebox.showerror("エラー", str(e))

    def on_macos():
        keys = list(MACOS_RECOVERY.keys())
        ans = simpledialog.askstring(
            "macOS選択",
            "作るmacOSを入力してね:\n" + " / ".join(keys),
            initialvalue="big-sur")
        if not ans or ans.strip() not in MACOS_RECOVERY:
            if ans:
                messagebox.showwarning("注意", f"未知のmacOS: {ans}")
            return
        efi = filedialog.askdirectory(
            title="EFIフォルダを選んでね",
            initialdir=str(Path.home() / "kitsune-efi-out"))
        if not efi:
            return
        device = pick_device()
        if device and confirm(device):
            try:
                log(f"{ans.strip()} のインストールUSBを作成中...")
                make_macos_usb(ans.strip(), efi, device, yes=True, log=log,
                               progress=lambda p: bar.configure(value=p))
                messagebox.showinfo("完成", "macOSインストールUSBが完成しました")
            except Exception as e:
                messagebox.showerror("エラー", str(e))

    tk.Button(root, text="macOSインストールUSBを作る", font=("", 16),
              command=on_macos).pack(fill="x", padx=8, pady=4)
    tk.Button(root, text="デバイス一覧", font=("", 14), command=on_list).pack(
        fill="x", padx=8, pady=4)
    tk.Button(root, text="ISO/IMGをUSBへ書き込む", font=("", 16),
              command=on_write).pack(fill="x", padx=8, pady=4)
    tk.Button(root, text="USBをFAT32でフォーマット", font=("", 14),
              command=on_format).pack(fill="x", padx=8, pady=4)
    root.mainloop()


def main(argv=None):
    p = argparse.ArgumentParser(description="きつねRufus for Ubuntu — USB書き込み")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("list", help="デバイス一覧（システムディスク表示つき）")
    w = sub.add_parser("write", help="ISO/IMGをDD書き込み")
    w.add_argument("image")
    w.add_argument("--device", required=True)
    w.add_argument("--yes", action="store_true", help="消去に同意")
    f = sub.add_parser("format", help="FAT32 GPTでフォーマット")
    f.add_argument("--device", required=True)
    f.add_argument("--label", default="MACUSB")
    f.add_argument("--yes", action="store_true")
    m = sub.add_parser("macos-usb", help="macOSインストールUSB作成")
    m.add_argument("--macos", required=True, choices=list(MACOS_RECOVERY.keys()))
    m.add_argument("--efi", required=True)
    m.add_argument("--device", required=True)
    m.add_argument("--yes", action="store_true")
    args = p.parse_args(argv)

    if args.cmd == "list":
        for d in list_devices():
            mark = " ★システム（触らない）" if d["is_system"] else ""
            usb = " USB" if d["is_usb"] else ""
            print(f"{d['path']} {d['size']} {d['tran']}{usb} {d['model']}{mark}")
    elif args.cmd == "write":
        done = write_image(args.image, args.device, yes=args.yes,
                           progress=lambda p: print(f"\r{p}%", end="", flush=True))
        print(f"\n書き込み完了: {done} bytes")
    elif args.cmd == "format":
        part = format_fat32(args.device, label=args.label, yes=args.yes)
        print(f"フォーマット完了: {part}")
    elif args.cmd == "macos-usb":
        make_macos_usb(args.macos, args.efi, args.device, yes=args.yes,
                       progress=lambda p: print(f"\r{p}%", end="", flush=True))
        print("\n完成しました")
    else:
        run_gui()
    return 0


if __name__ == "__main__":
    sys.exit(main())
