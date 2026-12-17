"""Send ROMs, BIOS files, or ZIP archives to retro gaming devices:
Miyoo Mini Plus (OnionOS), TrimUI Smart Pro S (SpruceOS), Batocera, and Bazzite (EmuDeck).

Usage: miyoo_send.py [--device NAME] [--ip ADDR] [--dry-run] file [file ...]
Config: config.json next to this script."""
import argparse
import concurrent.futures
import hashlib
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

# Shared single-file ROM extension -> uppercase handheld folder name (OnionOS / SpruceOS)
HANDHELD_BASE_EXT = {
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

# Lowercase EmulationStation ROM extension -> folder name (Batocera / EmuDeck)
ES_BASE_EXT = {
    "nes": "nes", "unf": "nes", "unif": "nes", "fds": "fds",
    "sfc": "snes", "smc": "snes", "fig": "snes", "swc": "snes",
    "gb": "gb", "gbc": "gbc", "gba": "gba",
    "md": "megadrive", "gen": "megadrive", "smd": "megadrive",
    "sms": "mastersystem", "gg": "gamegear", "32x": "sega32x",
    "pce": "pcengine", "ngp": "ngp", "ngc": "ngpc", "ws": "wswan", "wsc": "wswanc",
    "vb": "virtualboy", "a26": "atari2600", "a78": "atari7800", "lnx": "lynx",
    "p8": "pico8", "dosz": "dos", "nds": "nds", "min": "pokemini",
    "z64": "n64", "n64": "n64", "v64": "n64",
    "cso": "psp", "cdi": "dreamcast", "gdi": "dreamcast",
    "rvz": "gamecube", "gcz": "gamecube", "gcm": "gamecube",
    "wbfs": "wii", "wad": "wii", "ciso": "wii", "wia": "wii",
    "3ds": "3ds", "cci": "3ds", "cia": "3ds",
    "nsp": "switch", "xci": "switch",
    "cue": "psx", "pbp": "psx",
}

OS_PROFILES = {
    "onion": {
        "roms_root": "/mnt/SDCARD/Roms",
        "bios_root": "/mnt/SDCARD/BIOS",
        "emu_root": "/mnt/SDCARD/Emu",
        "ext_map": {**HANDHELD_BASE_EXT, "chd": "PS"},
        "ambiguous": {"zip", "7z", "iso", "bin", "img"},
        "systems_pick": [
            "SFC", "FC", "GB", "GBC", "GBA", "MD", "MS", "GG", "PCE",
            "NGP", "WS", "ATARI", "ARCADE", "FBNEO", "NEOGEO", "PS", "DOS",
        ],
        "uppercase_system": True,
    },
    "spruce": {
        "roms_root": "/mnt/SDCARD/Roms",
        "bios_root": "/mnt/SDCARD/BIOS",
        "emu_root": "/mnt/SDCARD/Emu",
        "ext_map": {
            **HANDHELD_BASE_EXT,
            "z64": "N64", "n64": "N64", "v64": "N64",
            "cso": "PSP", "cdi": "DC", "gdi": "DC",
        },
        "ambiguous": {"zip", "7z", "iso", "bin", "img", "chd"},
        "systems_pick": [
            "SFC", "FC", "GB", "GBC", "GBA", "MD", "MS", "GG", "PCE",
            "NGP", "WS", "ATARI", "ARCADE", "FBNEO", "NEOGEO", "PS",
            "N64", "PSP", "DC", "SATURN", "SEGACD", "NDS", "DOS",
        ],
        "uppercase_system": True,
    },
    "batocera": {
        "roms_root": "/userdata/roms",
        "bios_root": "/userdata/bios",
        "emu_root": None,
        "ext_map": dict(ES_BASE_EXT),
        "ambiguous": {"zip", "7z", "iso", "bin", "img", "chd", "cso"},
        "systems_pick": [
            "snes", "nes", "gb", "gbc", "gba", "nds", "n64", "gamecube", "wii",
            "megadrive", "mastersystem", "gamegear", "segacd", "saturn", "dreamcast",
            "psx", "ps2", "psp", "pcengine", "neogeo", "arcade", "fbneo", "3do", "dos",
        ],
        "uppercase_system": False,
    },
    "bazzite": {
        "roms_root": "~/retrodeck/roms",
        "bios_root": "~/retrodeck/bios",
        "media_root": "~/retrodeck/ES-DE/downloaded_media",
        "emu_root": None,
        "ext_map": {**ES_BASE_EXT, "rvz": "gc", "gcz": "gc", "gcm": "gc"},
        "ambiguous": {"zip", "7z", "iso", "bin", "img", "chd"},
        "systems_pick": [
            "snes", "nes", "gb", "gbc", "gba", "nds", "3ds", "n64", "gc", "wii", "switch",
            "megadrive", "mastersystem", "gamegear", "segacd", "saturn", "dreamcast",
            "psx", "ps2", "psp", "pcengine", "neogeo", "arcade", "fbneo", "3do", "dos",
        ],
        "uppercase_system": False,
    },
    "emudeck": {
        "roms_root": "~/Emulation/roms",
        "bios_root": "~/Emulation/bios",
        "media_root": None,
        "emu_root": None,
        "ext_map": {**ES_BASE_EXT, "rvz": "gc", "gcz": "gc", "gcm": "gc"},
        "ambiguous": {"zip", "7z", "iso", "bin", "img", "chd"},
        "systems_pick": [
            "snes", "nes", "gb", "gbc", "gba", "nds", "3ds", "n64", "gc", "wii", "switch",
            "megadrive", "mastersystem", "gamegear", "segacd", "saturn", "dreamcast",
            "psx", "ps2", "psp", "pcengine", "neogeo", "arcade", "fbneo", "3do", "dos",
        ],
        "uppercase_system": False,
    },
    "romm": {
        "roms_root": "~/romm/library/roms",
        "bios_root": "~/romm/library/bios",
        "media_root": None,
        "emu_root": None,
        "ext_map": {**ES_BASE_EXT, "rvz": "gc", "gcz": "gc", "gcm": "gc"},
        "ambiguous": {"zip", "7z", "iso", "bin", "img", "chd"},
        "systems_pick": [
            "snes", "nes", "gb", "gbc", "gba", "nds", "3ds", "n64", "gc", "wii", "switch",
            "megadrive", "mastersystem", "gamegear", "segacd", "saturn", "dreamcast",
            "psx", "ps2", "psp", "pcengine", "neogeo", "arcade", "fbneo", "3do", "dos",
        ],
        "uppercase_system": False,
    },
}
OS_PROFILES["retrodeck"] = OS_PROFILES["bazzite"]

# Disc formats that cannot run zipped even when system is ambiguous on multi-disc devices
EXTRACTABLE_DISC_EXT = {"chd", "iso"}

# ---------------------------------------------------------------------------
# BIOS detection & per-OS folder dispatching
# ---------------------------------------------------------------------------
# Max file size to hash for MD5 BIOS fallback (16 MiB covers PS2 4 MiB + GC + NDS/DSi BIOSes)
BIOS_MD5_MAX_BYTES = 16 * 1024 * 1024

# Per-category BIOS subfolder under bios_root for each OS family.
# Empty string "" means directly inside bios_root.
BIOS_CATEGORY_SUBDIR = {
    "flat":     {"onion": "",      "spruce": "",       "batocera": "",         "bazzite": "",          "romm": ""},
    "ps1":      {"onion": "",      "spruce": "",       "batocera": "",         "bazzite": "",          "romm": "psx"},
    "ps2":      {"onion": "",      "spruce": "",       "batocera": "ps2",      "bazzite": "",          "romm": "ps2"},
    "dc":       {"onion": "",      "spruce": "dc",     "batocera": "dc",       "bazzite": "dc",        "romm": "dreamcast"},
    "neocd":    {"onion": "neocd", "spruce": "neocd",  "batocera": "neocd",    "bazzite": "neocd",     "romm": "neocd"},
    "amiga":    {"onion": "",      "spruce": "",       "batocera": "amiga",    "bazzite": "",          "romm": "amiga"},
    "fbneo":    {"onion": "",      "spruce": "",       "batocera": "fbneo",    "bazzite": "",          "romm": "fbneo"},
    "keropi":   {"onion": "keropi","spruce": "keropi", "batocera": "keropi",   "bazzite": "keropi",    "romm": "x68000"},
    "gc_usa":   {"onion": "",      "spruce": "",       "batocera": "GC/USA",   "bazzite": "GC/USA",    "romm": "gc"},
    "gc_eur":   {"onion": "",      "spruce": "",       "batocera": "GC/EUR",   "bazzite": "GC/EUR",    "romm": "gc"},
    "gc_jap":   {"onion": "",      "spruce": "",       "batocera": "GC/JAP",   "bazzite": "GC/JAP",    "romm": "gc"},
    "switch_k": {"onion": "",      "spruce": "",       "batocera": "switch",   "bazzite": "yuzu/keys", "romm": "switch"},
}

ROMM_FLAT_BIOS_PLATFORM = {
    "gb_bios.bin": "gb", "gbc_bios.bin": "gbc", "gba_bios.bin": "gba",
    "sgb_boot.bin": "snes", "sgb2_boot.bin": "snes", "sgb1.sfc": "snes", "sgb2.sfc": "snes",
    "bios7.bin": "nds", "bios9.bin": "nds", "firmware.bin": "nds",
    "dsi_bios7.bin": "nds", "dsi_bios9.bin": "nds", "dsi_firmware.bin": "nds", "dsi_nand.bin": "nds",
    "disksys.rom": "fds", "bios.min": "pokemini",
    "syscard1.pce": "pcengine", "syscard2.pce": "pcengine", "syscard3.pce": "pcengine", "gexpress.pce": "pcengine",
    "bios_cd_u.bin": "segacd", "bios_cd_e.bin": "segacd", "bios_cd_j.bin": "segacd",
    "us_scd1_9210.bin": "segacd", "eu_mcd1_9210.bin": "segacd", "jp_mcd1_9112.bin": "segacd",
    "bios_u.sms": "mastersystem", "bios_e.sms": "mastersystem", "bios_j.sms": "mastersystem",
    "bios.gg": "gamegear",
    "sega_101.bin": "saturn", "mpr-17933.bin": "saturn", "mpr-18811-mx.ic1": "saturn",
    "mpr-19367-mx.ic1": "saturn", "saturn_bios.bin": "saturn",
    "lynxboot.img": "lynx", "neogeo.zip": "neogeo",
}

# Zipped BIOS archives that MUST NOT be extracted when right-clicked
# lowercase filename -> (category, canonical_filename)
ZIPPED_BIOS_FILES = {
    "neogeo.zip":   ("flat",  "neogeo.zip"),
    "naomi.zip":    ("dc",    "naomi.zip"),
    "naomi2.zip":   ("dc",    "naomi2.zip"),
    "awbios.zip":   ("dc",    "awbios.zip"),
    "f355bios.zip": ("dc",    "f355bios.zip"),
    "hod2bios.zip": ("dc",    "hod2bios.zip"),
    "pgm.zip":      ("fbneo", "pgm.zip"),
    "qsound.zip":   ("fbneo", "qsound.zip"),
    "skns.zip":     ("fbneo", "skns.zip"),
    "ym2608.zip":   ("fbneo", "ym2608.zip"),
    "isgsm.zip":    ("fbneo", "isgsm.zip"),
    "decocass.zip": ("fbneo", "decocass.zip"),
}

# Known non-zipped BIOS filenames (lowercase -> (category, canonical_filename))
KNOWN_BIOS_FILES = {
    # PlayStation 1
    "scph1000.bin": ("ps1", "scph1000.bin"),
    "scph1001.bin": ("ps1", "scph1001.bin"),
    "scph1002.bin": ("ps1", "scph1002.bin"),
    "scph101.bin":  ("ps1", "scph101.bin"),
    "scph5500.bin": ("ps1", "scph5500.bin"),
    "scph5501.bin": ("ps1", "scph5501.bin"),
    "scph5502.bin": ("ps1", "scph5502.bin"),
    "scph7001.bin": ("ps1", "scph7001.bin"),
    "scph7502.bin": ("ps1", "scph7502.bin"),
    "ps1_rom.bin":  ("ps1", "ps1_rom.bin"),
    "psxonpsp660.bin": ("ps1", "psxonpsp660.bin"),
    # PlayStation 2 (explicit common names; regex below also catches scph##### & ps2-*)
    "rom1.bin": ("ps2", "rom1.bin"),
    "rom2.bin": ("ps2", "rom2.bin"),
    "erom.bin": ("ps2", "erom.bin"),
    # Game Boy / GBC / GBA / Super Game Boy
    "gb_bios.bin":  ("flat", "gb_bios.bin"),
    "gbc_bios.bin": ("flat", "gbc_bios.bin"),
    "gba_bios.bin": ("flat", "gba_bios.bin"),
    "sgb_boot.bin": ("flat", "sgb_boot.bin"),
    "sgb2_boot.bin": ("flat", "sgb2_boot.bin"),
    "sgb1.sfc":     ("flat", "SGB1.sfc"),
    "sgb2.sfc":     ("flat", "SGB2.sfc"),
    # Nintendo DS / DSi
    "bios7.bin":        ("flat", "bios7.bin"),
    "bios9.bin":        ("flat", "bios9.bin"),
    "firmware.bin":     ("flat", "firmware.bin"),
    "dsi_bios7.bin":    ("flat", "dsi_bios7.bin"),
    "dsi_bios9.bin":    ("flat", "dsi_bios9.bin"),
    "dsi_firmware.bin": ("flat", "dsi_firmware.bin"),
    "dsi_nand.bin":     ("flat", "dsi_nand.bin"),
    # Famicom Disk System & Sufami & Pokemon Mini
    "disksys.rom": ("flat", "disksys.rom"),
    "stbios.bin":  ("flat", "STBIOS.bin"),
    "bios.min":    ("flat", "bios.min"),
    # PC Engine / TurboGrafx-CD / PC-FX
    "syscard1.pce": ("flat", "syscard1.pce"),
    "syscard2.pce": ("flat", "syscard2.pce"),
    "syscard3.pce": ("flat", "syscard3.pce"),
    "gexpress.pce": ("flat", "gexpress.pce"),
    "pcfx.rom":     ("flat", "pcfx.rom"),
    # Sega CD / Mega CD / Master System / Game Gear
    "bios_cd_u.bin":   ("flat", "bios_CD_U.bin"),
    "bios_cd_e.bin":   ("flat", "bios_CD_E.bin"),
    "bios_cd_j.bin":   ("flat", "bios_CD_J.bin"),
    "us_scd1_9210.bin": ("flat", "us_scd1_9210.bin"),
    "eu_mcd1_9210.bin": ("flat", "eu_mcd1_9210.bin"),
    "jp_mcd1_9112.bin": ("flat", "jp_mcd1_9112.bin"),
    "bios_u.sms":      ("flat", "bios_U.sms"),
    "bios_e.sms":      ("flat", "bios_E.sms"),
    "bios_j.sms":      ("flat", "bios_J.sms"),
    "bios.gg":         ("flat", "bios.gg"),
    # Sega Saturn
    "sega_101.bin":      ("flat", "sega_101.bin"),
    "mpr-17933.bin":     ("flat", "mpr-17933.bin"),
    "mpr-18811-mx.ic1":  ("flat", "mpr-18811-mx.ic1"),
    "mpr-19367-mx.ic1":  ("flat", "mpr-19367-mx.ic1"),
    "saturn_bios.bin":   ("flat", "saturn_bios.bin"),
    # Dreamcast
    "dc_boot.bin":  ("dc", "dc_boot.bin"),
    "dc_flash.bin": ("dc", "dc_flash.bin"),
    # NeoGeo CD
    "neocd_f.rom":    ("neocd", "neocd_f.rom"),
    "neocd_sf.rom":   ("neocd", "neocd_sf.rom"),
    "neocd_t.rom":    ("neocd", "neocd_t.rom"),
    "neocd_st.rom":   ("neocd", "neocd_st.rom"),
    "neocd_z.rom":    ("neocd", "neocd_z.rom"),
    "neocd_sz.rom":   ("neocd", "neocd_sz.rom"),
    "front-sp1.bin":  ("neocd", "front-sp1.bin"),
    "top-sp1.bin":    ("neocd", "top-sp1.bin"),
    "neocd.bin":      ("neocd", "neocd.bin"),
    "uni-bioscd.rom": ("neocd", "uni-bioscd.rom"),
    "000-lo.lo":      ("neocd", "000-lo.lo"),
    # Atari Lynx / 5200 / 7800 / 800 / ST
    "lynxboot.img":     ("flat", "lynxboot.img"),
    "5200.rom":         ("flat", "5200.rom"),
    "7800 bios (u).rom": ("flat", "7800 BIOS (U).rom"),
    "atariosa.rom":     ("flat", "ATARIOSA.ROM"),
    "atariosb.rom":     ("flat", "ATARIOSB.ROM"),
    "atarixl.rom":      ("flat", "ATARIXL.ROM"),
    "ataribas.rom":     ("flat", "ATARIBAS.ROM"),
    "tos.img":          ("flat", "tos.img"),
    # 3DO
    "panafz1.bin":              ("flat", "panafz1.bin"),
    "panafz10.bin":             ("flat", "panafz10.bin"),
    "panafz10-norsa.bin":       ("flat", "panafz10-norsa.bin"),
    "panafz10e-anvil.bin":      ("flat", "panafz10e-anvil.bin"),
    "panafz10e-anvil-norsa.bin": ("flat", "panafz10e-anvil-norsa.bin"),
    "goldstar.bin":             ("flat", "goldstar.bin"),
    "sanyotry.bin":             ("flat", "sanyotry.bin"),
    "3do_arcade_saot.bin":      ("flat", "3do_arcade_saot.bin"),
    # Amiga Kickstarts
    "kick33180.a500":     ("amiga", "kick33180.A500"),
    "kick34005.a500":     ("amiga", "kick34005.A500"),
    "kick37175.a500":     ("amiga", "kick37175.A500"),
    "kick37350.a600":     ("amiga", "kick37350.A600"),
    "kick40063.a600":     ("amiga", "kick40063.A600"),
    "kick39106.a1200":    ("amiga", "kick39106.A1200"),
    "kick40068.a1200":    ("amiga", "kick40068.A1200"),
    "kick40068.a4000":    ("amiga", "kick40068.A4000"),
    "kick40060.cd32":     ("amiga", "kick40060.CD32"),
    "kick40060.cd32.ext": ("amiga", "kick40060.CD32.ext"),
    "kick34005.cdtv":     ("amiga", "kick34005.CDTV"),
    # Classic home consoles / computers
    "colecovision.rom": ("flat", "colecovision.rom"),
    "exec.bin":         ("flat", "exec.bin"),
    "grom.bin":         ("flat", "grom.bin"),
    "o2rom.bin":        ("flat", "o2rom.bin"),
    "c52.bin":          ("flat", "c52.bin"),
    "msx.rom":          ("flat", "MSX.ROM"),
    "msx2.rom":         ("flat", "MSX2.ROM"),
    "msx2ext.rom":      ("flat", "MSX2EXT.ROM"),
    "msx2p.rom":        ("flat", "MSX2P.ROM"),
    "msx2pext.rom":     ("flat", "MSX2PEXT.ROM"),
    "iplrom.dat":       ("keropi", "iplrom.dat"),
    "cgrom.dat":        ("keropi", "cgrom.dat"),
    # Xbox & Switch keys
    "mcpx_1.0.bin":     ("flat", "mcpx_1.0.bin"),
    "complex_4627.bin": ("flat", "Complex_4627.bin"),
    "prod.keys":        ("switch_k", "prod.keys"),
    "title.keys":       ("switch_k", "title.keys"),
}

# Per-OS filename casing overrides (where one OS strictly expects different casing)
BIOS_FILENAME_OVERRIDES = {
    ("onion", "psxonpsp660.bin"): "PSXONPSP660.bin",
    ("spruce", "psxonpsp660.bin"): "PSXONPSP660.bin",
}

# Verified MD5 hashes -> (category, canonical_filename) for renamed BIOS files & regional GameCube IPLs
BIOS_MD5_MAP = {
    # PS1
    "6e3735ff4c7dc899ee98981385f6f3d0": ("ps1", "scph101.bin"),
    "dc2b9bf8da62ec93e868cfd29f0d067d": ("ps1", "scph1001.bin"),
    "8dd7d5296a650fac7319bce665a6a53c": ("ps1", "scph5500.bin"),
    "490f666e1afb15b7362b406ed1cea246": ("ps1", "scph5501.bin"),
    "32736f17079d0b2b7024407c39bd3050": ("ps1", "scph5502.bin"),
    "c53ca5908936d412331790f4426c6c33": ("ps1", "psxonpsp660.bin"),
    # PS2
    "21038400dc633070a78ad53090c53017": ("ps2", "ps2-0230a-20080220.bin"),
    "d5ce2c7d119f563ce04bc04dbc3a323e": ("ps2", "scph39001.bin"),
    "28922c703cc7d2cf856f177f2985b3a9": ("ps2", "scph10000.bin"),
    # GB / GBC / GBA / SGB
    "32fbbd84168d3482956eb3c5051637f5": ("flat", "gb_bios.bin"),
    "dbfce9db9deaa2567f6a84fde55f9680": ("flat", "gbc_bios.bin"),
    "a860e8c0b6d573d191e4ec7db1b1e4f6": ("flat", "gba_bios.bin"),
    "d574d4f9c12f305074798f54c091a8b4": ("flat", "sgb_boot.bin"),
    "e0430bca9925fb9882148fd2dc2418c1": ("flat", "sgb2_boot.bin"),
    "b15ddb15721c657d82c5bab6db982ee9": ("flat", "SGB1.sfc"),
    "8ecd73eb4edf7ed7e81aef1be80031d5": ("flat", "SGB2.sfc"),
    # NDS
    "df692a80a5b1bc90728bc3dfc76cd948": ("flat", "bios7.bin"),
    "a392174eb3e572fed6447e956bde4b25": ("flat", "bios9.bin"),
    # FDS / PCE / Sega CD / Saturn / Dreamcast
    "ca30b50f880eb660a320674ed365ef7a": ("flat", "disksys.rom"),
    "38179df8f4ac870017db21ebcbf53114": ("flat", "syscard3.pce"),
    "854b9150240a198070150e4566ae1290": ("flat", "bios_CD_U.bin"),
    "e66fa1dc5820d254611fdcdba0662372": ("flat", "bios_CD_E.bin"),
    "278a9397d192149e84e820ac621a8edd": ("flat", "bios_CD_J.bin"),
    "85ec9ca47d8f6807718151cbcca8b964": ("flat", "sega_101.bin"),
    "3240872c70984b6cbfda1586cab68dbe": ("flat", "mpr-17933.bin"),
    "af5828fdff51384f99b3c4926be27762": ("flat", "saturn_bios.bin"),
    "e10c53c2f8b90bab96ead2d368858623": ("dc", "dc_boot.bin"),
    # GameCube IPL (EUR vs USA/JAP)
    "db92574caab77a7ec99d4605fd6f2450": ("gc_eur", "IPL.bin"),
    "b17148254a5799684c7d783206504926": ("gc_usa", "IPL.bin"),
    # Lynx / 3DO / Atari 5200 / NeoGeo / Xbox
    "fcd403db69f54290b51035d82f835e7b": ("flat", "lynxboot.img"),
    "f47264dd47fe30f73ab3c010015c155b": ("flat", "panafz1.bin"),
    "51f2f43ae2f3508a14d9f56597e2d3ce": ("flat", "panafz10.bin"),
    "8639fd5e549bd6238cfee79e3e749114": ("flat", "goldstar.bin"),
    "281f20ea4320404ec820fb7ec0693b38": ("flat", "5200.rom"),
    "dffb72f116d36d025068b23970a4f6df": ("flat", "neogeo.zip"),
    "eb4099aeb42ef089cfe94f8fe95e51f6": ("dc", "naomi.zip"),
    "85254fbe320ca82a768ec2c26bb08def": ("dc", "awbios.zip"),
    "d49c52a4102f6df7bcf8d0617ac475ed": ("flat", "mcpx_1.0.bin"),
    "39cee882148a87f93cb440b99dde3ceb": ("flat", "Complex_4627.bin"),
}

# System folder -> candidate Libretro Thumbnails repo folder names (for PC-side box art scraping)
LIBRETRO_SYSTEMS = {
    "FC": ["Nintendo - Nintendo Entertainment System", "Nintendo - Family Computer Disk System"],
    "NES": ["Nintendo - Nintendo Entertainment System"],
    "FDS": ["Nintendo - Family Computer Disk System"],
    "SFC": ["Nintendo - Super Nintendo Entertainment System"],
    "SNES": ["Nintendo - Super Nintendo Entertainment System"],
    "GB": ["Nintendo - Game Boy"],
    "GBC": ["Nintendo - Game Boy Color"],
    "GBA": ["Nintendo - Game Boy Advance"],
    "NDS": ["Nintendo - Nintendo DS"],
    "3DS": ["Nintendo - Nintendo 3DS"],
    "N64": ["Nintendo - Nintendo 64"],
    "GC": ["Nintendo - GameCube"],
    "GAMECUBE": ["Nintendo - GameCube"],
    "WII": ["Nintendo - Wii"],
    "VB": ["Nintendo - Virtual Boy"],
    "VIRTUALBOY": ["Nintendo - Virtual Boy"],
    "POKE": ["Nintendo - Pokemon Mini"],
    "POKEMINI": ["Nintendo - Pokemon Mini"],
    "MD": ["Sega - Mega Drive - Genesis"],
    "MEGADRIVE": ["Sega - Mega Drive - Genesis"],
    "MS": ["Sega - Master System - Mark III"],
    "MASTERSYSTEM": ["Sega - Master System - Mark III"],
    "GG": ["Sega - Game Gear"],
    "GAMEGEAR": ["Sega - Game Gear"],
    "THIRTYTWOX": ["Sega - 32X"],
    "32X": ["Sega - 32X"],
    "SEGA32X": ["Sega - 32X"],
    "SEGACD": ["Sega - Mega-CD - Sega CD"],
    "SATURN": ["Sega - Saturn"],
    "DC": ["Sega - Dreamcast"],
    "DREAMCAST": ["Sega - Dreamcast"],
    "PS": ["Sony - PlayStation"],
    "PSX": ["Sony - PlayStation"],
    "PS2": ["Sony - PlayStation 2"],
    "PSP": ["Sony - PlayStation Portable"],
    "PCE": ["NEC - PC Engine - TurboGrafx 16"],
    "PCENGINE": ["NEC - PC Engine - TurboGrafx 16"],
    "PCECD": ["NEC - PC Engine CD - TurboGrafx-CD"],
    "NGP": ["SNK - Neo Geo Pocket Color", "SNK - Neo Geo Pocket"],
    "NGPC": ["SNK - Neo Geo Pocket Color"],
    "NEOGEO": ["SNK - Neo Geo"],
    "WS": ["Bandai - WonderSwan Color", "Bandai - WonderSwan"],
    "WSWAN": ["Bandai - WonderSwan"],
    "WSC": ["Bandai - WonderSwan Color"],
    "WSWANC": ["Bandai - WonderSwan Color"],
    "ATARI": ["Atari - 2600"],
    "ATARI2600": ["Atari - 2600"],
    "SEVENTYEIGHTHUNDRED": ["Atari - 7800"],
    "ATARI7800": ["Atari - 7800"],
    "LYNX": ["Atari - Lynx"],
    "3DO": ["The 3DO Company - 3DO"],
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
    canonical_os = "bazzite" if os_name in ("retrodeck", "emudeck") else os_name
    prof = OS_PROFILES.get(os_name, OS_PROFILES.get(canonical_os, OS_PROFILES["onion"]))
    roms_root = (dev.get("roms_dir") or prof["roms_root"]).rstrip("/")
    bios_root = (dev.get("bios_dir") or prof["bios_root"]).rstrip("/")
    media_root = prof.get("media_root")
    if media_root:
        media_root = media_root.rstrip("/")
    emu_root = prof["emu_root"].rstrip("/") if prof["emu_root"] else None
    return {
        "os": canonical_os,
        "roms_root": roms_root,
        "bios_root": bios_root,
        "media_root": media_root,
        "emu_root": emu_root,
        "ext_map": dict(prof["ext_map"]),
        "ambiguous": set(prof["ambiguous"]),
        "systems_pick": list(prof["systems_pick"]),
        "uppercase_system": prof["uppercase_system"],
    }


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
        self.password = str(dev.get("password") or "")
        self.askpass_path = None
        self.env = os.environ.copy()
        if self.password:
            self.askpass_path = os.path.join(
                tempfile.gettempdir(), f"handheld_askpass_{os.getpid()}.bat"
            )
            with open(self.askpass_path, "w", encoding="ascii", errors="replace") as fh:
                fh.write("@echo off\r\necho " + _escape_bat_value(self.password) + "\r\n")
            self.env.update(
                SSH_ASKPASS=self.askpass_path,
                SSH_ASKPASS_REQUIRE="force",
                DISPLAY="x:0",
            )

    def cleanup(self):
        if self.askpass_path:
            try:
                if os.path.exists(self.askpass_path):
                    os.remove(self.askpass_path)
            except OSError:
                pass

    def cmd_for(self, host=None, connect_timeout=10):
        target = host or self.host
        os_name = self.dev.get("os", "onion").lower()
        cmd = [
            "ssh",
            "-p", str(self.port),
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=NUL",
            "-o", "LogLevel=ERROR",
            "-o", f"ConnectTimeout={connect_timeout}",
        ]
        if self.password:
            cmd += ["-o", "NumberOfPasswordPrompts=1"]
        else:
            cmd += ["-o", "BatchMode=yes"]
        # Legacy Dropbear algorithms needed for OnionOS / SpruceOS handhelds
        if os_name in ("onion", "spruce"):
            cmd += [
                "-o", "HostKeyAlgorithms=+ssh-rsa,ssh-dss",
                "-o", "PubkeyAcceptedAlgorithms=+ssh-rsa",
                "-o", "MACs=+hmac-sha1,hmac-sha1-96",
                "-o", "KexAlgorithms=+diffie-hellman-group14-sha1,diffie-hellman-group1-sha1",
                "-o", "Ciphers=+aes128-cbc,3des-cbc,aes128-ctr,aes256-ctr",
            ]
        cmd += ["-T", f'{self.dev["user"]}@{target}']
        return cmd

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


def q_path(path):
    """Quote a remote POSIX path, safely expanding a leading ~/ via $HOME."""
    if path == "~":
        return '"$HOME"'
    if path.startswith("~/"):
        return '"$HOME"/' + q(path[2:])
    return q(path)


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
    prof = get_os_profile(session.dev)
    os_name = prof["os"]
    if os_name == "onion":
        probe = "[ -d /mnt/SDCARD/.tmp_update ] && echo ONION_OK"
        token = "ONION_OK"
    elif os_name == "spruce":
        probe = "([ -d /mnt/SDCARD/spruce ] || [ -d /mnt/SDCARD/Roms ]) && [ ! -d /mnt/SDCARD/.tmp_update ] && echo SPRUCE_OK"
        token = "SPRUCE_OK"
    elif os_name == "batocera":
        probe = "[ -d /userdata/roms ] && [ -f /userdata/system/batocera.conf ] && echo BATOCERA_OK"
        token = "BATOCERA_OK"
    elif os_name == "bazzite":
        roms_q = q_path(prof["roms_root"])
        probe = f"([ -d {roms_q} ] || grep -qi bazzite /etc/os-release 2>/dev/null) && echo BAZZITE_OK"
        token = "BAZZITE_OK"
    elif os_name == "romm":
        roms_q = q_path(prof["roms_root"])
        probe = f"[ -d {roms_q} ] && echo ROMM_OK"
        token = "ROMM_OK"
    else:
        roms_q = q_path(prof["roms_root"])
        probe = f"[ -d {roms_q} ] && echo DEVICE_OK"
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

    seen = set()
    ordered = []
    for net in primary_subnets + secondary_subnets:
        if net not in seen:
            seen.add(net)
            ordered.append(net)
    return ordered, own_ips


def scan_for_device(session, device_name, last_host=""):
    # Try mDNS defaults first for Batocera / Bazzite
    os_name = session.dev.get("os", "").lower()
    mdns_hints = []
    if os_name == "batocera":
        mdns_hints = ["batocera.local"]
    elif os_name in ("bazzite", "emudeck"):
        mdns_hints = ["bazzite.local"]
    for hint in mdns_hints:
        if hint != last_host:
            ok, _ = verify_device(session, hint, tcp_timeout=1.0, ssh_timeout=4)
            if ok:
                return hint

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
                print(f"SAVE  updated {device_name} host to {cli_ip} in config.json")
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
                print(f"SAVE  updated {device_name} host to {found} in config.json")
            return found

        print(f"MISS  {device_name} not found on local network.")
        prefill = saved_host
        first_msg = (
            f"Could not find {device_name} on the network.\n"
            f"Make sure network and SSH are enabled, then enter its IP or hostname:"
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
                print(f"SAVE  updated {device_name} host to {entered} in config.json")
            return entered
        print(f"FAIL  {entered}: {err}")
        prefill = entered
        msg = f"Could not reach {device_name} at {entered} ({err}).\nTry another IP or hostname:"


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


NON_ROM_EXTS = {
    ".xml", ".db", ".txt", ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".cfg", ".opt", ".rmp", ".sav", ".srm", ".dsv", ".state", ".auto", ".log", ".bak",
}


def normalize_rom_title(fn):
    """Return a canonical comparison key for duplicate ROM detection.
    Ignores extension, region/revision/language tags, brackets, punctuation,
    and leading/trailing 'The', while preserving multi-disc identifiers."""
    stem = os.path.splitext(os.path.basename(fn))[0]
    # Handle double extensions like .nkit.iso / .nkit.gcz
    if stem.lower().endswith(".nkit"):
        stem = stem[:-5]

    # Preserve disc/disk/side numbers so Disc 1 and Disc 2 never collide
    disc_tokens = re.findall(r"\b(?:disc|disk|side)\s*[0-9a-z]+\b", stem, flags=re.IGNORECASE)
    disc_key = " ".join(re.sub(r"\s+", " ", t.lower()) for t in disc_tokens)

    # Strip parenthesized and bracketed metadata tags
    title = re.sub(r"\([^)]*\)", " ", stem)
    title = re.sub(r"\[[^\]]*\]", " ", title)
    title = title.lower().replace("&", " and ")
    # Normalize "Legend of Zelda, The - ..." and leading "The ..."
    title = re.sub(r",\s*the\b", " ", title)
    title = re.sub(r"^the\s+", "", title.strip())
    title = re.sub(r"[^a-z0-9]+", " ", title).strip()
    title = re.sub(r"\bthe\b", " ", title)
    title = re.sub(r"\s+", " ", title).strip()

    if disc_key:
        return f"{title} | {disc_key}"
    return title


def list_remote_files(session, remote_dir):
    """Return dict mapping exact entry name -> size_bytes for files (and -2 for game subdirs) in remote_dir."""
    cmd = (
        f"if [ -d {q_path(remote_dir)} ]; then "
        f"for f in {q_path(remote_dir)}/*; do "
        f"if [ -f \"$f\" ]; then "
        f"printf '%s\\t%s\\n' \"$(stat -c '%s' \"$f\" 2>/dev/null || echo -1)\" \"${{f##*/}}\"; "
        f"elif [ -d \"$f\" ]; then "
        f"printf '-2\\t%s\\n' \"${{f##*/}}\"; "
        f"fi; done; fi"
    )
    res = session.run(cmd)
    files = {}
    if res.returncode == 0 and res.stdout:
        for line in res.stdout.splitlines():
            if "\t" not in line:
                continue
            sz_str, name = line.split("\t", 1)
            if not name or name.startswith(".") or name in ("Imgs", "images", ".game_config"):
                continue
            try:
                sz = int(sz_str.strip())
            except ValueError:
                sz = -1
            files[name] = sz
    return files


def find_duplicate_on_device(remote_files, remote_name, local_size):
    """Check remote_files ({name: size}) against an incoming ROM.
    Returns tuple:
      ('exact_same', existing_name, existing_size)   -- same filename (case-insensitive) & same size
      ('exact_diff', existing_name, existing_size)   -- same filename (case-insensitive), different size
      ('similar',    existing_name, existing_size)   -- different filename, same normalized game title
      (None,         None,          None)            -- no duplicate found
    """
    target_low = remote_name.lower()
    for name, sz in remote_files.items():
        if name.lower() == target_low:
            if sz >= 0 and sz == local_size:
                return "exact_same", name, sz
            return "exact_diff", name, sz

    target_key = normalize_rom_title(remote_name)
    if not target_key:
        return None, None, None

    for name, sz in remote_files.items():
        ext = os.path.splitext(name)[1].lower()
        if ext in NON_ROM_EXTS:
            continue
        if normalize_rom_title(name) == target_key:
            return "similar", name, sz
    return None, None, None


def prompt_duplicate_action(device_name, incoming_name, incoming_size, existing_name, existing_size, kind):
    """Ask user how to handle a duplicate ROM. Returns 'skip', 'replace', or 'keep_both'."""
    in_mb = f"{incoming_size / 1048576:.2f} MB"
    ex_mb = f"{existing_size / 1048576:.2f} MB" if existing_size >= 0 else "unknown size"
    if kind == "exact_diff":
        heading = f"'{incoming_name}' already exists on {device_name} with a different size."
        allow_keep_both = False
    else:
        heading = f"A version of this game already exists on {device_name}."
        allow_keep_both = True

    detail = (
        f"{heading}\n\n"
        f"On {device_name}:\n  {existing_name}  ({ex_mb})\n\n"
        f"Incoming file:\n  {incoming_name}  ({in_mb})\n\n"
        f"What would you like to do?"
    )

    try:
        import tkinter as tk
        choice = {"val": "skip"}
        root = tk.Tk()
        root.title(f"Duplicate on {device_name}")
        root.attributes("-topmost", True)
        root.resizable(False, False)

        frm = tk.Frame(root, padx=16, pady=14)
        frm.pack()
        tk.Label(frm, text=detail, justify="left", anchor="w", wraplength=460).pack(anchor="w")

        btns = tk.Frame(frm, pady=12)
        btns.pack(anchor="e")

        def choose(val):
            choice["val"] = val
            root.destroy()

        b_skip = tk.Button(btns, text="Skip (Recommended)", width=18, command=lambda: choose("skip"))
        b_skip.pack(side="left", padx=4)
        tk.Button(btns, text="Replace existing", width=15, command=lambda: choose("replace")).pack(side="left", padx=4)
        if allow_keep_both:
            tk.Button(btns, text="Keep both", width=11, command=lambda: choose("keep_both")).pack(side="left", padx=4)

        root.protocol("WM_DELETE_WINDOW", lambda: choose("skip"))
        root.bind("<Escape>", lambda e: choose("skip"))
        b_skip.focus_set()
        root.update_idletasks()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = root.winfo_width(), root.winfo_height()
        root.geometry(f"+{(sw - w) // 2}+{(sh - h) // 2}")
        root.mainloop()
        return choice["val"]
    except Exception:
        opts = "[S]kip / [R]eplace / [K]eep both" if allow_keep_both else "[S]kip / [R]eplace"
        try:
            ans = input(f"{detail}\n{opts} (default Skip): ").strip().lower()
        except EOFError:
            return "skip"
        if ans.startswith("r"):
            return "replace"
        if allow_keep_both and ans.startswith("k"):
            return "keep_both"
        return "skip"


def _file_md5(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _bios_rel_path(category, canonical_name, os_name):
    canonical_name = BIOS_FILENAME_OVERRIDES.get((os_name, canonical_name.lower()), canonical_name)
    subdir = BIOS_CATEGORY_SUBDIR.get(category, {}).get(os_name, "")
    if os_name == "romm" and not subdir:
        subdir = ROMM_FLAT_BIOS_PLATFORM.get(canonical_name.lower(), "")
    return f"{subdir}/{canonical_name}" if subdir else canonical_name


def detect_zipped_bios(zip_path, os_name):
    """If zip_path is a BIOS archive that must remain zipped (e.g. neogeo.zip, naomi.zip),
    return (rel_dest_path, note); otherwise return None."""
    fn_lower = os.path.basename(zip_path).lower()
    if fn_lower in ZIPPED_BIOS_FILES:
        category, canonical = ZIPPED_BIOS_FILES[fn_lower]
        return _bios_rel_path(category, canonical, os_name), "BIOS archive"
    try:
        if os.path.getsize(zip_path) <= BIOS_MD5_MAX_BYTES:
            digest = _file_md5(zip_path)
            if digest in BIOS_MD5_MAP and BIOS_MD5_MAP[digest][1].lower().endswith(".zip"):
                category, canonical = BIOS_MD5_MAP[digest]
                return _bios_rel_path(category, canonical, os_name), "BIOS archive (MD5)"
    except OSError:
        pass
    return None


def detect_bios(local_path, os_name):
    """Detect if local_path is a BIOS file.
    Returns (rel_dest_path_under_bios_root, note) or None."""
    fn = os.path.basename(local_path)
    fn_lower = fn.lower()
    ext = os.path.splitext(fn_lower)[1]

    # 1. Exact known BIOS filename
    if fn_lower in KNOWN_BIOS_FILES:
        category, canonical = KNOWN_BIOS_FILES[fn_lower]
        return _bios_rel_path(category, canonical, os_name), "BIOS"

    # 2. GameCube IPL.bin (disambiguate region by MD5 or parent folder name)
    if fn_lower == "ipl.bin":
        parent = os.path.basename(os.path.dirname(local_path)).upper()
        region_cat = {"EUR": "gc_eur", "EU": "gc_eur", "JAP": "gc_jap", "JP": "gc_jap", "USA": "gc_usa", "US": "gc_usa"}.get(parent)
        if not region_cat:
            try:
                digest = _file_md5(local_path)
                if digest in BIOS_MD5_MAP:
                    region_cat = BIOS_MD5_MAP[digest][0]
            except OSError:
                pass
        return _bios_rel_path(region_cat or "gc_usa", "IPL.bin", os_name), "BIOS"

    # 3. Pattern-based BIOS families (PS2 scph#####/ps2-*, Atari ST tos*.img, Amiga amiga-os-*.rom)
    if re.match(r"^(scph-?\d{5}|ps2-).*\.(bin|rom|mec|nvm)$", fn_lower):
        return _bios_rel_path("ps2", fn, os_name), "PS2 BIOS"
    if re.match(r"^tos\d{3}[a-z]{0,2}\.img$", fn_lower):
        return _bios_rel_path("flat", fn_lower, os_name), "Atari ST BIOS"
    if re.match(r"^amiga-(os|ext)-.*\.rom$", fn_lower):
        return _bios_rel_path("amiga", fn_lower, os_name), "Amiga BIOS"

    # 4. MD5 fallback for renamed BIOS files (only small files with plausible BIOS extensions)
    if ext in (".bin", ".rom", ".img", ".pce", ".sfc", ".ic1", ".dat", ".min", ".sms", ".gg"):
        try:
            size = os.path.getsize(local_path)
            if 0 < size <= BIOS_MD5_MAX_BYTES:
                digest = _file_md5(local_path)
                if digest in BIOS_MD5_MAP:
                    category, canonical = BIOS_MD5_MAP[digest]
                    return _bios_rel_path(category, canonical, os_name), f"BIOS (MD5 -> {canonical})"
        except OSError:
            pass

    return None


SYSTEM_DISPLAY_NAMES = {
    "fc": "NES", "nes": "NES",
    "sfc": "SNES", "snes": "SNES",
    "gb": "Game Boy", "gbc": "Game Boy Color", "gba": "Game Boy Advance",
    "nds": "Nintendo DS", "3ds": "Nintendo 3DS",
    "n64": "Nintendo 64", "gc": "GameCube", "gamecube": "GameCube",
    "wii": "Wii", "switch": "Switch",
    "md": "Genesis / Mega Drive", "megadrive": "Genesis / Mega Drive",
    "ms": "Master System", "mastersystem": "Master System",
    "gg": "Game Gear", "gamegear": "Game Gear",
    "segacd": "Sega CD", "saturn": "Sega Saturn",
    "dc": "Dreamcast", "dreamcast": "Dreamcast",
    "ps": "PlayStation", "psx": "PlayStation",
    "ps2": "PlayStation 2", "psp": "PSP",
    "pce": "PC Engine", "pcengine": "PC Engine",
    "ngp": "Neo Geo Pocket", "ws": "WonderSwan",
    "atari": "Atari 2600", "3do": "3DO", "dos": "DOS",
    "neogeo": "Neo Geo", "arcade": "Arcade", "fbneo": "FinalBurn Neo",
}


def _guess_default_system(fn, systems_pick):
    low = fn.lower()
    hints = (
        ("wii", ("wii",)),
        ("gamecube", ("gc", "gamecube")),
        ("nkit", ("wii", "gc", "gamecube")),
        ("ps2", ("ps2",)),
        ("psp", ("psp",)),
        ("dreamcast", ("dreamcast", "dc")),
        ("saturn", ("saturn",)),
        ("segacd", ("segacd",)),
        ("ps1", ("psx", "ps")),
        ("psx", ("psx", "ps")),
    )
    by_lower = {s.lower(): s for s in systems_pick}
    for token, targets in hints:
        if token in low:
            for t in targets:
                if t in by_lower:
                    return by_lower[t]
    return systems_pick[0] if systems_pick else ""


def pick_system(fn, systems_pick, device_name="Handheld", uppercase_system=True):
    try:
        import tkinter as tk
        result = {"val": None}
        root = tk.Tk()
        root.title(f"Select System - {device_name}")
        root.attributes("-topmost", True)
        root.resizable(False, False)

        outer = tk.Frame(root, padx=16, pady=14)
        outer.pack(fill="both", expand=True)

        tk.Label(
            outer,
            text=f"Choose emulation system for:\n{fn}",
            justify="left",
            anchor="w",
            wraplength=540,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 10))

        grid_frame = tk.LabelFrame(outer, text="System", padx=10, pady=8)
        grid_frame.pack(fill="both", expand=True)

        selected = tk.StringVar(value=_guess_default_system(fn, systems_pick))

        def confirm(_event=None):
            result["val"] = selected.get()
            root.destroy()

        def cancel(_event=None):
            result["val"] = None
            root.destroy()

        cols = 3 if len(systems_pick) > 12 else 2
        rows = (len(systems_pick) + cols - 1) // cols
        for idx, sys_code in enumerate(systems_pick):
            r = idx % rows
            c = idx // rows
            pretty = SYSTEM_DISPLAY_NAMES.get(sys_code.lower())
            label = f"{pretty} ({sys_code})" if pretty else sys_code
            rb = tk.Radiobutton(
                grid_frame,
                text=label,
                variable=selected,
                value=sys_code,
                anchor="w",
                padx=6,
                pady=2,
            )
            rb.grid(row=r, column=c, sticky="w", padx=(0, 12))
            rb.bind("<Double-Button-1>", confirm)

        btns = tk.Frame(outer, pady=10)
        btns.pack(anchor="e")
        b_ok = tk.Button(btns, text="Select", width=12, command=confirm)
        b_ok.pack(side="left", padx=4)
        tk.Button(btns, text="Skip", width=10, command=cancel).pack(side="left", padx=4)

        root.protocol("WM_DELETE_WINDOW", cancel)
        root.bind("<Return>", confirm)
        root.bind("<Escape>", cancel)
        b_ok.focus_set()

        root.update_idletasks()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = root.winfo_width(), root.winfo_height()
        root.geometry(f"+{(sw - w) // 2}+{(sh - h) // 2}")
        root.mainloop()
        val = (result["val"] or "").strip()
    except Exception:
        try:
            val = input(f"System folder for {fn} ({', '.join(systems_pick)}): ").strip()
        except EOFError:
            return None
    if not val:
        return None
    return val.upper() if uppercase_system else val.lower()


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


def safe_extract_7z(archive_path, dest_dir):
    """Extract a .7z archive using 7z/7za if installed, otherwise Windows/system bsdtar."""
    dest_real = os.path.realpath(dest_dir)
    os.makedirs(dest_real, exist_ok=True)
    sevenzip = shutil.which("7z") or shutil.which("7za")
    tar_bin = shutil.which("tar")
    if sevenzip:
        res = subprocess.run(
            [sevenzip, "x", "-y", f"-o{dest_real}", archive_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "7z extraction failed").strip().splitlines()[-1]
            raise OSError(err)
    elif tar_bin:
        # Check archive listing first to reject path traversal entries
        lst = subprocess.run(
            [tar_bin, "-tf", archive_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
        if lst.returncode != 0:
            err = (lst.stderr or lst.stdout or "invalid 7z archive").strip().splitlines()[-1]
            raise OSError(err)
        for line in lst.stdout.splitlines():
            entry = line.strip()
            if not entry:
                continue
            parts = [p for p in re.split(r"[\\/]+", entry) if p and p != "."]
            if entry.startswith(("/", "\\")) or any(p == ".." for p in parts) or (parts and ":" in parts[0]):
                raise OSError(f"unsafe path in archive: {entry}")
        res = subprocess.run(
            [tar_bin, "-xf", archive_path, "-C", dest_real],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "tar 7z extraction failed").strip().splitlines()[-1]
            raise OSError(err)
    else:
        raise OSError("neither 7z nor tar found on PATH")

    extracted = []
    for root, dirs, fns in os.walk(dest_real):
        dirs[:] = sorted(d for d in dirs if d != "__MACOSX")
        for fn in sorted(fns):
            if fn.lower() in JUNK_NAMES:
                continue
            full = os.path.realpath(os.path.join(root, fn))
            if os.path.commonpath([dest_real, full]) == dest_real:
                extracted.append(full)
    return sorted(extracted)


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


# Cross-OS canonical system aliases so a pick_system() choice in `--device all` mode
# maps cleanly across handheld (uppercase) and ES/RomM (lowercase) devices.
SYSTEM_EQUIV = {
    "fc": "nes", "nes": "nes",
    "sfc": "snes", "snes": "snes",
    "gb": "gb", "gbc": "gbc", "gba": "gba",
    "md": "megadrive", "megadrive": "megadrive", "genesis": "megadrive",
    "ms": "mastersystem", "mastersystem": "mastersystem",
    "gg": "gamegear", "gamegear": "gamegear",
    "pce": "pcengine", "pcengine": "pcengine",
    "ps": "psx", "psx": "psx",
    "ps2": "ps2", "psp": "psp",
    "dc": "dreamcast", "dreamcast": "dreamcast",
    "gc": "gc", "gamecube": "gc",
    "wii": "wii", "n64": "n64", "nds": "nds", "3ds": "3ds", "switch": "switch",
    "saturn": "saturn", "segacd": "segacd", "3do": "3do", "dos": "dos",
    "arcade": "arcade", "fbneo": "fbneo", "neogeo": "neogeo",
}


def pick_system_cached(local_path, fn, systems_pick, device_name, uppercase_sys, system_cache):
    """Pick system folder for an ambiguous ROM, reusing a prior user choice across devices."""
    cache_key = os.path.normcase(os.path.abspath(local_path))
    if system_cache is not None and cache_key in system_cache:
        chosen_canon = system_cache[cache_key]
        if not chosen_canon:
            return None
        for cand in systems_pick:
            if SYSTEM_EQUIV.get(cand.lower(), cand.lower()) == chosen_canon:
                return cand
        # Device does not support this system (e.g. Wii on Miyoo)
        return None

    picked = pick_system(fn, systems_pick, device_name, uppercase_sys)
    if system_cache is not None:
        system_cache[cache_key] = SYSTEM_EQUIV.get(picked.lower(), picked.lower()) if picked else None
    return picked


def plan_from_paths(file_paths, prof, device_name, dry, is_zip_contents=False, system_cache=None):
    """Build transfer plan items: list of dicts with keys:
      kind: 'rom' | 'bios'
      local_path: str
      dest_sub: system folder (for rom) or relative path under bios_root (for bios)
      remote_name: target filename
      companions: list of (local_path, exact_remote_name)
      note: optional string
    Returns (plan, found_any_known)."""
    os_name = prof["os"]
    ext_map = prof["ext_map"]
    ambiguous = prof["ambiguous"]
    systems_pick = prof["systems_pick"]
    uppercase_sys = prof["uppercase_system"]

    plan = []
    claimed = set()
    found_any = False

    # Pass 1: pair .cue files with their referenced .bin/.img tracks first
    cue_files = [p for p in file_paths if os.path.splitext(p)[1].lower() == ".cue"]
    for p in cue_files:
        fn = os.path.basename(p)
        sysf = ext_map.get("cue", "PS" if uppercase_sys else "psx")
        companions = parse_cue_references(p)
        for comp_path, _ in companions:
            claimed.add(os.path.normcase(os.path.abspath(comp_path)))
        claimed.add(os.path.normcase(os.path.abspath(p)))
        found_any = True
        plan.append({
            "kind": "rom",
            "local_path": p,
            "dest_sub": sysf,
            "remote_name": clean_name(fn),
            "companions": companions,
            "note": "",
        })

    # Pass 2: all other unclaimed files (check BIOS before ROM extensions)
    for p in file_paths:
        norm = os.path.normcase(os.path.abspath(p))
        if norm in claimed:
            continue
        fn = os.path.basename(p)
        if fn.lower() in JUNK_NAMES:
            continue

        # Nested zipped BIOS inside a pack (e.g. neogeo.zip inside a BIOS pack zip)
        ext = os.path.splitext(fn)[1].lstrip(".").lower()
        if ext == "zip":
            zb = detect_zipped_bios(p, os_name)
            if zb:
                rel_dest, note = zb
                found_any = True
                plan.append({
                    "kind": "bios",
                    "local_path": p,
                    "dest_sub": rel_dest,
                    "remote_name": os.path.basename(rel_dest),
                    "companions": [],
                    "note": note,
                })
                continue

        bios_hit = detect_bios(p, os_name)
        if bios_hit:
            rel_dest, note = bios_hit
            found_any = True
            plan.append({
                "kind": "bios",
                "local_path": p,
                "dest_sub": rel_dest,
                "remote_name": os.path.basename(rel_dest),
                "companions": [],
                "note": note,
            })
            continue

        sysf = ext_map.get(ext)
        if sysf is None:
            if is_zip_contents:
                # Inside a zip, only extract disc images (.chd/.iso) if ambiguous; ignore .bin/.txt/etc.
                if ext in EXTRACTABLE_DISC_EXT and ext in ambiguous:
                    found_any = True
                    sysf = pick_system_cached(p, fn, systems_pick, device_name, uppercase_sys, system_cache) if not dry else "?"
                    if not sysf:
                        print(f"SKIP  {fn}  (not supported on {device_name})")
                        continue
                else:
                    continue
            else:
                if ext in ambiguous:
                    sysf = pick_system_cached(p, fn, systems_pick, device_name, uppercase_sys, system_cache) if not dry else "?"
                if not sysf:
                    print(f"SKIP  {fn}  (unknown or unsupported on {device_name})")
                    continue
        else:
            found_any = True

        plan.append({
            "kind": "rom",
            "local_path": p,
            "dest_sub": sysf,
            "remote_name": clean_name(fn),
            "companions": [],
            "note": "",
        })
    return plan, found_any


def build_plan(input_args, prof, device_name, dry, tmp_root, extract_cache=None, system_cache=None):
    os_name = prof["os"]
    systems_pick = prof["systems_pick"]
    uppercase_sys = prof["uppercase_system"]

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
        if ext in ("zip", "7z"):
            # Keep zipped BIOS archives (neogeo.zip, naomi.zip, awbios.zip, ...) intact!
            if ext == "zip":
                zb = detect_zipped_bios(p, os_name)
                if zb:
                    rel_dest, note = zb
                    plan.append({
                        "kind": "bios",
                        "local_path": p,
                        "dest_sub": rel_dest,
                        "remote_name": os.path.basename(rel_dest),
                        "companions": [],
                        "note": note,
                    })
                    continue

            arc_key = os.path.normcase(os.path.abspath(p))
            if extract_cache is not None and arc_key in extract_cache:
                extracted = extract_cache[arc_key]
                if extracted is None:
                    continue
            else:
                zip_dir = os.path.join(tmp_root, f"arc_{len(extract_cache) if extract_cache is not None else zip_idx}")
                zip_idx += 1
                try:
                    extracted = safe_extract_zip(p, zip_dir) if ext == "zip" else safe_extract_7z(p, zip_dir)
                except (zipfile.BadZipFile, OSError) as exc:
                    print(f"SKIP  {fn}  (invalid {ext}: {exc})")
                    if extract_cache is not None:
                        extract_cache[arc_key] = None
                    continue
                if extract_cache is not None:
                    extract_cache[arc_key] = extracted
            zip_plan, found_any = plan_from_paths(
                extracted, prof, device_name, dry, is_zip_contents=True, system_cache=system_cache
            )
            if zip_plan:
                rom_n = sum(1 for item in zip_plan if item["kind"] == "rom")
                bios_n = sum(1 for item in zip_plan if item["kind"] == "bios")
                parts = []
                if rom_n:
                    parts.append(f"{rom_n} ROM(s)")
                if bios_n:
                    parts.append(f"{bios_n} BIOS file(s)")
                verb = "UNZIP" if ext == "zip" else "UN7Z "
                print(f"{verb} {fn}  ->  {', '.join(parts)}")
                plan.extend(zip_plan)
            elif not found_any:
                # No recognized console ROMs or BIOSes inside (e.g., Arcade / FBNeo) -> keep archive intact
                sysf = pick_system_cached(p, fn, systems_pick, device_name, uppercase_sys, system_cache) if not dry else "?"
                if sysf:
                    plan.append({
                        "kind": "rom",
                        "local_path": p,
                        "dest_sub": sysf,
                        "remote_name": clean_name(fn),
                        "companions": [],
                        "note": "",
                    })
                else:
                    print(f"SKIP  {fn}  (no system selected)")
        else:
            loose_files.append(p)

    if loose_files:
        loose_plan, _ = plan_from_paths(
            loose_files, prof, device_name, dry, is_zip_contents=False, system_cache=system_cache
        )
        plan.extend(loose_plan)
    return plan


def send_single_file(session, local_path, dest_path, display_name):
    size = os.path.getsize(local_path)
    print(f"SEND  {display_name}  ({size / 1048576:.2f} MB) ...", flush=True)
    with open(local_path, "rb") as fh:
        res = session.run(f"cat > {q_path(dest_path)}", stdin=fh)
    if res.returncode != 0:
        err = (res.stderr or "").strip()
        print(f"  FAILED upload ({err or 'ssh error'})")
        return False
    got = session.run(f"wc -c < {q_path(dest_path)}").stdout.strip()
    if got != str(size):
        print(f"  FAILED size check (device has {got}, expected {size})")
        return False
    print("  OK")
    return True


def _boxart_candidate_stems(stem):
    """Generate ordered candidate thumbnail stems (exact first, then revision/disc/region fallbacks)."""
    cands = [stem]
    # Strip revision/disc tags like (Rev 1), (Rev A), (v1.1), (Disc 1)
    for pat in (
        r"\s*\((?:Rev\s*\w+|v\d+(?:\.\d+)*)\)",
        r"\s*\(Disc\s*\d+\)",
    ):
        for base in list(cands):
            stripped = re.sub(pat, "", base, flags=re.IGNORECASE).strip()
            if stripped and stripped not in cands:
                cands.append(stripped)
    # If (USA, Europe), also try (USA)
    for base in list(cands):
        if "(USA, Europe)" in base:
            alt = base.replace("(USA, Europe)", "(USA)")
            if alt not in cands:
                cands.append(alt)
    # If no parenthesized region tag, try common regions
    if "(" not in stem:
        for reg in ("(USA)", "(USA, Europe)", "(World)", "(Europe)"):
            alt = f"{stem} {reg}"
            if alt not in cands:
                cands.append(alt)
    return cands


def fetch_libretro_boxart(sysf, stem):
    systems = LIBRETRO_SYSTEMS.get(sysf.upper(), [])
    if not systems:
        return None
    stems = _boxart_candidate_stems(stem)
    for cand in stems:
        sanitized = re.sub(r'[&*/:`<>?\\|"]', "_", cand)
        enc_game = urllib.parse.quote(sanitized + ".png", safe="()!'-,.")
        for lib_sys in systems:
            gh_repo = urllib.parse.quote(lib_sys.replace(" ", "_"), safe="-_.")
            cdn_sys = urllib.parse.quote(lib_sys, safe="-_.")
            urls = (
                f"https://raw.githubusercontent.com/libretro-thumbnails/{gh_repo}/master/Named_Boxarts/{enc_game}",
                f"https://thumbnails.libretro.com/{cdn_sys}/Named_Boxarts/{enc_game}",
            )
            for url in urls:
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


def post_process_onion(session, prof, done_roms):
    roms_root = prof["roms_root"]
    for s in sorted({s for s, _ in done_roms}):
        print(f"ART   scraping {s} ...", flush=True)
        imgs_dir = f"{roms_root}/{s}/Imgs"
        created_dir = False
        for s2, n in done_roms:
            if s2 != s:
                continue
            stem = os.path.splitext(n)[0]
            img_dest = f"{imgs_dir}/{stem}.png"
            cmd = (
                f"sh /mnt/SDCARD/.tmp_update/script/scraper/scrap_retroarch.sh {s} {q(stem)}; "
                f"[ -f {q(img_dest)} ] || "
                f"sh /mnt/SDCARD/.tmp_update/script/scraper/scrap_launchbox.sh {s} {q(stem)}"
            )
            out = session.run(cmd).stdout
            out = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", out)
            got = "Scraped" in out or "already" in out
            if not got and session.run(f"[ -f {q(img_dest)} ]").returncode != 0:
                png = fetch_libretro_boxart(s, stem)
                if png:
                    if not created_dir:
                        session.run(f"mkdir -p {q(imgs_dir)}")
                        created_dir = True
                    if session.run(f"cat > {q(img_dest)}", input_bytes=png).returncode == 0:
                        got = True
            print(f"  {'art OK ' if got else 'no art found'}  {stem}")
    session.run(
        "sh /mnt/SDCARD/.tmp_update/script/miyoogamelist_gen.sh; "
        "sed -i 's/<name>Pokemon Ultra Violet LSA<\\/name>/<name>Pokemon Ultra Violet<\\/name>/' "
        "/mnt/SDCARD/Roms/GBA/miyoogamelist.xml 2>/dev/null; "
        "find /mnt/SDCARD/Roms -name '*_cache*.db' -delete; sync"
    )
    print("Done. Game lists refreshed - re-enter the console menu on the Miyoo to see new games.")


def post_process_spruce(session, prof, done_roms):
    roms_root = prof["roms_root"]
    for s in sorted({s for s, _ in done_roms}):
        print(f"ART   scraping {s} ...", flush=True)
        imgs_dir = f"{roms_root}/{s}/Imgs"
        created_dir = False
        for s2, n in done_roms:
            if s2 != s:
                continue
            stem = os.path.splitext(n)[0]
            img_dest = f"{imgs_dir}/{stem}.png"
            if session.run(f"[ -f {q_path(img_dest)} ]").returncode == 0:
                print(f"  art OK   {stem} (already exists)")
                continue
            png = fetch_libretro_boxart(s, stem)
            if not png:
                print(f"  no art found  {stem}")
                continue
            if not created_dir:
                session.run(f"mkdir -p {q_path(imgs_dir)}")
                created_dir = True
            res = session.run(f"cat > {q_path(img_dest)}", input_bytes=png)
            if res.returncode == 0:
                print(f"  art OK   {stem}")
            else:
                print(f"  no art found  {stem} (upload failed)")
    session.run("find /mnt/SDCARD/Roms -name '*_cache*.db' -delete; sync")
    print("Done. Cache cleared - re-enter the console menu (or Refresh ROMs) on the TrimUI to see new games.")


def post_process_batocera(session, prof, done_roms):
    roms_root = prof["roms_root"]
    for s in sorted({s for s, _ in done_roms}):
        print(f"ART   scraping {s} ...", flush=True)
        imgs_dir = f"{roms_root}/{s}/images"
        created_dir = False
        for s2, n in done_roms:
            if s2 != s:
                continue
            stem = os.path.splitext(n)[0]
            img_dest = f"{imgs_dir}/{stem}-image.png"
            if session.run(f"[ -f {q_path(img_dest)} ]").returncode == 0:
                print(f"  art OK   {stem} (already exists)")
                continue
            png = fetch_libretro_boxart(s, stem)
            if not png:
                print(f"  no art found  {stem}")
                continue
            if not created_dir:
                session.run(f"mkdir -p {q_path(imgs_dir)}")
                created_dir = True
            res = session.run(f"cat > {q_path(img_dest)}", input_bytes=png)
            if res.returncode == 0:
                print(f"  art OK   {stem}")
            else:
                print(f"  no art found  {stem} (upload failed)")
    # Trigger EmulationStation gamelist reload if ES web server is listening
    res = session.run("sync; curl -sf http://127.0.0.1:1234/reloadgames >/dev/null 2>&1 && echo RELOADED || true")
    if "RELOADED" in res.stdout:
        print("Done. Batocera EmulationStation game list reloaded automatically.")
    else:
        print("Done. Press Start -> Game Settings -> Update Games Lists on Batocera to see new games.")


def post_process_bazzite(session, prof, done_roms):
    media_root = prof.get("media_root")
    if media_root:
        for s in sorted({s for s, _ in done_roms}):
            print(f"ART   scraping {s} ...", flush=True)
            covers_dir = f"{media_root}/{s}/covers"
            created_dir = False
            for s2, n in done_roms:
                if s2 != s:
                    continue
                stem = os.path.splitext(n)[0]
                img_dest = f"{covers_dir}/{stem}.png"
                if session.run(f"[ -f {q_path(img_dest)} ]").returncode == 0:
                    print(f"  art OK   {stem} (already exists)")
                    continue
                png = fetch_libretro_boxart(s, stem)
                if not png:
                    print(f"  no art found  {stem}")
                    continue
                if not created_dir:
                    session.run(f"mkdir -p {q_path(covers_dir)}")
                    created_dir = True
                res = session.run(f"cat > {q_path(img_dest)}", input_bytes=png)
                if res.returncode == 0:
                    print(f"  art OK   {stem}")
                else:
                    print(f"  no art found  {stem} (upload failed)")
    session.run("sync")
    print("Done. Launch RetroDECK on Bazzite to see new games.")


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Send ROMs, BIOS files, or ZIP archives to retro gaming devices."
    )
    parser.add_argument(
        "--device", "-d",
        help="Device profile name from config.json (e.g. Miyoo, TrimUI, Bazzite, RomM, or 'all')",
    )
    parser.add_argument("--ip", help="Override target IP/hostname for this run (saved if verified)")
    parser.add_argument("--dry-run", action="store_true", help="Show planned transfers without connecting")
    parser.add_argument("--force", action="store_true", help="Overwrite existing files without skipping or prompting")
    parser.add_argument("files", nargs="*", help="ROM files, BIOS files, .zip archives, or folders to send")
    return parser.parse_args(argv)


def send_to_one_device(cfg, device_name, dev, args, tmp_root, extract_cache, system_cache, verified_host=None):
    prof = get_os_profile(dev)
    os_name = prof["os"]
    roms_root = prof["roms_root"]
    bios_root = prof["bios_root"]
    emu_root = prof["emu_root"]

    plan = build_plan(
        args.files, prof, device_name, args.dry_run, tmp_root,
        extract_cache=extract_cache, system_cache=system_cache,
    )
    for item in plan:
        p = item["local_path"]
        note = f"  [{item['note']}]" if item["note"] else ""
        if item["kind"] == "bios":
            print(f"PLAN  [{device_name}] {os.path.basename(p)}  ->  BIOS/{item['dest_sub']}{note}")
        else:
            s = item["dest_sub"]
            n = item["remote_name"]
            print(f"PLAN  [{device_name}] {os.path.basename(p)}  ->  Roms/{s}/{n}{note}")
            for _, comp_name in item["companions"]:
                print(f"      + {comp_name}  ->  Roms/{s}/{comp_name}")
    if args.dry_run:
        return f"{len(plan)} planned"
    if not plan:
        return "nothing to send"

    session = SSHSession(dev, dev.get("host", ""))
    try:
        if verified_host:
            host = verified_host
        else:
            host = resolve_host(cfg, device_name, dev, session, cli_ip=args.ip)
            if not host:
                print(f"Cancelled - could not connect to {device_name}.")
                return "cancelled / unreachable"
        session.host = host

        done_roms = []
        done_bios = []
        skipped = 0
        remote_dir_cache = {}

        def get_remote_dir(rdir):
            if rdir not in remote_dir_cache:
                remote_dir_cache[rdir] = list_remote_files(session, rdir)
            return remote_dir_cache[rdir]

        for item in plan:
            p = item["local_path"]
            if item["kind"] == "bios":
                dest = f"{bios_root}/{item['dest_sub']}"
                dest_dir, dest_file = dest.rsplit("/", 1)
                if not args.force:
                    existing = get_remote_dir(dest_dir)
                    local_sz = os.path.getsize(p)
                    if dest_file in existing and existing[dest_file] == local_sz:
                        print(f"SKIP  BIOS/{item['dest_sub']}  (already installed)")
                        skipped += 1
                        continue
                session.run(f"mkdir -p {q_path(dest_dir)}")
                if send_single_file(session, p, dest, f"BIOS/{item['dest_sub']}"):
                    done_bios.append(item["dest_sub"])
                    get_remote_dir(dest_dir)[dest_file] = os.path.getsize(p)
                continue

            s = item["dest_sub"]
            n = item["remote_name"]
            companions = item["companions"]
            if emu_root:
                if os_name == "spruce":
                    check_cmd = f"[ -d {q_path(emu_root + '/' + s)} ] || [ -d {q_path(roms_root + '/' + s)} ]"
                else:
                    check_cmd = f"[ -d {q_path(emu_root + '/' + s)} ]"
                if session.run(check_cmd).returncode != 0:
                    print(f"SKIP  {n}: emulator '{s}' not installed on {device_name}")
                    skipped += 1
                    continue

            sys_dir = f"{roms_root}/{s}"
            replace_old_name = None
            if not args.force:
                existing = get_remote_dir(sys_dir)
                local_sz = os.path.getsize(p)
                dup_kind, dup_name, dup_sz = find_duplicate_on_device(existing, n, local_sz)
                if dup_kind == "exact_same":
                    print(f"SKIP  {n}  (already on {device_name})")
                    skipped += 1
                    continue
                elif dup_kind in ("exact_diff", "similar"):
                    action = prompt_duplicate_action(device_name, n, local_sz, dup_name, dup_sz, dup_kind)
                    if action == "skip":
                        print(f"SKIP  {n}  (kept existing '{dup_name}')")
                        skipped += 1
                        continue
                    elif action == "replace":
                        replace_old_name = dup_name

            target_dir = f"{sys_dir}/{os.path.splitext(n)[0]}" if (os_name == "romm" and companions) else sys_dir
            session.run(f"mkdir -p {q_path(target_dir)}")

            companions_ok = True
            for comp_path, comp_name in companions:
                if not send_single_file(session, comp_path, f"{target_dir}/{comp_name}", comp_name):
                    companions_ok = False
                    break
            if not companions_ok:
                continue

            if send_single_file(session, p, f"{target_dir}/{n}", n):
                done_roms.append((s, n))
                cached = get_remote_dir(sys_dir)
                if replace_old_name and replace_old_name != n:
                    session.run(f"rm -rf {q_path(sys_dir + '/' + replace_old_name)}")
                    cached.pop(replace_old_name, None)
                    print(f"REPL  removed old copy '{replace_old_name}'")
                cached[os.path.splitext(n)[0] if (os_name == "romm" and companions) else n] = os.path.getsize(p)

        if done_bios:
            session.run("sync")
            print(f"BIOS  installed {len(done_bios)} BIOS file(s) to {bios_root}.")

        if done_roms:
            if os_name == "spruce":
                post_process_spruce(session, prof, done_roms)
            elif os_name == "batocera":
                post_process_batocera(session, prof, done_roms)
            elif os_name == "bazzite":
                post_process_bazzite(session, prof, done_roms)
            elif os_name == "romm":
                session.run("sync")
                print(f"Done. Open RomM (http://{host}:8090) and click Scan to index new games.")
            else:
                post_process_onion(session, prof, done_roms)

        parts = []
        if done_roms:
            parts.append(f"{len(done_roms)} ROM(s)")
        if done_bios:
            parts.append(f"{len(done_bios)} BIOS")
        if skipped:
            parts.append(f"{skipped} skipped")
        return ", ".join(parts) if parts else "nothing sent"
    finally:
        session.cleanup()


def main():
    args = parse_args(sys.argv[1:])
    cfg = load_config()

    if not args.files:
        print(f"No files provided.")
        return

    with tempfile.TemporaryDirectory(prefix="handheld_send_") as tmp_root:
        extract_cache = {}
        system_cache = {}

        if (args.device or "").strip().lower() == "all":
            devices = cfg.get("devices", {})
            if not devices:
                raise SystemExit("No devices configured in config.json.")
            # Order servers/always-on first so interactive system choices (if any) happen against full-system lists
            order = sorted(
                devices.items(),
                key=lambda kv: 0 if kv[1].get("os", "").lower() in ("romm", "bazzite", "retrodeck", "batocera") else 1,
            )
            online_hosts = {}
            summary = []

            if not args.dry_run:
                print("CHECK probing all configured devices ...", flush=True)

                def _probe(item):
                    name, dev = item
                    host = (dev.get("host") or "").strip()
                    if not host:
                        return name, None, "no host configured"
                    sess = SSHSession(dev, host)
                    try:
                        ok, err = verify_device(sess, host, tcp_timeout=1.5, ssh_timeout=5)
                        return name, (host if ok else None), err
                    finally:
                        sess.cleanup()

                with concurrent.futures.ThreadPoolExecutor(max_workers=len(order)) as pool:
                    for name, ok_host, err in pool.map(_probe, order):
                        if ok_host:
                            online_hosts[name] = ok_host
                            print(f"  ONLINE   {name} ({ok_host})")
                        else:
                            print(f"  OFFLINE  {name} ({err}) - skipping")
                if not online_hosts:
                    print("\nNo devices are currently online.")
                    return

            for name, dev in order:
                if not args.dry_run and name not in online_hosts:
                    summary.append((name, "OFFLINE (skipped)"))
                    continue
                print(f"\n=== [{name}] ===", flush=True)
                status = send_to_one_device(
                    cfg, name, dev, args, tmp_root, extract_cache, system_cache,
                    verified_host=online_hosts.get(name),
                )
                summary.append((name, status))

            print("\n=== SUMMARY ===")
            width = max(len(n) for n, _ in summary)
            for name, status in summary:
                print(f"  {name:<{width}} : {status}")
            return

        device_name, dev = select_device(cfg, args.device)
        send_to_one_device(cfg, device_name, dev, args, tmp_root, extract_cache, system_cache)


if __name__ == "__main__":
    try:
        main()
    finally:
        if "--dry-run" not in sys.argv:
            try:
                input("\nPress Enter to close...")
            except EOFError:
                pass
