# Customer Feedback Review

An academic prototype for an analyst reviewing synthetic customer feedback. It supports CSV intake, rating checks, Gemini draft analysis, and a recorded human review decision.

## Cloud design

- Streamlit Community Cloud runs the web interface.
- Neon PostgreSQL stores feedback, drafts, and decisions.
- GitHub Actions runs the reporting script on Mondays at 8 AM America/New_York.
- Both the app and the scheduled job use the same DATABASE_URL.

The repository alone is not the live application. Follow START_HERE.md to configure and verify the deployment, then record the verified Streamlit URL in the submission.

## Human decision

New and imported reports begin as Pending review. The reviewer compares the draft with its sources, enters a name, confirms review, and selects Approve report or Reject report. Sharing is manual. No scheduled workflow approves or distributes reports.

## Hardening

The intake code trims surrounding whitespace in response IDs and batch IDs. Duplicate IDs within a batch reject the entire import, including collisions with existing saved IDs. Ratings and comment wording are preserved. Schema, source ID, quotation, and source fingerprint checks support the review.

These controls do not prove that an AI explanation is accurate or find every repeated comment under different IDs. The reviewer-name field does not authenticate a person's identity. The public demonstration is for synthetic data, not actual organizational approvals.

## Configuration

Set DATABASE_URL and GEMINI_API_KEY in Streamlit secrets and GitHub Actions repository secrets. Keep actual credentials out of code, screenshots, and the repository. .streamlit/secrets.example.toml contains placeholders only.

The existing Gemini model is the default. GEMINI_MODEL may override it; use the same model configuration for both app and runner if making a change.

## Files

- app.py: Streamlit interface.
- database.py: shared feedback storage and duplicate gate.
- report_storage.py: draft storage, source verification, and review decisions.
- ai_report.py: Gemini prompt, schema, and source validation.
- scheduled_report_cloud.py: routine for eligible saved batches.
- .github/workflows/weekly-report.yml: weekly and manual cloud triggers.
- .github/workflows/test.yml: disposable PostgreSQL integration checks.
- examples/: synthetic inputs and the original saved Gemini draft.

## Test and deployment status

The preparation environment passed seven checks for ID normalization and AI output validation. Fifteen database integration checks await the GitHub test workflow. Test cloud storage should pass all 22 checks before live verification. No real Gemini request or Neon connection was made during preparation. See Cloud_Test_Results.txt and START_HERE.md for the remaining verification.

## Cost and availability

The selected hosting setup uses free plans within their usage limits. Gemini continues using the existing account and key. API quotas, free-service hibernation, scheduling delays, and resource limits remain operational constraints. Measured time savings and financial ROI are unverified.

## Development Contributions and AI Usage

This project was developed through a combination of independent coding, hands-on technical implementation, and AI-assisted development.

My contributions included:

* Defining the project scope, system requirements, and application workflow.
* Independently writing portions of the application’s code.
* Configuring the development environment and installing required dependencies.
* Configuring Streamlit to run the application.
* Integrating the Gemini API to analyze customer feedback and generate structured summaries.
* Configuring PostgreSQL and establishing database connectivity.
* Implementing automated reporting workflows and human approval controls.
* Integrating system components, testing functionality, and resolving technical issues.
* AI was used as a supplementary development tool to assist with debugging, troubleshooting, code generation, and the implementation of more complex functionality. While AI provided technical guidance and coding assistance, I remained responsible for the hands-on implementation, system configuration, design decisions, and functional testing of the application.
