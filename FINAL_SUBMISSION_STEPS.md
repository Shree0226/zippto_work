# Final submission steps — follow in order

## A. Create the public GitHub repository

1. Extract `Zippto_Night_Owl_GitHub_Ready.zip` on your computer.
2. Go to https://github.com/new and create a repository named `zippto-night-owl`.
3. Set visibility to **Public**. Do not initialise with a README (the project already has one).
4. Easiest route: open GitHub Desktop → File → Add Local Repository → choose the extracted `zippto_work` folder → Publish repository → ensure **Keep this code private** is unchecked.
5. Wait for the upload to finish. Confirm the repository page shows `README.md`, `analysis`, `sql`, `frontend`, `reports` and `screenshots`.

If GitHub Desktop is not installed, use the GitHub repository page → Add file → Upload files and drag the extracted project files/folders into the page. The raw 36 MB `orders.csv` is intentionally omitted from the GitHub-ready pack; `source_data.zip` is included and the analysis script extracts it automatically.

## B. Deploy the live dashboard on Vercel

1. Go to https://vercel.com/new and sign in with GitHub.
2. Import the public `zippto-night-owl` repository.
3. Set **Root Directory** to `frontend`.
4. Framework Preset: **Other**.
5. Build Command: leave blank. Output Directory: `.`.
6. Click Deploy.
7. Open the generated URL in an incognito/private browser. Confirm all seven navigation pages load and the City, Hour Band, Week and Experiment controls respond.

The dashboard is static. It does not need FastAPI, a server process, database credentials or login.

## C. Prepare the three links for AccioJob

- **GitHub repository:** `https://github.com/YOUR-USERNAME/zippto-night-owl`
- **Live dashboard:** copy the Vercel URL after deployment.
- **Report:** open `reports/Zippto_Night_Owl_Business_Report.pdf` in the public GitHub repository and copy its file URL. The PDF is in the repo. The separate one-page CFO memo is `reports/Zippto_CFO_Memo.pdf`.

Paste those three links into the AccioJob submission form. Do not submit until the Vercel URL opens without login.

## D. Three-line project description for the submission form

Zippto Night Owl is a business intelligence project that cleans and analyses 16 weeks of grocery delivery data to evaluate late-night demand, unit economics, customer repeat behaviour and a free-delivery experiment. The analysis uses Python, Pandas, statistical testing and reproducible SQL, with a custom dark-themed interactive dashboard and an evidence-led CFO recommendation. The findings show an 85.72% night repeat rate and a 14.85% order-frequency lift from free delivery, but fully loaded night contribution remains negative at ₹25.62 per order, so the recommendation is to improve night density before scaling incentives.

## E. Walkthrough reminder

Use `docs/Walkthrough_20_Minutes.md`. Be precise that +14.85% is an order-frequency lift, not a profit lift; conversion difference is not significant (p=0.377); night fully loaded CM is −₹25.62/order after fixed store-night costs.
