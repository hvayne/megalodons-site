# Going live: GitHub, Cloudflare Pages and the admin page

Everything that goes to GitHub is this one folder: `~/megalodons/web`.
Private things stay outside it and are never uploaded: the database dump with customer data
(`~/megalodons/export/`), the Magento export, the old scripts and the `.venv` folder.
`dist/` (the built site) and `.cache/` are also left out on purpose: Cloudflare builds them itself.

The folder is already a git repository with one commit ("first save"), so you only need to upload it.

---

## Part 1. Upload to GitHub (about 10 minutes, once)

1. Sign in at https://github.com (create a free account if you don't have one).
2. Create an empty repository: https://github.com/new
   - Repository name: `megalodons-site`
   - Choose **Private**
   - Do **not** tick "Add a README" or anything else, then press **Create repository**.
3. Install the GitHub command-line helper and sign in (a browser window opens, press Authorize):
   ```bash
   brew install gh
   ```
   ```bash
   gh auth login --web --git-protocol https
   ```
4. Tell the admin page which repository it edits. Replace `YOUR-NAME` with your GitHub username:
   ```bash
   cd ~/megalodons/web && sed -i '' 's#GITHUB_USER/#YOUR-NAME/#' static/admin/config.yml && git commit -am "Connect admin page to GitHub"
   ```
5. Upload:
   ```bash
   cd ~/megalodons/web && git remote add origin https://github.com/YOUR-NAME/megalodons-site.git && git push -u origin main
   ```
   Refresh the GitHub page: you should see `content`, `static`, `build.py` and the rest.

**Later uploads** (only if you change files on your Mac; edits made in the admin page go to GitHub by themselves):
```bash
cd ~/megalodons/web && git pull && git add -A && git commit -m "Describe the change" && git push
```
Always `git pull` first, so you have the owner's latest edits.

---

## Part 2. Publish with Cloudflare Pages (about 10 minutes, once)

1. Sign in at https://dash.cloudflare.com (free account is enough).
2. Go to **Workers & Pages** → **Create** → choose the **Pages** tab → **Connect to Git**.
   (If it offers a "Worker" first, look for "Looking to deploy Pages? Get started" and use that.)
3. Connect your GitHub account. When GitHub asks which repositories Cloudflare may see,
   choose **Only select repositories** → `megalodons-site`.
4. Pick `megalodons-site` and fill in the build settings exactly like this:
   - Project name: `megalodons` (this becomes `megalodons.pages.dev`; any free name works)
   - Production branch: `main`
   - Framework preset: **None**
   - Build command: `pip install -r requirements.txt && python build.py`
   - Build output directory: `dist`
   - Root directory: leave empty
5. Press **Save and Deploy**. The first build takes about 3–5 minutes (it resizes all the photos).
6. Open the address Cloudflare shows, e.g. `https://megalodons.pages.dev`. That's the live preview.

From now on, every change saved to GitHub (by you or by the admin page) rebuilds the site
automatically in a few minutes. The free plan allows 500 builds a month.

**The real domain (megalodons.eu) is not touched by any of this.** Pointing the domain at Cloudflare
is a separate step for when you and the owner are happy with the preview.

---

## Part 3. The owner's admin page

The editor lives at `https://megalodons.pages.dev/admin/` (later `https://megalodons.eu/admin/`).
It signs in with a GitHub "access token": a long password that only allows editing this one repository.

**Once, for whoever will edit:**
1. They need a GitHub account. If it's not your account, invite them:
   GitHub → `megalodons-site` → Settings → Collaborators → Add people.
2. Create the token: https://github.com/settings/personal-access-tokens/new
   - Token name: `megalodons admin`
   - Expiration: choose the longest offered (up to a year) and put a reminder in the calendar to renew it
   - Repository access: **Only select repositories** → `megalodons-site`
   - Permissions → Repository permissions → **Contents: Read and write** (leave everything else as is)
   - Press **Generate token** and copy it (it is shown only once).
   If the repository is under your account and the owner uses their own GitHub account, they create the token
   while signed in as themselves, after accepting your invitation.
3. Open `/admin/`, press **Sign In Using Access Token**, paste the token. The browser remembers it.

**Everyday editing:**
- **Товары** – change price, old price (shows as a discount), "В наличии", photos (drag to reorder, first is the main one), texts, categories.
  Untick "Показывать на сайте" to hide a product without deleting it.
- **Категории**, **Страницы** (О нас) and **Настройки сайта** (phone, slogan, banner photo) work the same way.
- Press **Save**. The change appears on the site 2–5 minutes later.
- Every save is kept in GitHub's history, so any mistake can be undone.

**Try it on your Mac first (optional):** in Chrome or Edge, run `cd ~/megalodons/web && ../.venv/bin/python build.py --serve`,
open http://localhost:8000/admin/ and choose **Work with Local Repository**, then pick the `web` folder.
Changes are written to the files on your Mac; upload them with the "Later uploads" command above.
