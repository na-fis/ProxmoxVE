# Polaroid PDWX-1050C WebView Stuttering — Root Cause & Resolution

## Summary
The **Polaroid PDWX-1050C** (`192.168.50.149:5555`, Rockchip RK312x Cortex-A7, Mali-400 MP2, Android 6.0.1) previously rendered `ImmichFrame_v52.apk` WebView transitions at ~10–11 FPS (`91–97%` jank, `90th percentile: 89–101 ms`, `Missed Vsync: 19–65`).

Profiling with `atrace` + `dumpsys gfxinfo framestats` identified **four compounding bottlenecks**, and resolving all four together improved transition performance to **~42 FPS (`169 frames` across 2 transitions, `36.69%` jank, `90th percentile: 32 ms`, `Missed Vsync: 2`)** while keeping `useWebView: true`, `TransitionDuration: 2`, and a cool/energy-efficient `216 MHz`-idle `interactive` CPU profile:

| Metric (Polaroid Transition Cycle) | Before (Bromite 96, `:8080`, stock JS) | After (Bromite 86, `:8081`, patched JS, tuned `interactive`) | Pexar PX-110 Reference (Android 11) |
| :--- | :--- | :--- | :--- |
| Frames per 2s transition | ~46–58 (~23–29/s) | **~84–85** (~42 FPS on 52.85 Hz panel) | ~112 (~30 FPS on 60 Hz panel) |
| Janky frames % | 84.8%–98.2% | **36.7%** | 91.1%–97.3% |
| 90th percentile frame time | 89–101 ms | **32 ms** | 32 ms |
| 95th percentile frame time | 97–105 ms | **57 ms** | 34–36 ms |
| 99th percentile frame time | 117–133 ms | **69 ms** | 38–42 ms |
| Missed Vsync (per 1–2 cycles) | 10–65 | **2** | 0 |
| Slow bitmap uploads | 2–14 | **1** | 0 |

---

## Root Causes Identified via `atrace` & `framestats`

1. **Bromite 96 `VizForWebView` + `SkiaRenderer` on Mali-400 (OpenGL ES 2.0):**
   - Chromium 90+ enabled `VizForWebView` and `UseSkiaRenderer` by default.
   - `atrace` showed `RenderThread` (`DrawFunctor` -> `HardwareRendererViz::Draw`) blocking inside `ScheduleOnVizAndBlock` for 11–22 ms/frame waiting on `VizWebView` (`Display::DrawAndSwap` / `SkiaRenderer`) plus `GetFrame`, yielding 25–43 ms `DrawFrame` durations on Mali-400 `r6p0` (ES 2.0 only).
2. **Hidden `ProgressBar` Running a Continuous 53 Hz `requestAnimationFrame` Loop:**
   - Even with `ShowProgressBar: false` (`hidden: true`), ImmichFrame's Svelte `ProgressBar` component (`lr` in `2.Cuq1eMNM.js`) still mounted and ran a `Tween` (`na` / `requestAnimationFrame`) at the full 52.85 Hz vsync rate as the slide timer (`onDone`), executing `FireAnimationFrame` -> `v8.callFunction` (`BeginMainFrame` ~10 ms avg, up to 58 ms) and `Choreographer#doFrame` on every vsync.
3. **Mid-Transition Asset Prefetch & Oversized (`1440×1920`) Textures on Mali-400:**
   - `se()` triggered fetching/decoding of the next 5 queued assets right at `t = 0` when the transition started.
   - `/api/Asset/{id}/Asset` served `1440×1920` / `1920×1440` JPEGs (~216 ms `GpuImageDecodeCache::DecodeImage`, `Chrome_InProcGp` holding `160–200 MB` `mali_mem`, occasional `GL_OUT_OF_MEMORY` in `glFramebufferTexture2D`, and up to 24 ms `WaitSyncToken` / 227–263 ms first-frame upload stalls on fade-in).
   - Testing client-side `<canvas>` downscaling caused a 376 ms `Canvas2DLayerBridge::flushRecording` + `GLES2::ReadPixels` main-thread stall, confirming resizing must happen server-side.
4. **CPU Frequency Ramp Latency (Stock `interactive` Tunables):**
   - With `VizForWebView` removed and textures sized 1:1, the stock `interactive` governor still showed `57 ms` 90th percentile due to 20 ms ramp-up lag (`timer_rate=20000`, conservative load thresholds). Conversely, locking `performance` at `1.2 GHz` continuously kept the SoC near Rockchip's `85°C` thermal target (`cpu_temp_enable=1`), causing occasional one-bin thermal step-downs to `1008 MHz` (`48 ms` 90th percentile over 65s).
   - Tuning `interactive` with `scaling_min_freq=216000`, `hispeed_freq=1200000`, `go_hispeed_load=25`, `timer_rate=10000`, `above_hispeed_delay=0`, `min_sample_time=80000`, `target_loads=60`, `io_is_busy=1` lets the CPU idle cool at `216 MHz` while ramping immediately to `1.2 GHz` for transitions—yielding **`32 ms` 90th percentile** (`36.69%` jank, matching Pexar PX-110).

---

## Evaluation: Would Installing a New AOSP Help?

**No — installing a newer AOSP ROM would not fix this and is not viable for this hardware.**

Measured device details:
- **SoC / CPU:** Rockchip `rk312x` (`rk30board` / `rk30sdk`), 32-bit Quad-Core ARM Cortex-A7 (`armv7l`, max `1.2 GHz`)
- **GPU:** Mali-400 MP2 (`r6p0-01rel1`, OpenGL ES 2.0 only)
- **Kernel / OS:** `Linux 3.10.0 #219 SMP PREEMPT Sun Apr 10 13:06:49 CST 2022 armv7l`, non-Treble Android 6.0.1 (`MXC89K`)
- **RAM:** 1 GB (`1021864 kB`)

Why AOSP is not the answer:
1. **No AOSP 8–11 Support for RK312x:** The chipset is 32-bit, non-Treble, and bound to Rockchip's `3.10.0` BSP kernel, board-specific DTB (`resource` partition for panel timings/touch/Wi-Fi), and proprietary Mali-400 `r6p0` blobs. At best, unofficial RK312x ports cap at Android 7.1.2 on the *same* `3.10.x` kernel and Mali-400 ES 2.0 driver—offering no graphics pipeline upgrade while risking broken display timings, touch, or Wi-Fi.
2. **Why Pexar PX-110 is Smooth:** The Pexar PX-110 runs MediaTek MT8167S (Cortex-A35) + PowerVR Rogue GE8300 (**OpenGL ES 3.2**) + triple-buffered Android 11 SurfaceFlinger (`Skia OpenGL`), which natively handles Chromium 90+ `VizForWebView`.
3. **Solved Directly on Stock Android 6.0.1:** Downgrading WebView to Bromite 86 (`GLRenderer`, pre-`VizForWebView`) + frontend/proxy/governor fixes eliminated the Android 6/Mali-400 bottleneck without touching the ROM or risking a brick.

---

## Final Changes Applied & Rationale

### 1. Polaroid WebView: Bromite 96 -> Bromite `86.0.4240.194`
- **Path on Polaroid:** `/system/app/webview/webview.apk` + `/system/app/webview/lib/arm/{libwebviewchromium.so,libcrashpad_handler_trampoline.so}`
- **Why:** Chromium 86 is after ES2021 (`??=`, `||=`) landed in V8 (needed by Svelte 5) and before `VizForWebView` + `UseSkiaRenderer` became default in Chromium 90. It uses the single-thread `GLRenderer` path instead of `VizWebView`, eliminating `ScheduleOnVizAndBlock`.
- **Backups kept on Polaroid:** Stock v44 in `/data/local/tmp/webview_backup/`, Bromite 96 in `/data/local/tmp/webview_96_backup/`.

### 2. LXC 108 Frontend Optimization (`/opt/immichframe/wwwroot/_app/immutable/nodes/2.Cuq1eMNM.js`)
- **Backup kept:** `/opt/immichframe/wwwroot/_app/immutable/nodes/2.Cuq1eMNM.js.bak`
- **Changes made:**
  1. **Hidden `ProgressBar` (`lr`) uses `setTimeout` instead of 53 Hz `rAF` `Tween`:** When `hidden` (`ShowProgressBar: false`) is true, `play`/`pause`/`restart`/`reset` manage slide timing via `setTimeout` instead of running `na` (`requestAnimationFrame`) on every vsync. Eliminates continuous `Chrome_InProcRe` `FireAnimationFrame` + `BeginMainFrame` CPU contention (both idle and during transitions), benefiting both Polaroid and Pexar.
  2. **Deferred `se()` prefetch & cleanup:** Ensures current slide assets immediately and defers prefetching the next 5 assets + revoking old blob URLs until `transitionDuration * 1000 + 500 ms` after transition start so network/decode work runs in the 28s idle window.
  3. **`will-change: opacity` on transition wrapper (`dn`) + `img.decode()` pre-decode in `ba(W)`:** Promotes the fading container to a dedicated compositor layer (`render_surface_list.size() = 1`) and decodes images before resolving `va()` so transitions start cleanly.

### 3. LXC 108 Resizing Proxy for Polaroid (`immichframe-polaroid.service` on `:8081`)
- **Files on LXC 108:** `/opt/immichframe/polaroid_proxy.py`, `/etc/systemd/system/immichframe-polaroid.service`, cache in `/var/cache/immichframe-polaroid/`
- **Polaroid config:** `/data/data/com.immichframe.immichframe/shared_prefs/com.immichframe.immichframe_preferences.xml` -> `webview_url = http://192.168.50.247:8081` (Pexar remains untouched on `:8080`).
- **Why:** Intercepts `GET /api/Asset/{id}/Asset`, downscales JPEGs once via `/usr/local/bin/vipsthumbnail` to 1:1 Polaroid display bounds (`640×853` for portrait splitview, `1280×960` for landscape), and serves cached JPEGs in <1 ms. Cuts client image decode from ~216 ms to ~38 ms and drops `Chrome_InProcGp` `mali_mem` from `160–200 MB` down to `~26–45 MB`.

### 4. Polaroid Boot-Persisted Energy-Efficient `interactive` Governor (`/system/bin/install-recovery.sh`)
- **Why:** Allows the CPU to idle cool and energy-efficiently at `216 MHz` during the 28-second static intervals while eliminating ramp lag on transition start. Runs in the background after `sleep 25` (so it applies after `init.rk30board.rc`'s `on property:sys.boot_completed=1` resets `scaling_min_freq`) to set `scaling_governor=interactive`, `scaling_min_freq=216000`, `hispeed_freq=1200000`, `go_hispeed_load=25`, `timer_rate=10000`, `above_hispeed_delay=0`, `min_sample_time=80000`, `target_loads=60`, and `io_is_busy=1`.
- **Verified State:** Cold boot confirmed `versionName=86.0.4240.194` active and `install-recovery.sh` hook running; 65s (2-transition) verification under this final `interactive` profile measured `169 frames`, `36.69%` jank, `90th: 32 ms`, `Missed Vsync: 2`, with `216 MHz` idle residency (`+16.71 s` over 65s).
