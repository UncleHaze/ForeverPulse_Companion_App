# Publishing a new ForeverPulseSync.exe

1. Build in the ForeverPulse addon repo:
   ```bat
   cd Companion\app
   build.bat
   ```
2. Copy `dist\ForeverPulseSync.exe` to `releases\ForeverPulseSync.exe` in **this** repo.
3. Commit and push `main`.
4. On GitHub: **Releases → Draft a new release**
   - Tag: `v1.0.1` (semver)
   - Title: `ForeverPulse Sync v1.0.1`
   - Attach the same `ForeverPulseSync.exe` (so `releases/latest/download/...` works).
5. Bump addon `Econ.COMPANION_URL` if the releases page URL changes (currently UncleHaze/ForeverPulse_Companion_App).