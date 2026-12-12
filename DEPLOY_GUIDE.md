# From zero to a live link: run it, put it on GitHub, deploy it

You do not need to understand everything here. Follow the steps in order and tick them off. Windows is assumed.

---

## Part 0: Do NOT mix this with your practice folder

Your practice folder `data-cleaning-agent` already has its own `agent` folder (the one you wrote by hand). This project also has an `agent` folder, and mixing the two will break both.

1. In File Explorer, **rename your old folder** to `my-practice-code`. Keep it. It is your learning history.
2. Unzip `data-cleaning-agent.zip` into a **new** location, for example `D:\`. You will get a fresh `D:\data-cleaning-agent` folder.
3. Open that folder in VS Code (File, Open Folder).

---

## Part 1: Run it on your computer first

In the VS Code terminal (Terminal, New Terminal):

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Then run the tests. All three should print only `PASS ...` lines:

```
python samples/make_messy_data.py
python tests/test_core.py
python tests/test_checks.py
python tests/test_lessons.py
python tests/test_excel_io.py
python tests/test_ui_logic.py
python tests/test_app_smoke.py
```

Now start the app:

```
streamlit run app.py
```

Your browser opens at `http://localhost:8501`. Try this path:

1. Click **Try it with sample data**.
2. In tab 1, click **Scan for problems**.
3. In tab 2, click **Apply safe fixes only**, then open a problem, choose an action and read the **Preview**, and click **Apply my decisions**. Try **Undo last step** too.
4. In tab 3, look at the quality score chart and download the report.
5. Switch the sidebar to **Learning** mode and look at the new **4 · Learn** tab.

**If anything looks wrong or crashes, STOP here and send me:** (a) what you clicked, (b) the red error text from the terminal or the browser, (c) a screenshot if it is a layout problem. Fix bugs before deploying.

To stop the app, click in the terminal and press `Ctrl + C`.

### Local mode: connect your own Excel file

Instead of `streamlit run app.py`, **double-click `run_local.bat`** (Mac/Linux: run `./run_local.sh`). The sidebar then says "Local mode", and a new box appears: **"Or open a file straight from this computer"**. In Windows, right-click your file, choose **Copy as path**, and paste it there. Then:

1. Scan, review problems, fix cells. Use the **Dataset map** and **Open the problems in Excel** (tab 2) to see where each problem is.
2. In tab 3, under **Save into your file on this computer**, choose "Save as a new file" (safe) or "Overwrite" (a backup is made first, and the file must be closed in Excel).

The hosted (online) version never shows this box. That is on purpose: a public website must not be able to read or write files.

---

## Part 2: Put the project on GitHub

GitHub is a website that stores your code. Streamlit's hosting reads your app from there.

**One-time setup**

1. Create a free account at **github.com**.
2. Install Git from **git-scm.com** (keep all the default options).
3. Close and reopen VS Code, then check in the terminal: `git --version`
4. Tell Git who you are (use your own name and the email of your GitHub account):

```
git config --global user.name "Your Name"
git config --global user.email "you@example.com"
```

**Create the empty repository on GitHub**

1. On github.com click the **+** at the top right, then **New repository**.
2. Name it `data-cleaning-agent`. Choose **Public**.
3. Do **not** tick "Add a README" or any other box. Click **Create repository**.
4. GitHub shows a page with a URL like `https://github.com/YOUR-USERNAME/data-cleaning-agent.git`. Copy that URL.

**Upload your project** (in the VS Code terminal, inside the project folder):

```
git init
git add .
git commit -m "Data Cleaning Agent: first version"
git branch -M main
git remote add origin https://github.com/YOUR-USERNAME/data-cleaning-agent.git
git push -u origin main
```

Replace `YOUR-USERNAME` with your real GitHub username. A browser window may pop up asking you to log in. Allow it.

Refresh the GitHub page. You should see your files. The `.venv` folder must **not** be there. The included `.gitignore` file keeps it out.

**Common problems**

| Message | What to do |
|---|---|
| `git is not recognized` | Git is not installed yet, or VS Code needs a restart |
| `remote origin already exists` | Run `git remote remove origin`, then the `remote add` line again |
| `failed to push` / `rejected` | You ticked "Add a README" earlier. Delete the repo on GitHub and create it again, empty |
| Asked for a password | GitHub no longer accepts account passwords here. Use the browser login pop-up |

---

## Part 3: Deploy on Streamlit Community Cloud (free)

1. Go to **share.streamlit.io** and click **Continue with GitHub**. Allow access.
2. Click **Create app** (or **New app**), then choose to deploy from an existing GitHub repo.
3. Fill in:
   - **Repository:** `YOUR-USERNAME/data-cleaning-agent`
   - **Branch:** `main`
   - **Main file path:** `app.py`
4. Click **Advanced settings** and pick **Python 3.11** (or newer) from the Python version list.
5. Click **Deploy**.

The first build takes a few minutes. You will see logs scrolling. When it finishes, your app opens at a link like `https://something.streamlit.app`.

The button names may be slightly different when you do this, because the site is updated now and then. The idea stays the same: pick the repo, set the main file to `app.py`, choose the Python version, deploy.

**After it is live**

- Every time you run `git add .`, `git commit -m "..."`, `git push`, the live app updates by itself.
- Free apps go to sleep when nobody uses them. Visitors see a "wake up" button. That is normal.
- If the app shows an error, open **Manage app** (bottom right) to read the logs. Send me the red text.

### Checklist after deploying

- [ ] The link opens without an error
- [ ] "Try it with sample data" works
- [ ] Scan finds around 12 issues in the sample
- [ ] The downloads work (xlsx, py, csv)
- [ ] You can upload a small CSV of your own and scan it
- [ ] Put the live link at the top of your README, in your resume, and on LinkedIn

---

## Important: privacy on the hosted version

A public hosted app runs on someone else's server. **Never upload private or sensitive data to it.** Say this clearly in your portfolio: the hosted app is a demo for sample data. For real company data, people run it on their own computer with `streamlit run app.py`, where nothing leaves the machine. That split is a real design decision. Mention it in interviews.

## Optional later: turn on AI commentary

Cleaning never needs an AI. If you want AI explanations later:

1. In `requirements.txt`, remove the `#` in front of `anthropic>=0.40`.
2. On Streamlit Cloud open your app's **Settings, Secrets** and add: `ANTHROPIC_API_KEY = "your-key"`
3. Never type a key into a code file or commit it to GitHub.
4. In the app's sidebar, choose "Schema only" under AI commentary.

AI is optional, and the app works fully without it.
