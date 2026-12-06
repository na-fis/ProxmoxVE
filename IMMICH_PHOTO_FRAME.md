# Immich Digital Photo Frame Architecture & Setup Guide

This guide details the integration, deployment, configuration, and rollback procedures for all digital photo frames connected to the homelab **Immich** media server running in Proxmox VE.

---

## 1. System Architecture

```
                    ┌────────────────────────────────────────────────────────┐
                    │            Proxmox VE Cluster Node (nafbox)            │
                    │                   192.168.50.164                       │
                    └───────────────────────────┬────────────────────────────┘
                                                │
                                    ┌───────────┴───────────┐
                                    │   LXC 108: immich     │
                                    │   192.168.50.247      │
                                    ├───────────────────────┤
                                    │ • immich-web (:2283)  │
                                    │ • immich-ml           │
                                    │ • postgresql / redis  │
                                    │ • immichframe (:8080) │
                                    └───────────┬───────────┘
                                                │ Local Wi-Fi (HTTP / API)
                        ┌───────────────────────┴───────────────────────┐
                        ▼                                               ▼
             ┌─────────────────────┐                         ┌─────────────────────┐
             │ Polaroid PDWX-1050C │                         │ Pexar 11" 2K PX-110 │
             │   192.168.50.149    │                         │   192.168.50.131    │
             │ Android 6.0.1 (Root)│                         │ Android 11 (su 0)   │
             │ ImmichFrame (WebView│                         │ ImmichFrame (WebView│
             │   Bromite v96)      │                         │   SystemWebView 106)│
             └─────────────────────┘                         └─────────────────────┘
```

---

## 2. Server Service: `immichframe.service` (LXC 108)

To avoid running separate local machines or extra containers, **ImmichFrame** runs directly inside **LXC 108 (`immich`)** as a lightweight `systemd` service (<90MB RAM footprint).

* **Service Unit:** `/etc/systemd/system/immichframe.service`
* **Application Path:** `/opt/immichframe`
* **Configuration:** `/opt/immichframe/Config/Settings.yml` (runtime source of truth is SQLite `/opt/immichframe/Config/immichframe.db`, editable live via `/admin`)
* **Active Target Album:** `Photo-Frame` (`e1cbd7ad-4009-4333-a587-bcabc75760f6`, 389 assets backdated to 2024-01-01)
* **Listen Address:** `http://0.0.0.0:8080` (External: `http://192.168.50.247:8080`)
* **Local Backend Link:** Connects to Immich locally on `http://localhost:2283`
* **Features Configured:**
  * `ImageFill`: `true` (Fills the display edge-to-edge via `CENTER_CROP`, removing pillarboxing/letterboxing)
  * `ShowPhotoDate`: `false` / `ShowAlbumName`: `false` / `ShowWeatherDescription`: `false`
  * `ImageZoom`: `false` / `ImagePan`: `false` (Steady non-distorted display)
  * `ImageLocationFormat`: `"City, State"` (Spaced format, country omitted)
  * `Weather`: OpenWeatherMap integration configured for exact coordinates `37.262881, -121.863744` with station label set to **San Jose** in imperial units (`°F`), rounded to whole integers (`.toFixed(0)` in `2.Cuq1eMNM.js`).
  * **Custom WebView CSS (`/opt/immichframe/wwwroot/index.html`, `#custom-px110-layout`):** Flush-left flex-column `#clock` (`3.25rem` clock, `1.35rem` date, `1.5rem` weather with icon on the right via `order: 4`), and `1.1rem` medium-weight bottom-right metadata with strong text/drop shadows.

### Management Commands (via Host / Antigravity LXC 107)
```bash
# Check status
pve pct exec 108 -- systemctl status immichframe

# View logs
pve pct exec 108 -- journalctl -u immichframe -f

# Restart service
pve pct exec 108 -- systemctl restart immichframe
```

---

## 3. Shared Client Schedule (Active Hours)

Both frames are configured with identical active hours in `com.immichframe.immichframe_preferences.xml`:

* **Active Hours (`activeTimes`):** `true`
* **Schedule (`activeSchedule`):** **07:00 – 00:00 (7:00 AM to Midnight)** daily (days `1,2,3,4,5,6,7`)
  ```xml
  <string name="activeSchedule">{&quot;rules&quot;:[{&quot;days&quot;:[1,2,3,4,5,6,7],&quot;ranges&quot;:[{&quot;start&quot;:&quot;07:00&quot;,&quot;end&quot;:&quot;00:00&quot;}]}]}</string>
  <boolean name="activeTimes" value="true" />
  ```

---

## 4. Client 1: Polaroid PDWX-1050C

### Hardware & OS Details
* **Device Model:** Polaroid PDWX-1050C
* **Chipset:** Rockchip RK312x (Quad-Core ARM Cortex-A7)
* **Screen Resolution:** 1280 × 800
* **OS:** Android 6.0.1 (API 23) with pre-rooted binary (`/system/xbin/su`)
* **IP Address:** `192.168.50.149` (Wi-Fi)
* **Persistent ADB:** Port `5555` enabled persistently (`setprop persist.adb.tcp.port 5555`)

### Setup Steps
1. Connect via ADB (`adb connect 192.168.50.149:5555`).
2. **Upgrade System WebView to Bromite `96.0.4664.183`** (last Bromite release using `com.android.webview` + supporting Android 6.0 API 23; stock v44 lacks ES6 support):
   * Back up `/system/app/webview/*` to `/data/local/tmp/webview_backup/`.
   * Extract `lib/armeabi-v7a/*.so` (`libwebviewchromium.so`, `libcrashpad_handler_trampoline.so`) into `/system/app/webview/lib/arm/`.
   * Replace `/system/app/webview/webview.apk` with Bromite `96.0.4664.183/arm_SystemWebView.apk`, remove `/system/app/webview/oat` and `/data/dalvik-cache/arm/*webview*`, fix permissions (`755` dirs, `644` files), and reboot.
3. Install `ImmichFrame_v52.apk`:
   ```bash
   adb -s 192.168.50.149:5555 install -r ImmichFrame_v52.apk
   ```
4. Configure `/data/data/com.immichframe.immichframe/shared_prefs/com.immichframe.immichframe_preferences.xml`:
   * `webview_url`: `http://192.168.50.247:8080`
   * `useWebView`: `true` (works cleanly with Bromite WebView v96)
   * `blurredBackground`: `true`
   * `showCurrentDate`: `true`
   * `activeTimes`: `true` (`07:00`–`00:00` daily)
5. Disable the factory Polaroid slideshow launcher (reversible):
   ```bash
   adb -s 192.168.50.149:5555 shell "su -c 'pm disable com.cloudhearing.polaroid.frame.android'"
   ```

### Rollback (Polaroid PDWX-1050C)
```bash
adb connect 192.168.50.149:5555
adb -s 192.168.50.149:5555 shell "su -c 'pm enable com.cloudhearing.polaroid.frame.android'"
# Optional: restore stock WebView v44 from /data/local/tmp/webview_backup/
adb -s 192.168.50.149:5555 shell "su -c 'mount -o rw,remount /system && rm -rf /system/app/webview/lib && cp -r /data/local/tmp/webview_backup/* /system/app/webview/ && chmod 755 /system/app/webview /system/app/webview/oat /system/app/webview/oat/arm && chmod 644 /system/app/webview/webview.apk /system/app/webview/oat/arm/* && chown -R root:root /system/app/webview && sync && mount -o ro,remount /system'"
adb -s 192.168.50.149:5555 reboot
```
*(Optional: uninstall `com.immichframe.immichframe` with `adb uninstall com.immichframe.immichframe` if reverting completely.)*

---

## 5. Client 2: Pexar 11" 2K (PX-110)

### Hardware & OS Details
* **Device Model:** Pexar Frame (`PX-110`, board `dpf1106_mk_32`, USB VID/PID `0E8D:201C`, serial `110P20326110100776`)
* **Screen Resolution:** 2000 × 1200 (~16:10 aspect ratio)
* **OS:** Customized Android 11 (API 30), `armeabi-v7a`, Frameo-based firmware
* **WebView:** Android System WebView `106.0.5249.126` (Chromium 106 — supports ImmichFrame WebView mode)
* **Root Access:** `su 0` (`uid=0(root)`)
* **IP Address:** `192.168.50.131` (Wi-Fi, SSID `NafMow_IoT`)
* **Persistent ADB:** Port `5555` enabled persistently (`su 0 setprop persist.adb.tcp.port 5555`)
* **Stock Frameo Package:** `net.frameo.frame`

### Setup Steps
1. **Enable ADB & Connect over USB-A to USB-C:**
   * On the frame: **Settings → About → Beta Program (ON) → ADB Access (ON)**.
   * **Important:** Use a **USB-A (PC) to USB-C (frame)** data cable plugged into the frame's rear USB-C port. Direct **USB-C to USB-C** cables fail CC resistor negotiation on `dpf1106` frames and will not enumerate.
   * Accept the RSA *"Allow USB debugging?"* prompt on the frame, then enable persistent wireless ADB:
     ```bash
     adb tcpip 5555
     adb shell "su 0 setprop persist.adb.tcp.port 5555"
     adb connect 192.168.50.131:5555
     ```
2. **Sideload ImmichFrame:**
   ```bash
   adb install -r ImmichFrame_v52.apk
   ```
   *(Fallback if an OEM firmware revision blocks `adb install`: `adb push ImmichFrame_v52.apk /data/local/tmp/immichframe.apk && adb shell "su 0 pm install -r /data/local/tmp/immichframe.apk"`.)*
3. **Configure ImmichFrame Preferences:**
   * File: `/data/user/0/com.immichframe.immichframe/shared_prefs/com.immichframe.immichframe_preferences.xml`
   * `webview_url`: `http://192.168.50.247:8080`
   * `useWebView`: `true`
   * `activeTimes`: `true` (`07:00`–`00:00` daily)
   * `blurredBackground`: `false`, `showCurrentDate`: `false`
4. **Set Default `HOME` Launcher & Disable Stock Frameo (Reversible):**
   * `com.immichframe.immichframe/.MainActivity` registers itself as a `HOME` activity.
   * Disable stock Frameo and lock ImmichFrame as the default `HOME` activity so cold boots never hang or show the Android app chooser (`ResolverActivity`):
     ```bash
     adb shell "su 0 pm disable-user --user 0 net.frameo.frame"
     adb shell "cmd package set-home-activity com.immichframe.immichframe/.MainActivity"
     ```
5. **Re-save Wi-Fi in Android Native Settings (Important):**
   * On the PX-110, `net.frameo.frame` manages its own Wi-Fi profile; disabling it leaves Android's native Wi-Fi list empty (`No networks`).
   * Open Android's native Wi-Fi settings and connect to your Wi-Fi network so credentials persist in Android across reboots:
     ```bash
     adb shell "am start -a android.settings.WIFI_SETTINGS"
     ```
6. **Reboot Test:**
   ```bash
   adb reboot
   ```
   Verify Wi-Fi reconnects automatically, `192.168.50.131:5555` is reachable, and `com.immichframe.immichframe/.MainActivity` boots directly into focus.

### Rollback (Pexar PX-110)
To restore the stock Frameo experience:
```bash
# Reconnect via USB or wireless ADB (192.168.50.131:5555)
adb shell "su 0 pm enable net.frameo.frame"
adb shell "cmd package set-home-activity net.frameo.frame/.ui.activities.AWaitForDeferredInitCompleted"
adb reboot
```
*(Optional: uninstall `com.immichframe.immichframe` with `adb uninstall com.immichframe.immichframe` after Frameo is confirmed back as default `HOME`.)*

---

## 6. Multi-Frame Management & Backups

1. **Targeting Albums in Immich:** In Immich web (`http://192.168.50.247:2283`), manage photos inside the `Photo-Frame` album. Both frames pull from `http://192.168.50.247:8080` and update automatically without touching device storage.
2. **Optional Per-Frame Split:** If a separate album or layout is ever desired for one frame, add a second systemd service on **LXC 108** (e.g., `immichframe-pexar.service` on port `8081` with its own `Settings.yml`) and update that frame's `webview_url`.
3. **Legacy Backup:** All original Polaroid photos (404 images, ~571 MB) are permanently preserved at `D:\PhotoFrame_Backup\Polaroid_PDWX1050C\`.
