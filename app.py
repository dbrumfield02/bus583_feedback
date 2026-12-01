#Purpose: Run the streamlit page and connect the analyst's actions to the rest of the program
#Functions:
#           1) Display the page (Title, explanation, upload control, and buttons)
#           2) Handle CSV input (Read uploaded files, check its required columns, and show a preview)
#           3) Show saved feedback (let analyst choose a batch and see rating flags and counts)
#           4) Start report generation
#           5) Support human review

#Import resources
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
import pandas as pd
import streamlit as st
from google.genai import errors

from ai_report import (
    DraftAnalysis, MODEL_NAME, generate_ai_draft, validate_against_source,
)
from database import (
    DatabaseError, DuplicateFeedbackError, initialize_database, load_feedback, save_feedback,
)
from report_storage import (
    initialize_report_storage, load_reports, record_decision,
    save_report_draft, source_fingerprint,
)


FEEDBACK_COLUMNS = ["response_id", "batch_id", "rating", "feedback"]
SUGGESTED_TIMING = (
    "Run once a week after the batch is ready. "
    "Review the draft within one business day and before finalization."
)


def classify_rating(value):
    if value is None or str(value).strip() == "":
        return "Missing rating"
    try:
        rating = Decimal(str(value).strip())
    except InvalidOperation:
        return "Invalid rating"
    if not rating.is_finite() or rating not in (1, 2, 3, 4, 5):
        return "Invalid rating"
    return "Low rating" if rating <= 2 else "No rating flag"


def make_packet(batch_id, records, counts, analysis, model, method):
    return {
        "batch_id": batch_id,
        "model": model,
        "method": method,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_hash": source_fingerprint(batch_id, records),
        "source_records": records,
        "input_counts": counts,
        "suggested_timing": SUGGESTED_TIMING,
        "analysis": analysis,
    }


def check_imported_draft(data, batch_id, records):
    if not isinstance(data, dict):
        raise ValueError("Choose a JSON draft downloaded from the earlier app.")
    if data.get("batch_id") != batch_id:
        raise ValueError("The imported draft belongs to a different batch.")
    if not isinstance(data.get("source_records"), list):
        raise ValueError("The imported draft is missing its source records.")
    expected = source_fingerprint(batch_id, records)
    imported = source_fingerprint(batch_id, data["source_records"])
    if imported != expected:
        raise ValueError("The imported source records differ from the selected batch.")
    draft = DraftAnalysis.model_validate(data.get("analysis"))
    validate_against_source(draft, records)
    return draft.model_dump()


st.set_page_config(page_title="Feedback Review Prototype")
st.title("Customer Feedback Review")
st.caption("Academic prototype using synthetic feedback.")

try:
    initialize_database()
    initialize_report_storage()
except DatabaseError as error:
    st.error(str(error))
    st.stop()

st.subheader("Preview feedback")
uploaded_file = st.file_uploader("Choose a synthetic feedback CSV", type=["csv"])

if uploaded_file is not None:
    try:
        uploaded_file.seek(0)
        feedback = pd.read_csv(
            uploaded_file, dtype=str, keep_default_na=False, encoding="utf-8-sig"
        )
    except (pd.errors.EmptyDataError, pd.errors.ParserError, UnicodeDecodeError):
        st.error("The file could not be read. Check its CSV format and UTF-8 encoding.")
        st.stop()

    missing_columns = [c for c in FEEDBACK_COLUMNS if c not in feedback.columns]
    if missing_columns:
        st.error("Missing required columns: " + ", ".join(missing_columns))
        st.stop()
    if feedback.empty:
        st.warning("The file has column headings but no feedback rows.")
        st.stop()

    preview = feedback[FEEDBACK_COLUMNS].copy()
    preview["rating_flag"] = preview["rating"].apply(classify_rating)
    st.write(f"Rows loaded for preview: **{len(preview)}**")
    st.dataframe(preview, hide_index=True)
    st.info(
        "Uploading displays a preview. Use Save batch to store these records. "
        "Missing and invalid ratings stay as entered and are flagged for review."
    )

    if st.button("Save batch"):
        for column in ["response_id", "batch_id", "feedback"]:
            if feedback[column].str.strip().eq("").any():
                st.error(f"Nothing was saved. Some rows have an empty {column}.")
                st.stop()
        records_to_save = list(
            feedback[FEEDBACK_COLUMNS].itertuples(index=False, name=None)
        )
        try:
            save_feedback(records_to_save)
            st.success(f"Saved {len(records_to_save)} feedback entries.")
        except DuplicateFeedbackError:
            st.error(
                "Nothing was added. A response ID repeats within a batch, "
                "either in this file or in the database."
            )
        except (ValueError, DatabaseError) as error:
            st.error(f"The batch could not be saved: {error}")

st.divider()
st.subheader("Saved feedback")
try:
    saved_records = load_feedback()
except DatabaseError as error:
    st.error(f"The saved records could not be loaded: {error}")
    st.stop()

if not saved_records:
    st.info("No feedback has been saved yet.")
    st.stop()

saved_feedback = pd.DataFrame(saved_records, columns=FEEDBACK_COLUMNS)
st.write(f"Records stored in the database: **{len(saved_feedback)}**")
selected_batch = st.selectbox(
    "Choose a saved batch",
    options=sorted(saved_feedback["batch_id"].unique().tolist()),
)
batch_feedback = saved_feedback.loc[
    saved_feedback["batch_id"] == selected_batch
].copy()
batch_feedback["rating_flag"] = batch_feedback["rating"].apply(classify_rating)
counts = {
    "entries": len(batch_feedback),
    "low_ratings": int(batch_feedback["rating_flag"].eq("Low rating").sum()),
    "missing_ratings": int(batch_feedback["rating_flag"].eq("Missing rating").sum()),
    "invalid_ratings": int(batch_feedback["rating_flag"].eq("Invalid rating").sum()),
}

st.subheader("Selected batch checks")
st.caption("Valid ratings: whole numbers from 1 to 5. Low ratings: 1 or 2.")
columns = st.columns(4)
for column, label, count_key in zip(
    columns,
    ["Entries", "Low ratings", "Missing ratings", "Invalid ratings"],
    ["entries", "low_ratings", "missing_ratings", "invalid_ratings"],
):
    column.metric(label, counts[count_key])
st.dataframe(batch_feedback, hide_index=True)

batch_records = batch_feedback[FEEDBACK_COLUMNS].to_dict(orient="records")
current_hash = source_fingerprint(selected_batch, batch_records)
choice_key = "report_choice_" + current_hash

st.subheader("AI report draft")
st.caption("Suggested timing: " + SUGGESTED_TIMING)

if st.button("Run weekly report", type="primary"):
    try:
        with st.spinner("Preparing and checking the AI draft..."):
            analysis = generate_ai_draft(batch_records)
        packet = make_packet(
            selected_batch, batch_records, counts, analysis, MODEL_NAME, "Gemini API"
        )
        stored = save_report_draft(packet)
        st.session_state[choice_key] = stored["report_id"]
        st.success("Draft saved. Source ID and quotation checks passed.")
    except errors.APIError as error:
        if error.code == 503:
            st.error("Gemini is busy (503). Try again later or restore a saved draft below.")
        elif error.code == 429:
            st.error("Google returned a rate or quota restriction (429). Check AI Studio Rate Limit.")
        else:
            st.error(f"Gemini returned API error {error.code}.")
    except ValueError as error:
        st.error(f"The draft did not pass its checks: {error}")
    except DatabaseError as error:
        st.error(f"The draft could not be saved: {error}")
    except Exception as error:
        st.error(f"The request could not finish ({type(error).__name__}).")

with st.expander("Restore a previously downloaded draft"):
    st.write(
        "Choose the feedback_report_draft.json file downloaded from the earlier "
        "app. It will be checked and saved as a new Pending review report."
    )
    imported_file = st.file_uploader("Choose a saved draft JSON", type=["json"])
    if st.button("Check and save imported draft"):
        if imported_file is None:
            st.error("Choose a draft JSON file first.")
        else:
            try:
                imported_file.seek(0)
                imported_data = json.load(imported_file)
                analysis = check_imported_draft(
                    imported_data, selected_batch, batch_records
                )
                packet = make_packet(
                    selected_batch, batch_records, counts, analysis,
                    str(imported_data.get("model", "Not provided")),
                    "Imported draft",
                )
                packet["original_generated_at"] = imported_data.get("created_at")
                stored = save_report_draft(packet)
                st.session_state[choice_key] = stored["report_id"]
                st.success("Imported draft checked and saved as Pending review.")
            except (ValueError, TypeError, KeyError, UnicodeDecodeError) as error:
                st.error(f"The imported draft could not pass its checks: {error}")
            except DatabaseError as error:
                st.error(f"The imported draft could not be saved: {error}")

try:
    saved_reports = load_reports(selected_batch, current_hash)
except DatabaseError as error:
    st.error(f"Saved reports could not be loaded: {error}")
    st.stop()

if saved_reports:
    report_lookup = {report["report_id"]: report for report in saved_reports}
    if st.session_state.get(choice_key) not in report_lookup:
        st.session_state[choice_key] = saved_reports[0]["report_id"]

    report_id = st.selectbox(
        "Choose a saved report for this batch",
        options=list(report_lookup),
        format_func=lambda value: (
            f"{report_lookup[value]['created_at']} | "
            f"{report_lookup[value]['status']} | {value[:8]}"
        ),
        key=choice_key,
    )
    report = report_lookup[report_id]

    if report["status"] == "Approved":
        st.success("Approved report")
    elif report["status"] == "Rejected":
        st.error("Rejected report")
    else:
        st.warning("Pending review - this draft has not been approved.")

    st.caption("Saved: " + report["created_at"])
    if report["reviewer"]:
        st.write(f"**Reviewer:** {report['reviewer']}")
        st.write(f"**Decision recorded:** {report['decision_at']}")
        if report["decision_note"]:
            st.write("**Decision note:** " + report["decision_note"])

    st.write("**Draft summary**")
    for point in report["analysis"]["summary_points"]:
        st.write(f"- {point['text']} (Sources: {', '.join(point['response_ids'])})")

    source_comments = {
        row["response_id"]: row["feedback"] for row in report["source_records"]
    }
    for review in report["analysis"]["reviews"]:
        with st.expander(
            review["response_id"] + ": " + ", ".join(review["categories"]),
            expanded=True,
        ):
            st.write("**Original comment:** " + source_comments[review["response_id"]])
            st.write(
                "**AI suggests closer review:** "
                + ("Yes" if review["suggested_review"] else "No")
            )
            st.write("**Quoted evidence:** " + review["evidence"])
            st.write("**AI explanation:** " + review["reason"])
            st.write("**Uncertainty:** " + (review["uncertainty"] or "None identified by the AI."))

    st.info(
        "Automated checks verify source IDs and exact quotations. "
        "You still need to check whether the categories, flags, and summary "
        "accurately interpret the comments."
    )

    if report["status"] == "Pending review":
        with st.form("decision_" + report_id):
            reviewer = st.text_input("Reviewer name")
            confirmed = st.checkbox(
                "I reviewed the original comments, counts, AI suggestions, and summary."
            )
            note = st.text_area("Decision note (optional)")
            approve = st.form_submit_button("Approve report")
            reject = st.form_submit_button("Reject report")

        if approve or reject:
            try:
                record_decision(
                    report_id,
                    "Approved" if approve else "Rejected",
                    reviewer,
                    note,
                    review_confirmed=confirmed,
                )
            except (ValueError, DatabaseError) as error:
                st.error(str(error))
            else:
                st.rerun()

    export_data = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8")
    if report["status"] == "Approved":
        st.download_button(
            "Download approved report", data=export_data,
            file_name="feedback_report_approved.json", mime="application/json",
        )
    else:
        st.download_button(
            "Download draft for review", data=export_data,
            file_name="feedback_report_draft.json", mime="application/json",
        )
    st.caption("This report and its recorded decision are stored in the shared cloud database.")
else:
    st.info("Generate a report or restore your downloaded draft to begin review.")

st.divider()
st.subheader("Manual AI transfer backup")
st.download_button(
    "Download selected batch",
    data=batch_feedback[FEEDBACK_COLUMNS].to_csv(index=False).encode("utf-8-sig"),
    file_name="selected_feedback_batch.csv",
    mime="text/csv",
)
