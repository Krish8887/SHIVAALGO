# SHIVAALGO Cloud Setup (Fixed Link)

This gives you a permanent web link that opens on any mobile/laptop without your local PC running.

## Option A: Render (recommended)

1. Push this project to GitHub.
2. In Render: **New +** -> **Web Service** -> connect your repo.
3. Render will auto-detect `render.yaml`.
4. Set required environment variables in Render dashboard:
   - `DHAN_CLIENT_ID`
   - `DHAN_ACCESS_TOKEN`
5. Deploy.
6. You will get a fixed URL like:
   - `https://shivaalgo.onrender.com`

## Option B: Railway

1. Push project to GitHub.
2. In Railway: **New Project** -> **Deploy from GitHub repo**.
3. It will use `railway.json`.
4. Set env vars:
   - `DHAN_CLIENT_ID`
   - `DHAN_ACCESS_TOKEN`
5. Deploy and get fixed URL.

## License + Security (already enabled)

- App requires password login.
- App requires admin-approved license key.
- Keep `require_license_approval` and `require_login` as `true` in `software_brand.json`.

## Notes

- `run_cloud.py` automatically binds to platform `PORT`.
- Do not store broker secrets in git files; set via cloud env vars only.
- For stable production traffic, use paid plan (sleep-free uptime).

