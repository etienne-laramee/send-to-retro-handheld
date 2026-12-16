"""Send ROMs (or ZIP archives) to retro handhelds (Miyoo Mini Plus / OnionOS, TrimUI Smart Pro S / SpruceOS).
Usage: miyoo_send.py [--device NAME] [--ip ADDR] [--dry-run] file [file ...]
Config: config.json next to this script."""
import argparse
import concurrent.futures
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
EXAMPLE_CONFIG_PATH = os.path.join(HERE, "config.example.json")

ROMS = "/mnt/SDCARD/Roms"
EMU = "/mnt/SDCARD/Emu"

# Shared single-file ROM extension -> Roms folder
BASE_EXT = {
    "nes": "FC", "fds": "FC", "unf": "FC", "unif": "FC",
    "sfc": "SFC", "smc": "SFC", "fig": "SFC", "swc": "SFC",
    "gb": "GB", "gbc": "GBC", "gba": "GBA",
    "md": "MD", "gen": "MD", "smd": "MD",
    "sms": "MS", "gg": "GG", "32x": "THIRTYTWOX",
    "pce": "PCE", "ngp": "NGP", "ngc": "NGP", "ws": "WS", "wsc": "WS",
    "vb": "VB", "a26": "ATARI", "a78": "SEVENTYEIGHTHUNDRED", "lnx": "LYNX",
    "p8": "PICO", "dosz": "DOS", "nds": "NDS", "min": "POKE",
    "cue": "PS", "pbp": "PS",
}

OS_PROFILES = {
    "onion": {
        "extra_ext": {"chd": "PS"},
        "ambiguous": {"zip", "7z", "iso", "bin", "img"},
        "systems_pick": [
            "SFC", "FC", "GB", "GBC", "GBA", "MD", "MS", "GG", "PCE",
            "NGP", "WS", "ATARI", "ARCADE", "FBNEO", "NEOGEO", "PS", "DOS",
        ],
    },
    "spruce": {
        "extra_ext": {
            "z64": "N64", "n64": "N64", "v64": "N64",
            "cso": "PSP", "cdi": "DC", "gdi": "DC",
        },
        "ambiguous": {"zip", "7z", "iso", "bin", "img", "chd"},
        "systems_pick": [
            "SFC", "FC", "GB", "GBC", "GBA", "MD", "MS", "GG", "PCE",
            "NGP", "WS", "ATARI", "ARCADE", "FBNEO", "NEOGEO", "PS",
            "N64", "PSP", "DC", "SATURN", "SEGACD", "NDS", "DOS",
        ],
    },
}

# Disc formats that cannot run zipped even when system is ambiguous on multi-disc devices
EXTRACTABLE_DISC_EXT = {"chd", "iso"}

# System folder -> candidate Libretro Thumbnails repo folder names (for SpruceOS PC-side scraping)
LIBRETRO_SYSTEMS = {
    "FC": ["Nintendo - Nintendo Entertainment System", "Nintendo - Family Computer Disk System"],
    "FDS": ["Nintendo - Family Computer Disk System"],
    "SFC": ["Nintendo - Super Nintendo Entertainment System"],
    "GB": ["Nintendo - Game Boy"],
    "GBC": ["Nintendo - Game Boy Color"],
    "GBA": ["Nintendo - Game Boy Advance"],
    "NDS": ["Nintendo - Nintendo DS"],
    "N64": ["Nintendo - Nintendo 64"],
    "VB": ["Nintendo - Virtual Boy"],
    "POKE": ["Nintendo - Pokemon Mini"],
    "MD": ["Sega - Mega Drive - Genesis"],
    "MS": ["Sega - Master System - Mark III"],
    "GG": ["Sega - Game Gear"],
    "THIRTYTWOX": ["Sega - 32X"],
    "32X": ["Sega - 32X"],
    "SEGACD": ["Sega - Mega-CD - Sega CD"],
    "SATURN": ["Sega - Saturn"],
    "DC": ["Sega - Dreamcast"],
    "PS": ["Sony - PlayStation"],
    "PSP": ["Sony - PlayStation Portable"],
    "PCE": ["NEC - PC Engine - TurboGrafx 16"],
    "PCECD": ["NEC - PC Engine CD - TurboGrafx-CD"],
    "NGP": ["SNK - Neo Geo Pocket Color", "SNK - Neo Geo Pocket"],
    "NGPC": ["SNK - Neo Geo Pocket Color"],
    "NEOGEO": ["SNK - Neo Geo"],
    "WS": ["Bandai - WonderSwan Color", "Bandai - WonderSwan"],
    "WSC": ["Bandai - WonderSwan Color"],
    "ATARI": ["Atari - 2600"],
    "SEVENTYEIGHTHUNDRED": ["Atari - 7800"],
    "LYNX": ["Atari - Lynx"],
    "ARCADE": ["MAME", "FBNeo - Arcade Games"],
    "FBNEO": ["FBNeo - Arcade Games", "MAME"],
    "DOS": ["DOS"],
}

VIRTUAL_ADAPTER_HINTS = (
    "wsl", "vethernet", "hyper-v", "docker", "vmware", "virtualbox",
    "vbox", "tailscale", "zerotier", "loopback", "bluetooth", "hamachi",
)

JUNK_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}


def load_config():
    if not os.path.exists(CONFIG_PATH) and os.path.exists(EXAMPLE_CONFIG_PATH):
        shutil.copyfile(EXAMPLE_CONFIG_PATH, CONFIG_PATH)
    with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    # Backwards compatibility with legacy single-device flat config.json
    if "devices" not in raw:
        raw = {
            "default_device": "Miyoo",
            "devices": {
                "Miyoo": {
                    "os": "onion",
                    "host": raw.get("host", ""),
                    "port": int(raw.get("port", 22)),
                    "user": raw.get("user", "onion"),
                    "password": raw.get("password", "onion"),
                }
            },
        }
    return raw


def save_config(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, CONFIG_PATH)


def select_device(cfg, requested_name):
    devices = cfg.get("devices", {})
    if not devices:
        raise SystemExit("No devices configured in config.json.")
    if requested_name:
        for name in devices:
            if name.lower() == requested_name.lower():
                return name, devices[name]
        raise SystemExit(f"Unknown device '{requested_name}'. Configured: {', '.join(devices)}")
    default = cfg.get("default_device")
    if default and default in devices:
        return default, devices[default]
    first = next(iter(devices))
    return first, devices[first]


def get_os_profile(dev):
    os_name = dev.get("os", "onion").lower()
    prof = OS_PROFILES.get(os_name, OS_PROFILES["onion"])
    ext_map = dict(BASE_EXT)
    ext_map.update(prof["extra_ext"])
    return os_name, ext_map, prof["ambiguous"], prof["systems_pick"]


def _escape_bat_value(val):
    out = val.replace("%", "%%")
    for ch in ("^", "&", "|", "<", ">", "(", ")"):
        out = out.replace(ch, "^" + ch)
    return out


class SSHSession:
    def __init__(self, dev, host):
        self.dev = dev
        self.host = host
        self.port = int(dev.get("port", 22))
        self.askpass_path = os.path.join(
            tempfile.gettempdir(), f"handheld_askpass_{os.getpid()}.bat"
        )
        with open(self.askpass_path, "w", encoding="ascii", errors="replace") as fh:
            fh.write("@echo off\r\necho " + _escape_bat_value(str(dev.get("password", ""))) + "\r\n")
        self.env = os.environ.copy()
        self.env.update(
            SSH_ASKPASS=self.askpass_path,
            SSH_ASKPASS_REQUIRE="force",
            DISPLAY="x:0",
        )

    def cleanup(self):
        try:
            if os.path.exists(self.askpass_path):
                os.remove(self.askpass_path)
        except OSError:
            pass

    def cmd_for(self, host=None, connect_timeout=10):
        target = host or self.host
        return [
            "ssh",
            "-p", str(self.port),
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=NUL",
            "-o", "NumberOfPasswordPrompts=1",
            "-o", "HostKeyAlgorithms=+ssh-rsa,ssh-dss",
            "-o", "PubkeyAcceptedAlgorithms=+ssh-rsa",
            "-o", "MACs=+hmac-sha1,hmac-sha1-96",
            "-o", "KexAlgorithms=+diffie-hellman-group14-sha1,diffie-hellman-group1-sha1",
            "-o", "Ciphers=+aes128-cbc,3des-cbc,aes128-ctr,aes256-ctr",
            "-o", "LogLevel=ERROR",
            "-o", f"ConnectTimeout={connect_timeout}",
            "-T",
            f'{self.dev["user"]}@{target}',
        ]

    def run(self, remote_cmd, host=None, stdin=None, input_bytes=None, connect_timeout=10, timeout=None):
        cmd = self.cmd_for(host=host, connect_timeout=connect_timeout) + [remote_cmd]
        if input_bytes is not None:
            return subprocess.run(
                cmd,
                input=input_bytes,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self.env,
                timeout=timeout,
            )
        return subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL if stdin is None else stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.env,
            text=True,
            errors="replace",
            timeout=timeout,
        )


def q(s):  # single-quote for POSIX sh
    return "'" + s.replace("'", "'\\''") + "'"


def tcp_port_open(host, port, timeout=0.6):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def verify_device(session, host, tcp_timeout=1.5, ssh_timeout=5):
    if not host:
        return False, "empty host"
    if not tcp_port_open(host, session.port, timeout=tcp_timeout):
        return False, f"port {session.port} unreachable"
    os_name = session.dev.get("os", "onion").lower()
    if os_name == "onion":
        probe = "[ -d /mnt/SDCARD/.tmp_update ] && echo ONION_OK"
        token = "ONION_OK"
    elif os_name == "spruce":
        probe = "([ -d /mnt/SDCARD/spruce ] || [ -d /mnt/SDCARD/Roms ]) && [ ! -d /mnt/SDCARD/.tmp_update ] && echo SPRUCE_OK"
        token = "SPRUCE_OK"
    else:
        probe = "[ -d /mnt/SDCARD/Roms ] && echo DEVICE_OK"
        token = "DEVICE_OK"
    try:
        res = session.run(probe, host=host, connect_timeout=ssh_timeout, timeout=ssh_timeout + 4)
    except subprocess.TimeoutExpired:
        return False, "SSH timed out"
    except OSError as exc:
        return False, str(exc)
    if token in res.stdout:
        return True, ""
    err = (res.stderr or "").strip()
    return False, err or "not the expected device"


def _parse_ipv4(ip_str):
    try:
        addr = ipaddress.IPv4Address(ip_str.strip())
        if addr.is_loopback or addr.is_link_local or addr.is_multicast:
            return None
        return addr
    except ValueError:
        return None


def get_local_subnets(last_host=""):
    """Return prioritized list of (ipaddress.IPv4Network(/24), own_ips_set) to scan."""
    primary_subnets = []
    secondary_subnets = []
    own_ips = set()

    # 1. Last known host's /24 gets highest priority
    last_addr = _parse_ipv4(last_host or "")
    if last_addr:
        primary_subnets.append(ipaddress.IPv4Network(f"{last_addr}/24", strict=False))

    # 2. Default outbound LAN interface via UDP socket trick
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            out_ip = _parse_ipv4(s.getsockname()[0])
            if out_ip:
                own_ips.add(str(out_ip))
                primary_subnets.append(ipaddress.IPv4Network(f"{out_ip}/24", strict=False))
    except OSError:
        pass

    # 3. Active Windows adapters from ipconfig
    try:
        out = subprocess.run(
            ["ipconfig"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, errors="replace", timeout=5,
        ).stdout
        adapter = ""
        for line in out.splitlines():
            if line and not line[0].isspace() and line.rstrip().endswith(":"):
                adapter = line.strip().lower()
                continue
            m = re.search(r"IPv4[^:]*:\s*(\d+\.\d+\.\d+\.\d+)", line)
            if not m:
                continue
            addr = _parse_ipv4(m.group(1))
            if not addr:
                continue
            own_ips.add(str(addr))
            net = ipaddress.IPv4Network(f"{addr}/24", strict=False)
            is_virtual = any(h in adapter for h in VIRTUAL_ADAPTER_HINTS)
            if is_virtual or not addr.is_private:
                secondary_subnets.append(net)
            else:
                primary_subnets.append(net)
    except Exception:
        pass

    # Deduplicate while preserving priority order
    seen = set()
    ordered = []
    for net in primary_subnets + secondary_subnets:
        if net not in seen:
            seen.add(net)
            ordered.append(net)
    return ordered, own_ips


def scan_for_device(session, device_name, last_host=""):
    subnets, own_ips = get_local_subnets(last_host)
    if not subnets:
        return None
    for net in subnets:
        print(f"SCAN  searching {net} for {device_name} ...", flush=True)
        candidates = [str(ip) for ip in net.hosts() if str(ip) not in own_ips]
        open_hosts = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=64) as pool:
            futs = {pool.submit(tcp_port_open, ip, session.port, 0.5): ip for ip in candidates}
            for fut in concurrent.futures.as_completed(futs):
                if fut.result():
                    open_hosts.append(futs[fut])
        if not open_hosts:
            continue
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(open_hosts))) as pool:
            futs = {
                pool.submit(verify_device, session, ip, 1.5, 4): ip
                for ip in sorted(open_hosts)
            }
            for fut in concurrent.futures.as_completed(futs):
                ok, _ = fut.result()
                if ok:
                    return futs[fut]
    return None


def prompt_for_ip(device_name, initial_ip="", message=None):
    prompt_text = message or f"Could not find {device_name} automatically.\nEnter its IP address:"
    try:
        import tkinter as tk
        from tkinter import simpledialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        val = simpledialog.askstring(
            f"Connect to {device_name}",
            prompt_text,
            initialvalue=initial_ip or "",
            parent=root,
        )
        root.destroy()
        return val.strip() if val is not None else None
    except Exception:
        suffix = f" [{initial_ip}]" if initial_ip else ""
        try:
            val = input(f"{prompt_text}{suffix} (leave blank to cancel): ").strip()
        except EOFError:
            return None
        return val or None


def resolve_host(cfg, device_name, dev, session, cli_ip=None):
    saved_host = (dev.get("host") or "").strip()

    if cli_ip:
        print(f"TRY   {device_name} at {cli_ip} ...", flush=True)
        ok, err = verify_device(session, cli_ip)
        if ok:
            if cli_ip != saved_host:
                dev["host"] = cli_ip
                save_config(cfg)
                print(f"SAVE  updated {device_name} IP to {cli_ip} in config.json")
            return cli_ip
        print(f"FAIL  {cli_ip}: {err}")
        prefill = cli_ip
        first_msg = f"Could not connect to {device_name} at {cli_ip} ({err}).\nEnter a new IP address:"
    else:
        if saved_host:
            print(f"TRY   {device_name} at {saved_host} ...", flush=True)
            ok, err = verify_device(session, saved_host)
            if ok:
                return saved_host
            print(f"MISS  {saved_host} ({err}) - scanning local network ...", flush=True)
        else:
            print(f"SCAN  no saved IP for {device_name} - scanning local network ...", flush=True)

        found = scan_for_device(session, device_name, saved_host)
        if found:
            print(f"FOUND {device_name} at {found}")
            if found != saved_host:
                dev["host"] = found
                save_config(cfg)
                print(f"SAVE  updated {device_name} IP to {found} in config.json")
            return found

        print(f"MISS  {device_name} not found on local network.")
        prefill = saved_host
        first_msg = (
            f"Could not find {device_name} on the network.\n"
            f"Make sure Wi-Fi and SSH are enabled, then enter its IP address:"
        )

    msg = first_msg
    while True:
        entered = prompt_for_ip(device_name, initial_ip=prefill, message=msg)
        if not entered:
            return None
        print(f"TRY   {device_name} at {entered} ...", flush=True)
        ok, err = verify_device(session, entered)
        if ok:
            if entered != saved_host:
                dev["host"] = entered
                save_config(cfg)
                print(f"SAVE  updated {device_name} IP to {entered} in config.json")
            return entered
        print(f"FAIL  {entered}: {err}")
        prefill = entered
        msg = f"Could not reach {device_name} at {entered} ({err}).\nTry another IP address:"


def clean_name(fn):
    base, ext = os.path.splitext(fn)
    ext = ext.lower()
    base = re.sub(r"\s*#\s*\w+\s*$", "", base)                     # "# GBA" junk
    base = re.sub(r"\s*\[[^\]]*\]", "", base)                      # [!] [b1] tags
    for a, b in (("(U)", "(USA)"), ("(E)", "(Europe)"), ("(J)", "(Japan)"), ("(UE)", "(USA, Europe)")):
        base = base.replace(a, b)
    base = re.sub(r"\bthe Sacred\b", "The Sacred", base)
    base = re.sub(r"\s+", " ", base).strip()
    return base + ext


def pick_system(fn, systems_pick, device_name="Handheld"):
    try:
        import tkinter as tk
        from tkinter import simpledialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        s = simpledialog.askstring(
            device_name,
            f"System folder for\n{fn}\n(one of: {', '.join(systems_pick)})",
            parent=root,
        )
        root.destroy()
        return (s or "").strip().upper() or None
    except Exception:
        try:
            return input(f"System folder for {fn} ({', '.join(systems_pick)}): ").strip().upper() or None
        except EOFError:
            return None


def parse_cue_references(cue_path):
    """Return list of (local_path, exact_cue_filename) for files referenced inside a .cue."""
    cue_dir = os.path.dirname(cue_path)
    try:
        entries = os.listdir(cue_dir)
    except OSError:
        return []
    lower_map = {e.lower(): e for e in entries}
    refs = []
    seen = set()
    try:
        with open(cue_path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = re.match(r'^\s*FILE\s+(?:"([^"]+)"|(\S+))\s+', line, re.IGNORECASE)
                if not m:
                    continue
                ref_name = os.path.basename((m.group(1) or m.group(2)).strip())
                actual = lower_map.get(ref_name.lower())
                if not actual:
                    continue
                full = os.path.join(cue_dir, actual)
                norm = os.path.normcase(os.path.abspath(full))
                if os.path.isfile(full) and norm not in seen:
                    seen.add(norm)
                    refs.append((full, ref_name))
    except OSError:
        return []
    return refs


def safe_extract_zip(zip_path, dest_dir):
    extracted = []
    dest_real = os.path.realpath(dest_dir)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            parts = [p for p in re.split(r"[\\/]+", info.filename) if p and p != "."]
            if not parts:
                continue
            if any(p == "__MACOSX" for p in parts) or parts[-1].lower() in JUNK_NAMES:
                continue
            target = os.path.realpath(os.path.join(dest_real, *parts))
            if os.path.commonpath([dest_real, target]) != dest_real:
                continue  # skip Zip Slip entries
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info, "r") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            extracted.append(target)
    return sorted(extracted)


def plan_from_paths(file_paths, ext_map, ambiguous, systems_pick, device_name, dry, is_zip_contents=False):
    """Build transfer plan items: list of (local_path, sys_folder, remote_name, companions).
    Each companion is (local_path, exact_remote_name).
    Returns (plan, found_any_rom)."""
    plan = []
    claimed = set()
    found_any = False

    # Pass 1: pair .cue files with their referenced .bin/.img tracks first
    cue_files = [p for p in file_paths if os.path.splitext(p)[1].lower() == ".cue"]
    for p in cue_files:
        fn = os.path.basename(p)
        sysf = ext_map.get("cue", "PS")
        companions = parse_cue_references(p)
        for comp_path, _ in companions:
            claimed.add(os.path.normcase(os.path.abspath(comp_path)))
        claimed.add(os.path.normcase(os.path.abspath(p)))
        found_any = True
        plan.append((p, sysf, clean_name(fn), companions))

    # Pass 2: all other unclaimed files
    for p in file_paths:
        norm = os.path.normcase(os.path.abspath(p))
        if norm in claimed:
            continue
        fn = os.path.basename(p)
        if fn.lower() in JUNK_NAMES:
            continue
        ext = os.path.splitext(fn)[1].lstrip(".").lower()
        sysf = ext_map.get(ext)
        if sysf is None:
            if is_zip_contents:
                # Inside a zip, only extract disc images (.chd/.iso) if ambiguous; ignore .bin/.txt/etc.
                if ext in EXTRACTABLE_DISC_EXT and ext in ambiguous:
                    found_any = True
                    sysf = pick_system(fn, systems_pick, device_name) if not dry else "?"
                    if not sysf:
                        print(f"SKIP  {fn}  (no system selected)")
                        continue
                else:
                    continue
            else:
                if ext in ambiguous:
                    sysf = pick_system(fn, systems_pick, device_name) if not dry else "?"
                if not sysf:
                    print(f"SKIP  {fn}  (unknown extension .{ext})")
                    continue
        else:
            found_any = True
        plan.append((p, sysf, clean_name(fn), []))
    return plan, found_any


def build_plan(input_args, ext_map, ambiguous, systems_pick, device_name, dry, tmp_root):
    raw_files = []
    for a in input_args:
        if os.path.isdir(a):
            for root, dirs, fns in os.walk(a):
                dirs[:] = sorted(d for d in dirs if d != "__MACOSX")
                for fn in sorted(fns):
                    raw_files.append(os.path.join(root, fn))
        elif os.path.isfile(a):
            raw_files.append(a)
        else:
            print(f"SKIP  {a}  (file not found)")

    plan = []
    loose_files = []
    zip_idx = 0

    for p in raw_files:
        fn = os.path.basename(p)
        ext = os.path.splitext(fn)[1].lstrip(".").lower()
        if ext == "zip":
            zip_dir = os.path.join(tmp_root, f"zip_{zip_idx}")
            zip_idx += 1
            try:
                extracted = safe_extract_zip(p, zip_dir)
            except (zipfile.BadZipFile, OSError) as exc:
                print(f"SKIP  {fn}  (invalid zip: {exc})")
                continue
            zip_plan, found_any = plan_from_paths(
                extracted, ext_map, ambiguous, systems_pick, device_name, dry, is_zip_contents=True
            )
            if zip_plan:
                print(f"UNZIP {fn}  ->  {len(zip_plan)} ROM(s)")
                plan.extend(zip_plan)
            elif not found_any:
                # No recognized console ROMs inside (e.g., Arcade / FBNeo / NeoGeo) -> keep zip intact
                sysf = pick_system(fn, systems_pick, device_name) if not dry else "?"
                if sysf:
                    plan.append((p, sysf, clean_name(fn), []))
                else:
                    print(f"SKIP  {fn}  (no system selected)")
        else:
            loose_files.append(p)

    if loose_files:
        loose_plan, _ = plan_from_paths(
            loose_files, ext_map, ambiguous, systems_pick, device_name, dry, is_zip_contents=False
        )
        plan.extend(loose_plan)
    return plan


def send_single_file(session, local_path, dest_path, display_name):
    size = os.path.getsize(local_path)
    print(f"SEND  {display_name}  ({size / 1048576:.1f} MB) ...", flush=True)
    with open(local_path, "rb") as fh:
        res = session.run(f"cat > {q(dest_path)}", stdin=fh)
    if res.returncode != 0:
        err = (res.stderr or "").strip()
        print(f"  FAILED upload ({err or 'ssh error'})")
        return False
    got = session.run(f"wc -c < {q(dest_path)}").stdout.strip()
    if got != str(size):
        print(f"  FAILED size check (device has {got}, expected {size})")
        return False
    print("  OK")
    return True


def fetch_libretro_boxart(sysf, stem):
    systems = LIBRETRO_SYSTEMS.get(sysf.upper(), [])
    if not systems:
        return None
    sanitized = re.sub(r'[&*/:`<>?\\|]', "_", stem)
    enc_game = urllib.parse.quote(sanitized + ".png", safe="")
    for lib_sys in systems:
        enc_sys = urllib.parse.quote(lib_sys, safe="")
        url = f"https://thumbnails.libretro.com/{enc_sys}/Named_Boxarts/{enc_game}"
        req = urllib.request.Request(url, headers={"User-Agent": "SendToRetroHandheld/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status == 200:
                    data = resp.read()
                    if data.startswith(b"\x89PNG"):
                        return data
        except (urllib.error.URLError, OSError):
            continue
    return None


def post_process_onion(session, done):
    for s in sorted({s for s, _ in done}):
        print(f"ART   scraping {s} ...", flush=True)
        for s2, n in done:
            if s2 != s:
                continue
            stem = os.path.splitext(n)[0]
            cmd = (
                f"sh /mnt/SDCARD/.tmp_update/script/scraper/scrap_retroarch.sh {s} {q(stem)}; "
                f"[ -f {q(ROMS + '/' + s + '/Imgs/' + stem + '.png')} ] || "
                f"sh /mnt/SDCARD/.tmp_update/script/scraper/scrap_launchbox.sh {s} {q(stem)}"
            )
            out = session.run(cmd).stdout
            out = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", out)
            got = "Scraped" in out or "already" in out
            print(f"  {'art OK ' if got else 'no art found'}  {stem}")
    session.run(
        "sh /mnt/SDCARD/.tmp_update/script/miyoogamelist_gen.sh; "
        "sed -i 's/<name>Pokemon Ultra Violet LSA<\\/name>/<name>Pokemon Ultra Violet<\\/name>/' "
        "/mnt/SDCARD/Roms/GBA/miyoogamelist.xml 2>/dev/null; "
        "find /mnt/SDCARD/Roms -name '*_cache*.db' -delete; sync"
    )
    print("Done. Game lists refreshed - re-enter the console menu on the Miyoo to see new games.")


def post_process_spruce(session, done):
    for s in sorted({s for s, _ in done}):
        print(f"ART   scraping {s} ...", flush=True)
        imgs_dir = f"{ROMS}/{s}/Imgs"
        created_dir = False
        for s2, n in done:
            if s2 != s:
                continue
            stem = os.path.splitext(n)[0]
            img_dest = f"{imgs_dir}/{stem}.png"
            if session.run(f"[ -f {q(img_dest)} ]").returncode == 0:
                print(f"  art OK   {stem} (already exists)")
                continue
            png = fetch_libretro_boxart(s, stem)
            if not png:
                print(f"  no art found  {stem}")
                continue
            if not created_dir:
                session.run(f"mkdir -p {q(imgs_dir)}")
                created_dir = True
            res = session.run(f"cat > {q(img_dest)}", input_bytes=png)
            if res.returncode == 0:
                print(f"  art OK   {stem}")
            else:
                print(f"  no art found  {stem} (upload failed)")
    session.run("find /mnt/SDCARD/Roms -name '*_cache*.db' -delete; sync")
    print("Done. Cache cleared - re-enter the console menu (or Refresh ROMs) on the TrimUI to see new games.")


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Send ROMs or ZIP archives to a Miyoo (OnionOS) or TrimUI (SpruceOS) handheld."
    )
    parser.add_argument("--device", "-d", help="Device profile name from config.json (e.g. Miyoo, TrimUI)")
    parser.add_argument("--ip", help="Override target IP address for this run (saved if verified)")
    parser.add_argument("--dry-run", action="store_true", help="Show planned transfers without connecting")
    parser.add_argument("files", nargs="*", help="ROM files, .zip archives, or folders to send")
    return parser.parse_args(argv)


def main():
    args = parse_args(sys.argv[1:])
    cfg = load_config()
    device_name, dev = select_device(cfg, args.device)
    os_name, ext_map, ambiguous, systems_pick = get_os_profile(dev)

    if not args.files:
        print(f"No files provided for {device_name} ({os_name}).")
        return

    with tempfile.TemporaryDirectory(prefix="handheld_send_") as tmp_root:
        plan = build_plan(
            args.files, ext_map, ambiguous, systems_pick, device_name, args.dry_run, tmp_root
        )
        for p, s, n, companions in plan:
            print(f"PLAN  [{device_name}] {os.path.basename(p)}  ->  Roms/{s}/{n}")
            for _, comp_name in companions:
                print(f"      + {comp_name}  ->  Roms/{s}/{comp_name}")
        if args.dry_run or not plan:
            return

        session = SSHSession(dev, dev.get("host", ""))
        try:
            host = resolve_host(cfg, device_name, dev, session, cli_ip=args.ip)
            if not host:
                print(f"Cancelled - could not connect to {device_name}.")
                return
            session.host = host

            done = []
            for p, s, n, companions in plan:
                if os_name == "spruce":
                    check_cmd = f"[ -d {q(EMU + '/' + s)} ] || [ -d {q(ROMS + '/' + s)} ]"
                else:
                    check_cmd = f"[ -d {q(EMU + '/' + s)} ]"
                if session.run(check_cmd).returncode != 0:
                    print(f"SKIP  {n}: emulator '{s}' not installed on {device_name}")
                    continue
                session.run(f"mkdir -p {q(ROMS + '/' + s)}")

                companions_ok = True
                for comp_path, comp_name in companions:
                    if not send_single_file(session, comp_path, f"{ROMS}/{s}/{comp_name}", comp_name):
                        companions_ok = False
                        break
                if not companions_ok:
                    continue

                if send_single_file(session, p, f"{ROMS}/{s}/{n}", n):
                    done.append((s, n))

            if done:
                if os_name == "spruce":
                    post_process_spruce(session, done)
                else:
                    post_process_onion(session, done)
        finally:
            session.cleanup()


if __name__ == "__main__":
    try:
        main()
    finally:
        if "--dry-run" not in sys.argv:
            try:
                input("\nPress Enter to close...")
            except EOFError:
                pass
