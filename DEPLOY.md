# Live Demo Deployment — Render (backend) + Vercel (frontend)

This deploys the project so anyone with the link can open the Operator
Console in a browser, with no local install. It is **optional** for the
CSI assessment — the form's Live Demo field can be left blank — but if
you deploy, paste the Vercel URL into that field.

**What you need before you start:** a GitHub account (you already have
one: Ferdaus20), the repo pushed to
https://github.com/Ferdaus20/factory-traffic-bay-interlock, a web
browser, and about 30–45 minutes. Both services have free tiers; no
credit card is needed for either. Do the backend first — the frontend
needs the backend URL.

**Important:** no live demo URL exists yet. Nothing is deployed until
you finish the steps below. Do not invent a URL for the form.

---

## Step 0 — Commit and push the deployment files

These files were added for deployment: `render.yaml`,
`frontend/vercel.json`, `frontend/.env.example`, and this file, plus
`gunicorn` in `backend/requirements.txt` and the Vercel CORS rule in
`backend/config/settings.py`. Push them first, or Render/Vercel will
deploy the old code without them.

In PowerShell, in the project root
(`E:\factory-traffic-bay-interlock\factory-traffic-bay-interlock`):

```powershell
git status
git add .
git commit -m "Add Render + Vercel deployment config for live demo"
git push
```

Check on GitHub that `render.yaml` is visible at the top level of the
repo before continuing.

---

## Step 1 — Deploy the backend on Render

1. Go to https://dashboard.render.com and click **Sign up** (or
   **Log in**). Choose **Continue with GitHub** and sign in with your
   GitHub account. Allow Render to access your repositories when it asks.
2. On the Render dashboard, click **New +** (top right) → **Web Service**.
3. If Render asks which repositories it can see, choose
   **factory-traffic-bay-interlock** (or "All repositories"), then
   click the repo name in the list.
4. Fill in the service settings:
   - **Name:** `factory-traffic-bay-interlock`
   - **Region:** Singapore (closest to Bangladesh)
   - **Branch:** `main`
   - **Root Directory:** `backend`
   - **Runtime:** Python 3
   - **Build Command:**
     `pip install -r requirements.txt && python manage.py migrate`
   - **Start Command:**
     `gunicorn config.wsgi --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120`
   - **Instance Type:** Free
   - If Render offers "Use render.yaml / Blueprint" instead, you can
     use that — it fills in the same values from `render.yaml`. Either
     way, check the Build and Start commands match the two lines above.
5. Scroll to **Environment Variables** and add / check these:
   - `DJANGO_DEBUG` = `False`
   - `DJANGO_SECRET_KEY` = click **Generate** (Render makes a random
     one). Never paste a real secret key into the repo or the form.
   - `DJANGO_ALLOWED_HOSTS` =
     `factory-traffic-bay-interlock.onrender.com`
     (if your Render service gets a different hostname, use that one
     instead — it is shown at the top of the service page after deploy).
   - `CORS_ALLOWED_ORIGINS` =
     `http://localhost:5173,http://127.0.0.1:5173`
     (the backend also allows any `https://*.vercel.app` origin, so
     you do not need to add your Vercel URL here.)
   - `PYTHON_VERSION` = `3.12.0`
6. Click **Create Web Service** (or **Deploy**). Wait for the build —
   the first build takes 2–5 minutes. Watch the log: it should end
   with the server starting and no Python traceback.
7. Your backend URL is shown at the top of the service page, e.g.
   `https://factory-traffic-bay-interlock.onrender.com`
   Test it in your browser (wait ~50 seconds on the first load — the
   free tier sleeps after inactivity, see below):
   - `https://factory-traffic-bay-interlock.onrender.com/api/health`
     → should show `{"status": "ok", "service": "factory-traffic-bay-interlock"}`
   - `https://factory-traffic-bay-interlock.onrender.com/api/junctions/`
     → should show a JSON list with Junction A
   - If either one shows an error, see Troubleshooting below before
     doing the frontend.

**Render free-tier notes (expected, not bugs):**
- The service **sleeps after ~15 minutes with no traffic**. The first
  visit after sleeping takes about 50 seconds to wake up, then it is
  fast. Tell the evaluator this in the README if they open it cold —
  or just open the health URL yourself once before sharing the link.
- **SQLite on Render free tier is ephemeral.** The database file lives
  on the service's disk and is wiped on redeploy/restart. Junction A
  is re-seeded automatically on startup, so the console always starts
  from a clean Junction A. Queues, junctions you created (e.g.
  Junction B/C), and audit history will reset — that is expected for
  this demo, not a bug. A paid Render disk or PostgreSQL would be
  needed for permanent data (see README section 5, next step 4).

---

## Step 2 — Deploy the frontend on Vercel

1. Go to https://vercel.com and click **Sign Up** (or **Log In**).
   Choose **Continue with GitHub** and sign in with the same GitHub
   account.
2. On the Vercel dashboard, click **Add New… → Project**.
3. Find **factory-traffic-bay-interlock** in the Import Git Repository
   list and click **Import**. (If it is not listed, click **Adjust
   GitHub App Permissions** and allow Vercel to see that repo.)
4. On the Configure Project page, set these — this is the step people
   get wrong, so check each one:
   - **Framework Preset:** Vite (Vercel usually detects this itself)
   - **Root Directory:** click **Edit** and choose `frontend`
     (not the repo root — the React app lives in `frontend/`)
   - **Build Command:** `npm run build`
   - **Output Directory:** `dist`
   - **Install Command:** `npm install`
   - The `frontend/vercel.json` in the repo already contains these
     values, but the dashboard settings above are what Vercel uses.
5. Open **Environment Variables** on the same page and add one:
   - **Name:** `VITE_API_URL`
   - **Value:** your Render backend URL **+ `/api`**, e.g.
     `https://factory-traffic-bay-interlock.onrender.com/api`
     (use your real Render hostname from Step 1, step 7 — do not
     copy the example if yours differs. No trailing slash.)
   - Make sure it applies to **Production**.
   - **Why this matters:** Vite bakes `VITE_API_URL` into the built
     files. If you deploy without it, the site will try
     `http://127.0.0.1:8000/api` — your own computer — and every visitor
     will see "Backend offline". If you set it later, you must
     **Redeploy** for it to take effect.
6. Click **Deploy**. Wait 1–3 minutes. Vercel gives you a URL like:
   `https://factory-traffic-bay-interlock.vercel.app`
   (the exact name may differ — Vercel may add a suffix. Use the URL
   Vercel shows you.)
7. Open that URL. It may take ~50 seconds on the very first load
   while Render wakes up — wait, then refresh once. You should see
   the Operator Console with Junction A, NS_GREEN, and queues at 0.
8. Test it properly, as an evaluator would:
   - Click **TRUCK** (Vehicle type) → **NORTH** → **Vehicle arrived**
     → the NORTH queue should go to 1 and the NS score should rise.
   - Click **Concurrent Stress Test** → the result line should show
     `final mode: EMERGENCY` (or AUTOMATIC after it settles) and
     queues N/E/W above 0.
   - Click **Create junction**, type a name, click the button → the
     new junction should appear in the Select buttons.
   - If any of these show "Backend offline or unreachable" or a red
     error banner, see Troubleshooting below.

---

## Step 3 — Paste the demo URL into the CSI form

Open the assessment form at https://forms.gle/zY9kpEBvTmMWEZt69
(signed in as ferdaws746@gmail.com) and fill in:

- **GitHub Repository URL:**
  `https://github.com/Ferdaus20/factory-traffic-bay-interlock`
- **Project Zip File:** upload `factory-traffic-bay-interlock.zip`
  (make it with `git archive -o factory-traffic-bay-interlock.zip HEAD`
  from the project root, after the Step 0 push)
- **Live Demo / Deployed URL:** the Vercel URL from Step 2, step 6,
  e.g. `https://factory-traffic-bay-interlock.vercel.app`
- **API Documentation / Postman Collection Link:**
  `https://github.com/Ferdaus20/factory-traffic-bay-interlock/blob/main/postman/CSI_Factory_Traffic_Bay_Interlock.postman_collection.json`

Then submit and keep the confirmation screenshot.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `https://…onrender.com/api/health` shows an error / "Application failed to respond" | Build failed, or migrations did not run | In Render, open the service → **Logs**. Look for the last error. Common: `DJANGO_ALLOWED_HOSTS` does not include your Render hostname; or the Build Command is missing `python manage.py migrate`. Fix the setting, then **Manual Deploy → Deploy latest commit**. |
| Frontend shows "Backend offline or unreachable" | `VITE_API_URL` missing or wrong, or Render is asleep | First wait 60 seconds and refresh (Render waking up). If it still fails, in Vercel go to **Settings → Environment Variables**, check `VITE_API_URL` is exactly `https://<your-render-host>/api` with no trailing slash, then **Deployments → ⋯ → Redeploy**. |
| Browser console says CORS / "blocked by CORS policy" | The frontend is not on a `*.vercel.app` domain | The backend allows `https://*.vercel.app` only. If you put the frontend on a custom domain, add that exact origin to `CORS_ALLOWED_ORIGINS` in Render (comma-separated) and redeploy the backend. |
| `DisallowedHost` / "Invalid HTTP_HOST" on Render | `DJANGO_ALLOWED_HOSTS` wrong | Set it in Render to your exact Render hostname (no `https://`, no trailing slash), e.g. `factory-traffic-bay-interlock.onrender.com`, then redeploy. |
| Frontend still points at `localhost:8000` after you set `VITE_API_URL` | Vite bakes the value in at build time | Setting the variable is not enough — you must **Redeploy** in Vercel after adding it. |
| Junction B / history disappeared after a Render redeploy | SQLite is ephemeral on the free tier | Expected (see Step 1 notes). Junction A is re-seeded on startup. Do not treat it as a bug. |
| Vercel build fails with "vite: not found" / module errors | Root Directory is the repo root, not `frontend` | In Vercel **Settings → General → Root Directory**, set it to `frontend`, then redeploy. |
| Render build is very slow the first time | Normal | First build installs Django/DRF/gunicorn and runs migrations — 2–5 minutes is normal. Later deploys are faster. |
