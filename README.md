# Send to Retro Handheld

Right-click any ROM file, `.zip` archive, or folder on Windows (`Send to -> Miyoo` / `Send to -> TrimUI`) to automatically extract, sort by console, clean filenames, upload over Wi-Fi/SSH, scrape box art, and refresh game lists.

Supports **Miyoo Mini Plus (OnionOS)** and **TrimUI Smart Pro S (SpruceOS)** out of the box, with zero external Python dependencies (stdlib only).

## Features

- **Windows Right-Click Integration**: `install.ps1` generates a `Send to` shortcut for every device configured in `config.json`.
- **Automatic IP Discovery & Persistence**:
  1. Tries the device's last-known IP from `config.json`.
  2. If unreachable (e.g. DHCP lease changed), scans your local `/24` subnet(s) in parallel for SSH and verifies the device OS so Miyoo and TrimUI never get mixed up.
  3. If the scan finds nothing, prompts for the IP in a pre-filled popup dialog (with retry loop and console fallback).
  4. Automatically saves the working IP back into `config.json`.
- **ROM & ZIP Handling**:
  - Automatically extracts `.zip` archives into a temporary folder (leaving your original `.zip` untouched), searching subfolders and ignoring junk files (`.txt`, `.nfo`, `__MACOSX`).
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

Add a new entry under `"devices"` in `config.json` (with `"os": "onion"` or `"spruce"`) and re-run `.\install.ps1`.
