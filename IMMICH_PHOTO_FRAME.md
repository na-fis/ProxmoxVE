# Immich Digital Photo Frame Architecture & Setup Guide

This guide details the integration, deployment, and management of digital photo frames connected directly to the homelab **Immich** media server running in Proxmox VE.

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
             │ Polaroid PDWX-1050C │                         │  Frameo 10" Frame   │
             │   192.168.50.149    │                         │    (LAN Device)     │
             │ Android 6.0.1 (Root)│                         │                     │
             │   ImmichFrame APK   │                         │  ImmichFrame / Web  │
             └─────────────────────┘                         └─────────────────────┘
```

---

## 2. Server Service: `immichframe.service` (LXC 108)

To avoid running separate local machines or extra containers, **ImmichFrame** runs directly inside **LXC 108 (`immich`)** as a lightweight `systemd` service (<90MB RAM footprint).

* **Service Unit:** `/etc/systemd/system/immichframe.service`
* **Application Path:** `/opt/immichframe`
* **Configuration:** `/opt/immichframe/Config/Settings.yml`
* **Active Target Album:** `Photo-Frame` (`e1cbd7ad-4009-4333-a587-bcabc75760f6`, 389 assets backdated to 2024-01-01)
* **Listen Address:** `http://0.0.0.0:8080` (External: `http://192.168.50.247:8080`)
* **Local Backend Link:** Connects to Immich locally on `http://localhost:2283`
* **Features Configured:**
  * `ImageFill`: `true` (Fills the entire 1280x800 screen edge-to-edge via `ScaleType.CENTER_CROP`, removing pillarboxing/letterboxing)
  * `ShowPhotoDate`: `false` (Hides misleading imported photo EXIF dates while preserving current date/clock)
  * `ImageZoom`: `false` / `ImagePan`: `false` (Steady non-distorted display)
  * `ImageLocationFormat`: `"City, State"` (Spaced format, country omitted)
  * `Weather`: OpenWeatherMap integration configured for exact coordinates `37.262881, -121.863744` with station label set to **San Jose** in imperial units (`°F`), displaying native condition symbols and Title Case phrasing (e.g. `⛅ Partly Cloudy`, `☀️ Clear Skies`, `🌧️ Light Rain`).

### Management Commands (via Host / Antigravity LXC 107):
```bash
# Check status
pve pct exec 108 -- systemctl status immichframe

# View logs
pve pct exec 108 -- journalctl -u immichframe -f

# Restart service
pve pct exec 108 -- systemctl restart immichframe
```

---

## 3. Polaroid PDWX-1050C Client Configuration

### Hardware & OS Details
* **Device Model:** Polaroid PDWX-1050C
* **Chipset:** Rockchip RK312x (Quad-Core ARM Cortex-A7)
* **Screen Resolution:** 1280 x 800
* **OS:** Android 6.0.1 (API 23) with pre-rooted binary (`/system/xbin/su`)
* **IP Address:** `192.168.50.149` (Wi-Fi)
* **Persistent ADB:** Port `5555` enabled persistently (`setprop persist.adb.tcp.port 5555`)

### Stock App Disablement (Reversible)
The factory Polaroid slideshow launcher (`com.cloudhearing.polaroid.frame.android`) was disabled to prevent it from hijacking the display, while keeping all files intact for rollback:
```bash
# Disable stock app
adb shell "su -c 'pm disable com.cloudhearing.polaroid.frame.android'"

# To re-enable (Rollback)
adb shell "su -c 'pm enable com.cloudhearing.polaroid.frame.android'"
```

### Client App
* **App:** `ImmichFrame_v52.apk` (`com.immichframe.immichframe`)
* **Configuration File:** `/data/data/com.immichframe.immichframe/shared_prefs/com.immichframe.immichframe_preferences.xml`
  * `webview_url`: `http://192.168.50.247:8080`
  * `useWebView`: `false` (Forces native Android RenderScript/Bitmap decoding, preventing legacy Chromium 44 ES6 syntax errors)
  * `blurredBackground`: `true`
  * `showCurrentDate`: `true`

---

## 4. Multi-Frame Management (Polaroid + Frameo)

Both frames can be managed symmetrically:
1. **Targeting Albums in Immich:** In Immich web (`http://192.168.50.247:2283`), manage photos inside designated albums (e.g., `Recents`, `Eid pics`, `Baishakh 2020`, or a shared `Photo Frames` album).
2. **Server Feeds Both Displays:** Both frames pull from `http://192.168.50.247:8080`. Any photo added or removed in Immich reflects across all connected frames without touching device storage.
3. **Legacy Backup:** All original Polaroid photos (404 images, ~571 MB) are permanently preserved at `D:\PhotoFrame_Backup\Polaroid_PDWX1050C\`.
