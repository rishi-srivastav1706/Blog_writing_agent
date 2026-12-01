
import streamlit as st
from pathlib import Path
from backend import generate_blog

import database

from document_processor import (
    save_uploaded_file,
    load_thread_documents
)

st.set_page_config(
    page_title="AI Blog Writing Agent",
    page_icon="✍️",
    layout="wide"
)

database.initialize_database()

if "thread_id" not in st.session_state:
    st.session_state.thread_id = None

if "messages" not in st.session_state:
    st.session_state.messages = []

st.title("✍️ AI Blog Writing Agent")

with st.sidebar:
    st.header("Your Conversations")

    if st.button("＋ New Chat", use_container_width=True):
        thread_id = database.create_thread()
        st.session_state.thread_id = thread_id
        st.session_state.messages = []
        st.rerun()

    st.divider()

    threads = database.get_all_threads()

    for thread in threads:
        if st.button(
            thread["title"],
            key=f"thread_{thread['thread_id']}",
            use_container_width=True
        ):
            st.session_state.thread_id = thread["thread_id"]
            st.session_state.messages = database.get_messages(
                thread["thread_id"]
            )
            st.rerun()

if st.session_state.thread_id is None:
    st.session_state.thread_id = database.create_thread()

thread_id = st.session_state.thread_id

st.subheader("Reference Documents")

uploaded_files = st.file_uploader(
    "Upload PDF, DOCX or TXT files",
    type=["pdf", "docx", "txt"],
    accept_multiple_files=True
)

if "processed_uploads" not in st.session_state:
    st.session_state.processed_uploads = set()

if uploaded_files:
    for uploaded_file in uploaded_files:
        upload_key = (
            thread_id,
            uploaded_file.name,
            uploaded_file.size
        )

        if upload_key not in st.session_state.processed_uploads:
            try:
                result = save_uploaded_file(uploaded_file, thread_id)

                database.add_upload(
                    thread_id,
                    result["filename"],
                    result["file_path"]
                )

                st.session_state.processed_uploads.add(upload_key)
                st.success(f"Uploaded: {uploaded_file.name}")

            except Exception as e:
                st.error(f"Could not process {uploaded_file.name}: {e}")

saved_uploads = database.get_thread_uploads(thread_id)

if saved_uploads:
    st.caption("Documents attached to this conversation:")
    for upload in saved_uploads:
        st.write(f"📄 {upload['filename']}")

st.divider()
st.subheader("Blog Writing Chat")

for message in database.get_messages(thread_id):
    with st.chat_message(message["role"]):
        st.markdown(message["content"])


st.write("Generate research-backed blogs using LangGraph and Generative AI.")

prompt = st.chat_input("What blog would you like to write or revise?")

if prompt:
    database.add_message(thread_id, "user", prompt)

    with st.chat_message("user"):
        st.markdown(prompt)

    try:
        with st.chat_message("assistant"):
            with st.status("Researching and writing your blog...", expanded=True):
                reference_context = load_thread_documents(thread_id)

                result = generate_blog(
                    topic=prompt,
                    thread_id=thread_id,
                    reference_context=reference_context
                )

            st.markdown(result["markdown"])

        database.add_message(
            thread_id,
            "assistant",
            f"# {result['title']}\n\n{result['markdown']}"
        )

        if len(database.get_messages(thread_id)) == 2:
            database.update_thread_title(
                thread_id,
                prompt[:45]
            )

        st.rerun()

    except Exception as e:
        error_message = f"Blog generation failed: {type(e).__name__}: {e}"
        st.error(error_message)
        database.add_message(thread_id, "assistant", error_message)