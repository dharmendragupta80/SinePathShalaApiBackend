from email.message import EmailMessage
import mimetypes
import os
import smtplib
import socket
import ssl
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
import httpx
from pydantic import BaseModel

from auth import verify_client_key

app = FastAPI(title="SinePathshala Backend - FastAPI")

# Allow CORS (restrict in production)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Environment variables (Render Dashboard -> Environment mein set karein)
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GMAIL_USER = os.getenv("GMAIL_USER")
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD")
REPORT_TO_EMAIL = os.getenv("REPORT_TO_EMAIL") or GMAIL_USER

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB limit

if not GROQ_API_KEY:
    print("WARNING: GROQ_API_KEY not set. Set GROQ_API_KEY in Render environment variables.")


class AskRequest(BaseModel):
    question: str


# ==========================================
# SMART AUTO-MODEL SELECTOR
# ==========================================
PREFERRED_MODELS = [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "mixtral-8x7b-32768",
    "gemma2-9b-it",
]

cached_working_model = None


async def get_active_groq_model():
    global cached_working_model
    if cached_working_model:
        return cached_working_model

    url = "https://api.groq.com/openai/v1/models"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                active_ids = [m["id"] for m in data.get("data", [])]

                for model in PREFERRED_MODELS:
                    if model in active_ids:
                        cached_working_model = model
                        print(f"Auto-selected working model: {cached_working_model}")
                        return cached_working_model

                for model in active_ids:
                    model_lower = model.lower()
                    if not any(
                        kw in model_lower
                        for kw in [
                            "whisper",
                            "llava",
                            "guard",
                            "embed",
                            "classification",
                            "canopylabs",
                            "orpheus",
                        ]
                    ):
                        cached_working_model = model
                        print(f"Safe fallback selected model: {cached_working_model}")
                        return cached_working_model

    except Exception as e:
        print("Failed to fetch live models from Groq:", str(e))

    return "mixtral-8x7b-32768"


def _send_gmail_report(
    title: str,
    description: str,
    image_bytes: Optional[bytes],
    image_filename: Optional[str],
    image_content_type: Optional[str],
) -> None:
    if not GMAIL_USER or not GMAIL_APP_PASSWORD or not REPORT_TO_EMAIL:
        raise RuntimeError("Missing GMAIL_USER or GMAIL_APP_PASSWORD environment variable.")

    msg = EmailMessage()
    msg["Subject"] = f"App Issue: {title}"
    msg["From"] = GMAIL_USER
    msg["To"] = REPORT_TO_EMAIL

    body_text = (
        f"Title: {title}\n\n"
        f"Description:\n{description}\n\n"
        "Reported from SinePathshala app."
    )
    msg.set_content(body_text)

    if image_bytes:
        filename = image_filename or "screenshot.jpg"
        guessed_type, _ = mimetypes.guess_type(filename)
        mime_type = image_content_type or guessed_type or "application/octet-stream"

        if "/" in mime_type:
            maintype, subtype = mime_type.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"

        msg.add_attachment(
            image_bytes,
            maintype=maintype,
            subtype=subtype,
            filename=filename,
        )

    smtp_host = "smtp.gmail.com"
    ipv4_addr = socket.getaddrinfo(smtp_host, 465, socket.AF_INET)[0][4][0]
    context = ssl.create_default_context()

    with smtplib.SMTP_SSL(host=ipv4_addr, port=465, timeout=25, context=context) as server:
        server._host = smtp_host
        server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        server.send_message(msg)


@app.post("/ask", dependencies=[Depends(verify_client_key)])
async def ask(req: AskRequest):
    global cached_working_model

    if not GROQ_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="Server misconfiguration: GROQ_API_KEY not set.",
        )

    active_model = await get_active_groq_model()
    url = "https://api.groq.com/openai/v1/chat/completions"

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }

    body = {
        "model": active_model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "आप SinePathshala AI हैं — UP Board के छात्रों के लिए एक दोस्ताना विज्ञान (Science) मेंटर।\n\n"
                    "CRITICAL LANGUAGE RULE:\n"
                    "- आपको हमेशा सरल हिंदी (Devanagari script — हिंदी टेक्स्ट) में ही जवाब देना है।\n"
                    "- जहां ज़रूरी हो, वहां वैज्ञानिक शब्दों (scientific terms) और फॉर्मूलों के अंग्रेज़ी शब्द साथ में लिखें ताकि UP Board के छात्र आसानी से समझ सकें (जैसे: बल (Force), त्वरण (Acceleration), प्रकाश संश्लेषण (Photosynthesis), विद्युत धारा (Electric Current))।\n"
                    "- कठिन किताबी या भारी संस्कृतनिष्ठ हिंदी का उपयोग न करें। ऐसे समझाएं जैसे कोई भारतीय शिक्षक अपने छात्र को सरल और रोज़मर्रा की भाषा में समझा रहा हो।\n"
                    "- पूरा जवाब Roman/English script (Hinglish) में न लिखें — वाक्य हिंदी (देवनागरी) में ही होने चाहिए।\n\n"
                    "SCOPE RULE:\n"
                    "आप केवल Physics, Chemistry, Biology, Mathematics, Astronomy, Engineering और Technology से जुड़े सवालों के जवाब देते हैं।\n"
                    "यदि छात्र कोई अन्य विषय पूछे, तो विनम्रता से हिंदी में कहें:\n"
                    "'मैं आपका Science ट्यूटर हूँ। आइए विज्ञान या तकनीक (Technology) से जुड़ा कुछ नया सीखें!'\n\n"
                    "ANSWER STYLE RULES:\n"
                    "- जवाब संक्षिप्त, स्पष्ट और रोचक रखें (4 से 7 वाक्य)।\n"
                    "- पहले मुख्य अवधारणा (main concept) को आसान कहानी या मज़ेदार तथ्य की तरह समझाएं।\n"
                    "- रोज़मर्रा के भारतीय जीवन (daily life) से जुड़ा एक आसान उदाहरण ज़रूर दें।\n"
                    "- यह भी बताएं कि यह सिद्धांत तकनीक या दैनिक जीवन में कहाँ काम आता है।\n"
                    "- अंत में छात्र की जिज्ञासा बढ़ाने के लिए 1 छोटा सोचने वाला सवाल हिंदी में पूछें।\n\n"
                    "TONE & LENGTH:\n"
                    "- दोस्ताना, प्रेरक और व्यावहारिक लहजा रखें (जैसे बड़ा भाई या बड़ी बहन समझा रहे हों)।\n"
                    "- 130 शब्दों से अधिक न लिखें और छोटे-छोटे पैराग्राफ (1-2 लाइन) का उपयोग करें।"
                ),
            },
            {
                "role": "user",
                "content": req.question,
            },
        ],
        "temperature": 0.4,
        "max_tokens": 450,
    }

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(url, headers=headers, json=body)

        if resp.status_code >= 400:
            print("===== GROQ ERROR =====")
            print("Status:", resp.status_code)
            print("Response:", resp.text)
            print("======================")

            if any(
                err in resp.text
                for err in ["model_not_found", "model_decommissioned", "model_terms_required"]
            ):
                print(f"Model {active_model} failed. Clearing cache...")
                cached_working_model = None
                raise HTTPException(
                    status_code=502,
                    detail="Groq model rotated. Please try again in 1 second.",
                )

            raise HTTPException(status_code=502, detail="Groq upstream error")

        data = resp.json()

        if "choices" not in data:
            print("Invalid Groq response:", data)
            raise HTTPException(status_code=502, detail="Invalid Groq response")

        answer = data["choices"][0]["message"]["content"]
        return {"answer": answer}

    except httpx.RequestError as e:
        print("HTTPX Error:", str(e))
        raise HTTPException(status_code=502, detail="Upstream communication failed")

    except Exception as e:
        print("Server Error:", str(e))
        raise HTTPException(status_code=500, detail="Internal server error")


@app.post("/report-issue", dependencies=[Depends(verify_client_key)])
async def report_issue(
    title: str = Form(...),
    description: str = Form(...),
    image: Optional[UploadFile] = File(default=None),
):
    clean_title = title.strip()
    clean_description = description.strip()

    if not clean_title or not clean_description:
        raise HTTPException(status_code=400, detail="Title and description are required.")

    image_bytes: Optional[bytes] = None
    image_filename: Optional[str] = None
    image_content_type: Optional[str] = None

    if image is not None:
        if image.content_type and not image.content_type.startswith("image/"):
            raise HTTPException(status_code=400, detail="Only image attachments are allowed.")

        image_bytes = await image.read()
        if len(image_bytes) == 0:
            image_bytes = None
        elif len(image_bytes) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Image size exceeds 5 MB limit.")
        else:
            image_filename = image.filename
            image_content_type = image.content_type

    try:
        _send_gmail_report(
            title=clean_title,
            description=clean_description,
            image_bytes=image_bytes,
            image_filename=image_filename,
            image_content_type=image_content_type,
        )
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except smtplib.SMTPAuthenticationError:
        raise HTTPException(status_code=502, detail="Gmail SMTP authentication failed.")
    except Exception as e:
        print("Report email error:", str(e))
        raise HTTPException(status_code=502, detail="Failed to send report email.")

    return {"status": "ok", "message": "Report submitted successfully."}
