# Pexar 11" 2K (PX-110) — ImmichFrame Setup Plan

This plan is designed to be executed from a **desktop machine with `adb` and a USB-C data cable** (e.g., via Antigravity on the desktop) to onboard the new **Pexar 11" 2K digital photo frame** onto the existing homelab **ImmichFrame** server.

---

## 1. Environment & Target Hardware Context

- **ImmichFrame Server:** `http://192.168.50.247:8080`
  - Hosted on **LXC 108 (`immich`, `192.168.50.247`)** as `immichframe.service` (already active).
  - Config: `/opt/immichframe/Config/Settings.yml` (`ImageFill: true`, `Photo-Frame` album).
  - Reference doc: [`IMMICH_PHOTO_FRAME.md`](./IMMICH_PHOTO_FRAME.md)
- **Target Device:** Pexar 11" 2K Digital Photo Frame (model **PX-110**)
  - **OS:** Customized Android 11 (API 30), `armeabi-v7a`, Frameo-based firmware.
  - **Display:** 2000 × 1200 (~16:10 aspect ratio — matches existing `ImageFill: true` server config).
  - **WebView:** Ships with Android System WebView 83+ (unlike the old Polaroid PDWX-1050C on Android 6.0.1 / Chromium 44, ImmichFrame's **WebView mode** should work on this frame).

---

## 2. Step-by-Step Execution Plan

### Step 1: Connect via ADB
> **Note:** Enabling "ADB Access" in Frameo's Beta Program / Settings does **not** open TCP port `5555` automatically on Android 11. Start with USB-C (or Android 11 Wireless Debugging if exposed in Developer Options).

1. Connect the frame's **rear USB-C port** to the desktop using a **data-capable** USB-C cable.
2. Verify connection:
   ```bash
   adb devices
   ```
   *(Accept any RSA debugging prompt on the frame screen if shown.)*
3. Inspect hardware, OS, WebView version, and root access:
   ```bash
   adb shell getprop ro.product.model
   adb shell getprop ro.build.version.release
   adb shell getprop ro.product.cpu.abi
   adb shell "dumpsys package com.google.android.webview | grep versionName || dumpsys package com.android.webview | grep versionName"
   adb shell "su 0 id"
   ```
4. *(Optional, Recommended)* Enable persistent wireless ADB on port `5555` for future maintenance over Wi-Fi:
   ```bash
   adb tcpip 5555
   adb shell "su 0 setprop persist.adb.tcp.port 5555"
   ```
   Record the frame's Wi-Fi IP (`adb shell ip addr show wlan0`) and verify `adb connect <PEXAR_IP>:5555`.

---

### Step 2: Inventory Stock Packages & Current `HOME` Activity (Before Changing Anything)
> **WARNING — Two known PX-110 traps:**
> 1. **Wi-Fi Profile Trap:** On PX-110, the stock Frameo app manages the Wi-Fi connection profile. Disabling it prematurely can wipe Wi-Fi settings.
> 2. **Boot-Loop Trap:** Disabling the stock Frameo app without a replacement `HOME` launcher causes cold boots to hang on the boot animation.

Run read-only discovery first:
```bash
adb shell "pm list packages | grep -iE 'frameo|pexar|launcher|home'"
adb shell "cmd package resolve-activity --brief -c android.intent.category.HOME -a android.intent.action.MAIN"
```
Save the exact stock Frameo package name (e.g., `net.frameo.frame` or OEM variant) for Step 5.

---

### Step 3: Sideload ImmichFrame Android APK
1. Download the latest release APK from:
   `https://github.com/immichFrame/ImmichFrame_Android/releases`
2. Attempt standard install:
   ```bash
   adb install -r ImmichFrame.apk
   ```
3. **PX-110 Fallback (if OEM package manager blocks `adb install`):**
   Community reports show PX-110 Android 11 firmware can reject third-party package names via `adb install`. If it fails, push and install via `su 0`:
   ```bash
   adb push ImmichFrame.apk /data/local/tmp/immichframe.apk
   adb shell "su 0 pm install -r /data/local/tmp/immichframe.apk"
   ```

---

### Step 4: Configure ImmichFrame & Verify WebView
1. Launch ImmichFrame on the frame:
   ```bash
   adb shell monkey -p com.immichframe.immichframe -c android.intent.category.LAUNCHER 1
   ```
2. Configure in the app UI (or via `shared_prefs` XML if needed):
   - **Server URL:** `http://192.168.50.247:8080`
   - **Use WebView (`useWebView`):** `true` (test the modern WebView layout/transitions first).
3. **Fallback if WebView 83 has JS/CSS rendering issues:**
   - Option A: Toggle `useWebView` to `false` (native Android rendering, same as the Polaroid).
   - Option B: Install/update System WebView (`armeabi-v7a`) or use **Fully Kiosk Browser** pointed at `http://192.168.50.247:8080`.

---

### Step 5: Safe Auto-Boot / Launcher Setup
Only proceed once ImmichFrame is verified working on `http://192.168.50.247:8080`:

1. **Ensure a valid `HOME` activity exists** before touching the stock Frameo app:
   - Check if ImmichFrame (or a lightweight home-redirector APK / Fully Kiosk) is registered as a `HOME` handler:
     ```bash
     adb shell "cmd package query-activities -c android.intent.category.HOME -a android.intent.action.MAIN"
     ```
   - If ImmichFrame is not listed as a `HOME` activity, install a minimal launcher / home-redirector APK that launches `com.immichframe.immichframe` on boot/Home.
2. **Disable (never uninstall) the stock Frameo package** so rollback is reversible:
   ```bash
   adb shell "su 0 pm disable-user --user 0 <STOCK_FRAMEO_PACKAGE>"
   ```
   *(Rollback command: `adb shell "su 0 pm enable <STOCK_FRAMEO_PACKAGE>"`)*
3. **Reboot test:**
   ```bash
   adb reboot
   ```
   Verify that after reboot:
   - Wi-Fi reconnects automatically.
   - The frame boots cleanly into ImmichFrame (no boot-animation hang).

---

### Step 6: Optional Multi-Frame Server Split (Only If Separate Album Desired)
- By default, pointing both the Polaroid and the Pexar to `http://192.168.50.247:8080` shares the `Photo-Frame` album symmetrically.
- If a **separate album or layout** is wanted for the Pexar later, create a second systemd service on **LXC 108** (e.g., `immichframe-pexar.service` on port `8081` with its own `Settings.yml`) and point the Pexar to `http://192.168.50.247:8081`.

---

### Step 7: Update Documentation & Commit
Once the Pexar PX-110 is live, update [`IMMICH_PHOTO_FRAME.md`](./IMMICH_PHOTO_FRAME.md) with:
- Pexar PX-110 IP address, Android/WebView version, and `useWebView` setting.
- Exact stock Frameo package name and disable/rollback commands.
- Updated architecture diagram.
