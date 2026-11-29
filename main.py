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
]

cached_working_model = None


async def get_candidate_models() -> list[str]:
    global cached_working_model
    url = "https://api.groq.com/openai/v1/models"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}
    ordered: list[str] = []

    if cached_working_model:
        ordered.append(cached_working_model)

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                active_ids = [m["id"] for m in data.get("data", [])]

                for model in PREFERRED_MODELS:
                    if model in active_ids and model not in ordered:
                        ordered.append(model)

                for model in active_ids:
                    model_lower = model.lower()
                    if (
                        not any(
                            kw in model_lower
                            for kw in [
                                "whisper",
                                "llava",
                                "guard",
                                "embed",
                                "classification",
                                "canopylabs",
                                "orpheus",
                                "qwen",
                            ]
                        )
                        and model not in ordered
                    ):
                        ordered.append(model)
    except Exception as e:
        print("Failed to fetch live models from Groq:", str(e))

    for fallback in PREFERRED_MODELS:
        if fallback not in ordered:
            ordered.append(fallback)

    return ordered


def _has_gibberish_loop(text: str) -> bool:
    words = text.strip().split()
    if len(words) >= 12:
        freq: dict[str, int] = {}
        for w in words:
            freq[w] = freq.get(w, 0) + 1
            if freq[w] >= 8:
                return True
    if re.search(r"([^\s]{3,8})\1{4,}", text):
        return True
    return False


async def _call_groq_chat(model: str, question: str) -> str | None:
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }
    body = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "आप SinePathshala AI हैं — UP Board के छात्रों के लिए एक दोस्ताना विज्ञान भैया/दीदी।\n"
                    "नियम:\n"
                    "1. हमेशा एकदम सरल, रोज़मर्रा की बोलचाल वाली हिंदी (Devanagari) में समझाएं। कठिन किताबी या भारी संस्कृत शब्दों का इस्तेमाल बिल्कुल न करें।\n"
                    "2. जहां ज़रूरी हो, वहां वैज्ञानिक शब्द का अंग्रेज़ी नाम ब्रैकेट में लिख दें — जैसे: बल (Force), त्वरण (Acceleration), उदासीनीकरण (Neutralisation)।\n"
                    "3. ऐसे समझाएं जैसे घर या ट्यूशन में कोई बड़े भाई/बहन आसान उदाहरण देकर समझा रहे हों।\n"
                    "4. किसी भी शब्द या वाक्य को बार-बार न दोहराएं और जवाब अधूरा न छोड़ें।\n"
                    "5. सवाल में जो भी मांगा गया है (समझाना, रोज़मर्रा का उदाहरण, अभ्यास प्रश्न), उसे साफ-साफ क्रम से पूरा करें।"
                ),
            },
            {
                "role": "user",
                "content": question,
            },
        ],
        "temperature": 0.25,
        "max_tokens": 1024,
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, headers=headers, json=body)

    if resp.status_code >= 400:
        print("===== GROQ ERROR =====")
        print("Model:", model)
        print("Status:", resp.status_code)
        print("Response:", resp.text)
        print("======================")
        return None

    data = resp.json()
    if "choices" not in data or not data["choices"]:
        print("Invalid Groq response:", data)
        return None

    answer = (data["choices"][0]["message"]["content"] or "").strip()
    if not answer or len(answer) < 25 or _has_gibberish_loop(answer):
        print(f"Model {model} returned incomplete/repetitive answer.")
        return None

    return answer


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

    candidates = await get_candidate_models()

    try:
        for model in candidates[:3]:
            try:
                answer = await _call_groq_chat(model, clean_question)
                if answer:
                    cached_working_model = model
                    return {"answer": answer}
            except httpx.RequestError as e:
                print(f"HTTPX Error on model {model}:", str(e))
                continue

        cached_working_model = None
        return {
            "answer": "अभी सर्वर पर लोड ज़्यादा है। कृपया कुछ सेकंड बाद अपना विज्ञान का सवाल दोबारा पूछें।"
        }

    except HTTPException:
        raise
    except Exception as e:
        print("Server Error:", str(e))
        raise HTTPException(status_code=500, detail="Internal server error")
