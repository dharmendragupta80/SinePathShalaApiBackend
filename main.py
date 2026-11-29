import os
import re

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import httpx
from pydantic import BaseModel

from auth import verify_client_key

app = FastAPI(title="SinePathshala Backend - FastAPI")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

GROQ_API_KEY = os.getenv("GROQ_API_KEY")

if not GROQ_API_KEY:
    print("WARNING: GROQ_API_KEY not set. Set GROQ_API_KEY in Render environment variables.")


class AskRequest(BaseModel):
    question: str


PREFERRED_MODELS = [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "qwen/qwen3.8-27b",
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

    return "llama-3.1-8b-instant"


def _has_gibberish_loop(text: str) -> bool:
    words = text.strip().split()
    if len(words) >= 8:
        freq = {}
        for w in words:
            freq[w] = freq.get(w, 0) + 1
            if freq[w] >= 5:
                return True
    if re.search(r"(.{3,8})\1{3,}", text):
        return True
    return False


@app.post("/ask", dependencies=[Depends(verify_client_key)])
async def ask(req: AskRequest):
    global cached_working_model

    clean_question = req.question.strip()
    if not clean_question:
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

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
                    "आप SinePathshala AI हैं — UP Board के छात्रों के लिए एक मददगार विज्ञान (Science) शिक्षक।\n"
                    "- सरल हिंदी (Devanagari) में स्पष्ट और साफ़ उत्तर दें, और ज़रूरी वैज्ञानिक शब्दों के साथ अंग्रेज़ी शब्द भी लिखें।\n"
                    "- शब्दों या वाक्यों को बार-बार न दोहराएं।\n"
                    "- यदि सवाल Physics, Chemistry, Biology, Maths या Technology से जुड़ा है, तो सीधा और पूरा उत्तर दें।"
                ),
            },
            {
                "role": "user",
                "content": clean_question,
            },
        ],
        "temperature": 0.3,
        "max_tokens": 700,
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
                cached_working_model = None
                raise HTTPException(
                    status_code=502,
                    detail="Groq model rotated. Please try again in 1 second.",
                )

            raise HTTPException(status_code=502, detail="Groq upstream error")

        data = resp.json()
        if "choices" not in data or not data["choices"]:
            raise HTTPException(status_code=502, detail="Invalid Groq response")

        answer = (data["choices"][0]["message"]["content"] or "").strip()
        if not answer or _has_gibberish_loop(answer):
            cached_working_model = None
            raise HTTPException(
                status_code=502,
                detail="Model generated an incomplete response. Please try again.",
            )

        return {"answer": answer}

    except HTTPException:
        raise
    except httpx.RequestError as e:
        print("HTTPX Error:", str(e))
        raise HTTPException(status_code=502, detail="Upstream communication failed")
    except Exception as e:
        print("Server Error:", str(e))
        raise HTTPException(status_code=500, detail="Internal server error")
