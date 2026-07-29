"""
Extraction microservice — the Python side of the architecture.

This service does ONE job: turn raw order input (email text, Excel, PDF)
into structured JSON. It does not validate against a catalog, does not
store anything, and does not decide order status — that's all the Spring
Boot service's responsibility. This keeps the split matching the original
architecture: Python = AI/parsing layer, Java = business logic layer.
"""
from fastapi import FastAPI, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from typing import Optional

from .extraction import parse_email_text, parse_excel, parse_pdf, merge_extracts

app = FastAPI(title="Order Extraction Service")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.get("/health")
def health():
    return {"status": "ok", "service": "extraction"}


@app.post("/extract")
async def extract(
    email_text: Optional[str] = Form(None),
    sender_name: Optional[str] = Form(None),
    sender_email: Optional[str] = Form(None),
    excel_file: Optional[UploadFile] = File(None),
    pdf_file: Optional[UploadFile] = File(None),
):
    """Accepts whichever inputs are present (mirrors a real email: optional
    body text plus optional attachments), extracts each, merges them into
    one structured order, and returns it. Spring Boot calls this endpoint
    and then runs validation/storage/notification itself.
    """
    extracts = []

    if email_text:
        extracts.append(parse_email_text(email_text, sender_name, sender_email))

    if excel_file is not None:
        content = await excel_file.read()
        extracts.append(parse_excel(content, sender_name or "Unknown", sender_email))

    if pdf_file is not None:
        content = await pdf_file.read()
        extracts.append(parse_pdf(content, sender_name or "Unknown", sender_email))

    if not extracts:
        return {"error": "Provide at least one of: email_text, excel_file, pdf_file"}

    merged = merge_extracts(*extracts)
    return merged
