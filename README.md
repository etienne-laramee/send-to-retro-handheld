# Send to Retro Handheld

Right-click any ROM file, BIOS file, `.zip` archive, or folder on Windows (`Send to -> Miyoo` / `Send to -> TrimUI` / `Send to -> Bazzite`) to automatically extract, sort by console, dispatch BIOS files, clean ROM filenames, upload over Wi-Fi/SSH, scrape box art, and refresh game lists.

Supports **Miyoo Mini Plus (OnionOS)**, **TrimUI Smart Pro S (SpruceOS)**, **Bazzite (RetroDECK / EmuDeck)**, and **Batocera** out of the box, with zero external Python dependencies (stdlib only).

## Features

- **Windows Right-Click Integration**: `install.ps1` generates a `Send to` shortcut for every device configured in `config.json`.
- **Automatic IP Discovery & Persistence**:
  1. Tries the device's last-known IP/hostname from `config.json` (and mDNS `.local` hints for Batocera/Bazzite).
  2. If unreachable (e.g. DHCP lease changed), scans your local `/24` subnet(s) in parallel for SSH and verifies the device OS so devices never get mixed up.
  3. If the scan finds nothing, prompts for the IP/hostname in a pre-filled popup dialog (with retry loop and console fallback).
  4. Automatically saves the working IP/hostname back into `config.json`.
- **Automatic BIOS Dispatching**:
  - Detects standard BIOS files by filename, regex family (e.g. PS2 `scph#####`/`ps2-*`, Atari ST `tos*.img`, Amiga Kickstarts), or verified MD5 hash (even if renamed).
  - Keeps zipped BIOS archives (`neogeo.zip`, `naomi.zip`, `awbios.zip`, etc.) intact while unpacking multi-BIOS `.zip` packs (and mixed ROM + BIOS packs).
  - Routes each BIOS to its OS-specific folder and subfolder (e.g. `/userdata/bios/dc/dc_boot.bin`, `/userdata/bios/ps2/...`, `/userdata/bios/GC/USA/IPL.bin`, `/mnt/SDCARD/BIOS/...`), preserving exact case-sensitive filenames and skipping ROM box-art scraping.
- **ROM, ZIP & 7z Handling**:
  - Automatically extracts `.zip` and `.7z` archives into a temporary folder (leaving your original archive untouched; `.7z` uses `7z` or Windows' built-in `tar`), searching subfolders and ignoring junk files (`.txt`, `.nfo`, `__MACOSX`).
  - Keeps PlayStation `.cue` files paired with their referenced `.bin` tracks intact.
  - Leaves Arcade / FBNeo / NeoGeo `.zip` ROMsets unextracted and prompts for the target system folder.
  - Cleans ROM filenames (`(U)` → `(USA)`, strips `[!]`/`[b1]` tags).
- **Box Art & Cache Refresh**:
  - **OnionOS**: runs OnionOS's on-device RetroArch/LaunchBox scraper, regenerates `miyoogamelist.xml`, clears `*_cache*.db`, and syncs.
  - **SpruceOS**: fetches missing box art from Libretro Thumbnails and uploads to `Roms/<SYS>/Imgs/`, then clears `*_cache*.db` and syncs.

## Setup (Windows)

1. Make sure **Python 3** and Windows **OpenSSH Client** (`ssh`) are installed.
2. Enable Wi-Fi and SSH on your handheld(s):
   - **OnionOS (Miyoo)**: `Apps -> Tweaks -> Network -> SSH` (default: `onion` / `onion`)
   - **SpruceOS (TrimUI)**: enable SSH in Spruce network settings (default: `spruce` / `happygaming`)
3. Run the installer script to create `config.json` (from `config.example.json`) and add the `Send to` shortcuts:
   ```powershell
   .\install.ps1
   ```
4. Right-click any ROM, `.zip`, or folder → **Send to** → **Miyoo** or **TrimUI**.

## CLI Usage

```powershell
python miyoo_send.py --device Miyoo "C:\Downloads\Pokemon Emerald (U) [!].zip"
python miyoo_send.py --device TrimUI --ip 192.168.0.42 "C:\Downloads\Super Mario 64.zip"
python miyoo_send.py --device TrimUI --dry-run "C:\Downloads\roms\"
```

## Adding Another Device

Add a new entry under `"devices"` in `config.json` (with `"os": "onion"`, `"spruce"`, `"batocera"`, or `"bazzite"`; optional `"roms_dir"` / `"bios_dir"` overrides are also supported) and re-run `.\install.ps1`.
