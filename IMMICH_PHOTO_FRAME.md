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
             │   Bromite v86, :8081│                         │   SystemWebView 106)│
             └─────────────────────┘                         └─────────────────────┘
```

---

## 2. Server Service: `immichframe.service` (LXC 108)

To avoid running separate local machines or extra containers, **ImmichFrame** runs directly inside **LXC 108 (`immich`)** as a lightweight `systemd` service (<90MB RAM footprint).

* **Service Unit:** `/etc/systemd/system/immichframe.service`
* **Application Path:** `/opt/immichframe`
* **Configuration:** `/opt/immichframe/Config/Settings.yml` (runtime source of truth is SQLite `/opt/immichframe/Config/immichframe.db`, editable live via `/admin`)
* **Active Target Album:** `Photo-Frame` (`e1cbd7ad-4009-4333-a587-bcabc75760f6`, 415 assets across primary & partner accounts)
* **Listen Address:** `http://0.0.0.0:8080` (External: `http://192.168.50.247:8080`)
* **Local Backend Link:** Connects to Immich locally on `http://localhost:2283`
* **Partner People Sharing (`person_user` + `trg_auto_share_named_person`):** All named people (`name <> ''`) are shared bidirectionally between `partner` accounts (`612643b4-...` <-> `570ad3f2-...`, currently 64 + 14 rows) in `person_user` (`role = 'read'`), and a Postgres trigger (`trg_auto_share_named_person` on `person` `AFTER INSERT OR UPDATE OF name`) automatically shares any newly named person so ImmichFrame always receives people tags for both users' photos. *(Rollback: `DROP TRIGGER IF EXISTS trg_auto_share_named_person ON person; DROP FUNCTION IF EXISTS auto_share_named_person_with_partner();`)*
* **Polaroid Resizing Proxy (`immichframe-polaroid.service`, `:8081`):** `/opt/immichframe/polaroid_proxy.py` proxies `http://127.0.0.1:8080` on port `8081` for the Polaroid, downscaling `/api/Asset/{id}/Asset` JPEGs once via `/usr/local/bin/vipsthumbnail` to 1:1 display bounds (`640×853` for portrait splitview, `1280×960` for landscape) and caching them in `/var/cache/immichframe-polaroid/`. Cuts client image decode from ~216 ms to ~38 ms and Mali GPU memory from 160–200 MB to ~26–45 MB while leaving `:8080` untouched for the Pexar PX-110.
* **Frontend Performance Patches (`/opt/immichframe/wwwroot/_app/immutable/nodes/2.Cuq1eMNM.js`, backup at `.bak`):**
  * Hidden `ProgressBar` (`lr`) uses `setTimeout` instead of a 53 Hz `requestAnimationFrame` `Tween` when `ShowProgressBar: false`.
  * `se()` defers next-slide prefetching/blob eviction until `transitionDuration * 1000 + 500 ms` after transition start (so it runs during the 28s idle window).
  * `will-change: opacity` on the transition wrapper (`dn`) + `img.decode()` pre-decode in `ba(W)`.
  * `$t()` performs `splitview` portrait lookahead: if `v[0]` is a portrait image and `v[1]` is not, it moves the next portrait image in `v` to index `1` (or appends a fresh `/api/Asset` batch via `Wi` if no portrait remains in `v`) so portraits always pair in `splitview` rather than falling back to single-image `object-cover` cropping.
* **Features Configured:**
  * `TransitionDuration`: `2` / `ShowProgressBar`: `false` (disabling the 60fps progress bar + `#clock` `filter: none` cuts Polaroid idle CPU from 56% to 15%)
  * `ImageFill`: `true` (Fills the display edge-to-edge via `CENTER_CROP`, removing pillarboxing/letterboxing)
  * `ShowPhotoDate`: `false` / `ShowAlbumName`: `false` / `ShowWeatherDescription`: `false`
  * `ImageZoom`: `false` / `ImagePan`: `false` (Steady non-distorted display)
  * `ImageLocationFormat`: `"City, State"` (Spaced format, country omitted)
  * `Weather`: OpenWeatherMap (`https://openweathermap.org/img/wn/{IconId}.png`) configured for `37.262881, -121.863744` (**San Jose**, imperial `°F`), rounded to whole integers (`.toFixed(0)` in `2.Cuq1eMNM.js`).
  * **Custom WebView CSS (`/opt/immichframe/wwwroot/index.html`, `#custom-px110-layout`):**
    * Flush-left flex-column `#clock` (`filter: none !important;` to avoid offscreen blur passes while keeping text shadows), weather icon on the right (`order: 4`).
    * Responsive `clamp(..., vw, ...)` sizing so physical proportions match across Polaroid (`961×601` CSS px @ `0.227 mm/px`) and Pexar (`1333×800` CSS px @ `0.178 mm/px`):
      * `#clockdate`: `clamp(1.05rem, 1.62vw, 1.35rem)`
      * `#clocktime`: `clamp(2.5rem, 3.9vw, 3.25rem)`
      * `#clockweatherinfo`: `clamp(1.15rem, 1.8vw, 1.5rem)` (`img.icon-weather`: `clamp(1.55rem, 2.4vw, 2rem)`)
      * `#imagelocation, .info-item`: `clamp(0.92rem, 1.55vw, 1.25rem)` with strong text/icon shadows (no dark pill).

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
2. **Install Bromite SystemWebView `86.0.4240.194` (`GLRenderer`) & Let's Encrypt Root CAs:**
   * *Why v86 instead of v96:* Chromium 90+ enabled `VizForWebView` + `UseSkiaRenderer` by default, causing 25–43 ms/frame `ScheduleOnVizAndBlock` stalls on Mali-400 (`r6p0`, OpenGL ES 2.0 only). Bromite `86.0.4240.194` supports ES2021 (`??=`, `||=`) required by Svelte 5 while retaining the single-thread `GLRenderer` path.
   * Back up stock `/system/app/webview/*` to `/data/local/tmp/webview_backup/` (and Bromite 96 in `/data/local/tmp/webview_96_backup/`).
   * Extract `lib/armeabi-v7a/*.so` (`libwebviewchromium.so`, `libcrashpad_handler_trampoline.so`) into `/system/app/webview/lib/arm/`.
   * Replace `/system/app/webview/webview.apk` with Bromite `86.0.4240.194/arm_SystemWebView.apk` (`com.android.webview`), remove `/system/app/webview/oat` and `/data/dalvik-cache/arm/*webview*`, fix permissions (`755` dirs, `644` files).
   * Install **ISRG Root X1** (`6187b673.0`) and **ISRG Root X2** (`8794b4e3.0`) into `/system/etc/security/cacerts/` (`644`, `root:root`) so `https://openweathermap.org` weather icons validate cleanly on Android 6.0.1, then reboot.
3. **Persist Energy-Efficient Fast-Ramp `interactive` Governor (`/system/bin/install-recovery.sh`):**
   * Lets the CPU idle cool and low-power at `216 MHz` between slides while ramping immediately to `1200 MHz` on transitions (`32 ms` 90th percentile, matching the Pexar PX-110 without hitting the `85°C` thermal target).
   * Appends a `(sleep 25; ...)` block to `/system/bin/install-recovery.sh` (running after `init.rk30board.rc`'s `on property:sys.boot_completed=1`) setting `scaling_governor=interactive`, `scaling_min_freq=216000`, `hispeed_freq=1200000`, `go_hispeed_load=25`, `timer_rate=10000`, `above_hispeed_delay=0`, `min_sample_time=80000`, `target_loads=60`, `io_is_busy=1`.
4. Install `ImmichFrame_v52.apk`:
   ```bash
   adb -s 192.168.50.149:5555 install -r ImmichFrame_v52.apk
   ```
5. Configure `/data/data/com.immichframe.immichframe/shared_prefs/com.immichframe.immichframe_preferences.xml`:
   * `webview_url`: `http://192.168.50.247:8081` (Polaroid 1:1 resizing proxy)
   * `useWebView`: `true` (runs at ~42 FPS / `32 ms` 90th percentile with Bromite v86; see [POLAROID_STUTTER_HANDOFF.md](POLAROID_STUTTER_HANDOFF.md) for full `atrace` / `framestats` analysis and AOSP feasibility notes)
   * `blurredBackground`: `true`
   * `showCurrentDate`: `true`
   * `activeTimes`: `true` (`07:00`–`00:00` daily)
6. Disable the factory Polaroid slideshow launcher (reversible):
   ```bash
   adb -s 192.168.50.149:5555 shell "su -c 'pm disable com.cloudhearing.polaroid.frame.android'"
   ```

### Rollback (Polaroid PDWX-1050C)
```bash
adb connect 192.168.50.149:5555
adb -s 192.168.50.149:5555 shell "su -c 'pm enable com.cloudhearing.polaroid.frame.android'"
# Optional: restore Bromite 96 (/data/local/tmp/webview_96_backup/) or stock v44 (/data/local/tmp/webview_backup/)
adb -s 192.168.50.149:5555 shell "su -c 'mount -o rw,remount /system && rm -rf /system/app/webview/lib && cp -r /data/local/tmp/webview_backup/* /system/app/webview/ && chmod 755 /system/app/webview /system/app/webview/oat /system/app/webview/oat/arm && chmod 644 /system/app/webview/webview.apk /system/app/webview/oat/arm/* && chown -R root:root /system/app/webview && sync && mount -o ro,remount /system'"
adb -s 192.168.50.149:5555 reboot
```
*(Optional: uninstall `com.immichframe.immichframe` with `adb uninstall com.immichframe.immichframe` if reverting completely.)*

---

## 5. Client 2: Pexar 11" 2K (PX-110)

### Hardware & OS Details
* **Device Model:** Pexar Frame (`PX-110`, board `dpf1106_mk_32`, USB VID/PID `0E8D:201C`, serial `110P20326110100776`)
* **Screen Resolution:** 2000 × 1200 (~16:10 aspect ratio, `240 dpi` = `1333×800` CSS px; brightness `204/255` = 80%, no ambient light sensor)
* **OS:** Customized Android 11 (API 30), `armeabi-v7a`, Frameo-based firmware
* **WebView:** Android System WebView `106.0.5249.126` (Chromium 106 — supports ImmichFrame WebView mode; avoid `am force-stop` on Android 11 as it stalls `webview_zygote`—use `adb reboot` to reload `index.html`)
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
