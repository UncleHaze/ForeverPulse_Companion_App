# ForeverPulse Companion (Sync App)

Optional **Windows tray app** for the [ForeverPulse](https://www.curseforge.com/) WoW addon. It is **not** part of the CurseForge download.

## Download

1. Download **ForeverPulseSync.exe**:
   - **[GitHub Releases](https://github.com/UncleHaze/ForeverPulse_Companion_App/releases)** (preferred when a release is published), or
   - **[Direct download (main branch)](https://github.com/UncleHaze/ForeverPulse_Companion_App/raw/main/releases/ForeverPulseSync.exe)** after the repo is updated.
2. Run it once. Windows may show **“Windows protected your PC”** because the app is unsigned — choose **More info → Run anyway**.
3. Tray menu → **Select WoW `_forever_` Folder** → pick your `_forever_` install.
4. In WoW: run an auction scan, then **`/reload`** so SavedVariables save.
5. Tray should show **Synced … · your-realm**. **`/reload`** again so the addon loads updated cloud prices.

The app **starts with Windows** by default (Startup shortcut). Turn off via tray → **Start with Windows**.

## What it does

- Uploads your newest AH snapshots to the shared cloud (community market data).
- Downloads the merged realm file into  
  `Interface\AddOns\ForeverPulse\Modules\Economy\CloudData.lua`
- Uploads addon **error and crash** entries from `ForeverPulseDB.errors` (optional telemetry).

It only reads **ForeverPulse** SavedVariables and writes **CloudData.lua**. No account password, no Battle.net login.

## Logs (troubleshooting)

- `%APPDATA%\ForeverPulse\sync.log`
- `%APPDATA%\ForeverPulse\sync.json` (WoW paths, not your sync password)

## Build from source

Requirements: Python 3.10+, Windows.

```bat
cd app
build.bat
```

Output: `app\dist\ForeverPulseSync.exe`

Source lives in `app\`. The worker that receives uploads is deployed separately (FlipForever cloud); end users only need this exe.

## Privacy

- Sent: item prices, realm keys, install id, optional error/crash text (trimmed).
- Not sent: WoW account name from disk paths is not uploaded; only character/realm names inside error entries if you hit a Lua error.

## License

See [LICENSE](LICENSE).