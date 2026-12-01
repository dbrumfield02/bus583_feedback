# Publish the feedback prototype using free hosting

This is a separate cloud version of the existing project. Keep the Windows BUS583_Feedback folder as your working local copy and backup. Upload this folder's contents to GitHub; do not replace your local SQLite files with these cloud storage modules.

## What each service does

| Service | Purpose | Selected plan |
| --- | --- | --- |
| GitHub | Holds the code and runs the scheduled Python job | Public repository with standard GitHub-hosted Actions runners |
| Neon | Keeps feedback, drafts, and decisions in one shared PostgreSQL database | Free |
| Streamlit Community Cloud | Runs the browser interface at a public URL | Free |
| Gemini | Generates the draft through the existing API connection | Existing account and API key; keep its free-tier configuration |

These hosting choices are intended to stay within free allowances. No paid hosting plan, database upgrade, or new API billing is required for this setup. Free quotas and availability limits still apply. Your professor uses the Streamlit URL; the professor does not need accounts with these services or software installation.

## 1 Create the GitHub repository

1. Open https://github.com/new while signed into your GitHub account.
2. Repository name: bus583-feedback.
3. Description: Academic customer feedback review prototype with drafting, scheduling, and human approval.
4. Select Public. The application source and supplied synthetic examples will be visible publicly. The real API key and database connection will be stored in secret settings, not in the repository.
5. Select Add a README file, then Create repository.
6. Copy the repository URL. It will have the form https://github.com/YOUR-USERNAME/bus583-feedback.

## 2 Upload the cloud files

1. Extract BUS583_Cloud_Deployment.zip.
2. Open the extracted BUS583_Cloud_Deployment folder.
3. In the GitHub repository, choose Add file, then Upload files.
4. Drag the contents of the extracted folder into GitHub. Include the .github and .streamlit folders. Upload the files and folders themselves, not the ZIP and not an extra outer folder.
5. Commit the upload to the default branch, normally main.
6. At the repository root, confirm that app.py, database.py, report_storage.py, ai_report.py, scheduled_report_cloud.py, and requirements.txt are visible.
7. Open Actions and check Test cloud storage. It should run the 22 checks against a disposable PostgreSQL database. We need a successful result before continuing with live verification. If it fails, keep the error output and have the code corrected.

The real database and API key are not used by this test workflow. Its displayed database password is a disposable test-container password, not a production credential.

## 3 Create the free cloud database

1. Open https://neon.com and create an account or sign in.
2. Choose the Free plan and create a project named bus583-feedback. Leave standard project defaults unless the interface requires a selection.
3. Open Connect for the project and copy its PostgreSQL connection string. A pooled connection is suitable for the app's short transactions. Keep the full security parameters provided by Neon.
4. Keep this connection string private. It contains a database password. Do not paste it into ChatGPT, a public code file, a screenshot, or your recording.

Neon supplies the shared database. You do not need to upload the local feedback.db or manually create tables; the app initializes the two tables.

## 4 Add the two GitHub secrets

In the repository, open Settings, then Secrets and variables, then Actions. Add these repository secrets using New repository secret:

- DATABASE_URL: the full Neon connection string.
- GEMINI_API_KEY: your existing Gemini API key.

The workflow uses these privately. No actual secret values belong in the YAML files.

## 5 Deploy the Streamlit app

1. Open https://share.streamlit.io and sign in or create a Community Cloud account connected to your GitHub account.
2. Choose Create app and select the bus583-feedback repository.
3. Select the default branch containing the uploaded files, normally main.
4. Main file path: app.py.
5. Open Advanced settings. Select Python 3.12 and add these root-level secrets with your real values:

```toml
DATABASE_URL = "YOUR_FULL_NEON_CONNECTION_STRING"
GEMINI_API_KEY = "YOUR_EXISTING_GEMINI_API_KEY"
```

6. Deploy the app. Keep the resulting https://...streamlit.app URL.
7. Set the app's sharing access to public if it is not already public. Public access lets viewers open the URL without a Streamlit account.

The secret values must be the same in Streamlit and GitHub Actions, so both processes use the same database and API account. GEMINI_MODEL is optional; the existing model remains the default. If changing the model, configure the same model on both services and test it before claiming successful generation.

## 6 Put the existing worked example in the live app

1. Open the live Streamlit URL.
2. Upload examples/synthetic_feedback_build6.csv, preview it, and click Save batch.
3. Select SYNTHETIC_DEMO_01. Check 25 entries, 8 low ratings, 5 missing ratings, and 0 invalid ratings.
4. Expand Restore a previously downloaded draft, upload examples/original_gemini_draft.json, and click Check and save imported draft.
5. Confirm it is saved as Pending review. It is an imported copy of the real earlier Gemini output, not a newly generated response.

The professor will then have an example to inspect immediately. You remain responsible for reviewing any draft before approval. Repeated setup attempts should select an already saved batch rather than uploading identical IDs again.

## 7 Verify the cloud routine

1. In the live app, upload examples/capstone_demo.csv and click Save batch. Select CAPSTONE_DEMO_01. Expect 3 entries, 1 low rating, 1 missing rating, and 0 invalid ratings. Leave this batch without a report.
2. In GitHub Actions, select Weekly feedback report, then Run workflow.
3. Leave check_only selected and set batch_id to CAPSTONE_DEMO_01. Run it. The log should show READY for that batch and CHECK ONLY, with no Gemini request.
4. Run the same workflow again with check_only unselected and the same batch ID. This permits actual Gemini generation.
5. Confirm a new SAVED entry with status=Pending review and no failure for that batch.
6. Refresh the public app and select CAPSTONE_DEMO_01. The new pending draft should be visible from the same shared database.

This tests the cloud workflow with its manual trigger. The weekly clock trigger is configured for Mondays at 8 AM America/New_York. Do not describe a manual workflow test as a completed clock-triggered run. A new timed cloud test can be arranged separately before the defense if needed. GitHub can delay scheduled jobs, so 8 AM is the target trigger time, not a guaranteed delivery instant.

## 8 Verify the live hardening and review controls

- Upload examples/build7_trap.csv to the live app and click Save batch. The duplicate should be rejected; the total saved record count should not increase because of that import.
- Inspect a pending draft against its source comments. Approval still requires a reviewer name and review confirmation. Nothing in the cloud workflow approves or shares a report.
- Check the public URL from a signed-out browser or another device. Confirm the worked example can be viewed without an account.
- After confirming cloud operation, disable the old Windows scheduled task to avoid keeping a second, separate reporting routine active. Keep the local source files and historic evidence.

## What changed for deployment

database.py and report_storage.py now connect to PostgreSQL through DATABASE_URL rather than reading a local SQLite file. The ID normalization, entire-import rejection, source fingerprint, pending status, and human review requirements are retained. app.py handles the cloud storage errors and displays the saved results. ai_report.py retains the supplied prompt, schema, and checks. scheduled_report_cloud.py replaces the Windows-specific path check and is run by GitHub Actions.

The cloud database begins empty. The example restoration steps copy synthetic data into it; they do not migrate or erase the Windows database.

## Verification status

Seven non-database checks passed in the preparation environment. Fifteen PostgreSQL integration checks are provided but could not run there because local database server sockets were unavailable. The Test cloud storage workflow runs all 22 checks using PostgreSQL on GitHub. Live Neon connectivity, Gemini generation, public access, and the shared-database routine still require the deployment checks above. No live URL has been created by this ZIP.

## Limits to state in the defense

- Free Streamlit apps can hibernate after inactivity; a viewer may need to click the wake button. The shared database keeps the records independently of the app's local files.
- Neon's Free plan has compute and storage limits. Check its usage dashboard and retain exports of important drafts.
- Public-repository scheduled GitHub workflows can be disabled after 60 days of repository inactivity and may run later than their target time. The owner must monitor the workflow.
- Gemini can be unavailable or restricted by quota. A failed run should leave the batch eligible and must not produce an approved report.
- The reviewer-name field records a name, not a verified identity or organizational role. This public academic demo uses synthetic data. Authentication and authorization are future work before using real customer data or real business approvals.
- Exact IDs and quotations do not prove correct interpretation. The D020 example remains evidence for keeping human review.

## Official references checked

- Streamlit public access: https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app
- Streamlit free hosting: https://docs.streamlit.io/deploy/streamlit-community-cloud
- Streamlit local storage warning: https://docs.streamlit.io/develop/concepts/connections/connecting-to-data
- Streamlit secrets: https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management
- Neon Free plan: https://neon.com/pricing
- Neon Python connection: https://neon.com/docs/guides/python
- GitHub Actions billing: https://docs.github.com/en/actions/concepts/billing-and-usage
- GitHub timezone-aware schedule syntax: https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#onschedule
