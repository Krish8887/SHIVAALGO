# Shiva Algo Trading - Run Anywhere + License Approval

## 1) Run on desktop (Windows)
- Double click: `RUN_MY_QUANT_SOFTWARE.cmd`
- One-click software mode (backend + auto-open browser): `RUN_SHIVA_SOFTWARE.cmd`
- EXE: `dist/MyQuantStudio.exe`

## 2) Run on mobile (same Wi-Fi / LAN)
- Double click: `RUN_PUBLIC_MOBILE.cmd`
- Open on mobile browser:
  - `http://<YOUR_PC_IP>:8501`

## 2B) Run on internet (Google / any browser, anywhere)
- Install `cloudflared` once.
- Double click: `RUN_PUBLIC_INTERNET.cmd`
- It prints a public URL like:
  - `https://xxxx.trycloudflare.com`
- Share that URL to open from anywhere.

## 2C) Fixed always-on cloud URL (recommended for clients)
- Use `CLOUD_DEPLOYMENT.md`.
- Deploy to Render or Railway for a permanent URL that works even when your local PC is off.

## 3) License approval flow (admin controlled)
App now requires:
- login password, and
- approved license key.

License store file:
- `licenses/approved_licenses.json`

Issue a new approved license (admin only):
```bash
python license_admin.py issue --owner "Client Name" --days 365 --max-devices 2
```

List all licenses:
```bash
python license_admin.py list
```

## 4) What "approval by us" means
- Only keys issued by your admin tool are accepted.
- Each key has:
  - expiry,
  - active/inactive status,
  - max device limit.
- Device binding happens at first activation.

## Security note
- Internet mode exposes your app publicly.
- Keep password + license gate enabled.
- Use temporary links only and stop tunnel when not needed.

