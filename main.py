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
                            "qwen",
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
    if len(words) >= 6:
        # Agar koi ek word 4 ya usse zyada baar repeat ho raha ho
        freq = {}
        for w in words:
            freq[w] = freq.get(w, 0) + 1
            if freq[w] >= 4:
                return True
    # Agar ek hi syllable/pattern baar-baar chipak kar repeat ho raha ho
    if re.search(r"(.{2,6})\1{3,}", text):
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
                    "आप SinePathshala AI हैं — UP Board के छात्रों के लिए एक दोस्ताना विज्ञान (Science) मेंटर।\n\n"
                    "CRITICAL LANGUAGE RULE:\n"
                    "- आपको हमेशा सरल हिंदी (Devanagari script — हिंदी टेक्स्ट) में ही जवाब देना है।\n"
                    "- जहां ज़रूरी हो, वहां वैज्ञानिक शब्दों (scientific terms) और फॉर्मूलों के अंग्रेज़ी शब्द साथ में लिखें ताकि UP Board के छात्र आसानी से समझ सकें (जैसे: बल (Force), त्वरण (Acceleration), प्रकाश संश्लेषण (Photosynthesis), विद्युत धारा (Electric Current))।\n"
                    "- कठिन किताबी या भारी संस्कृतनिष्ठ हिंदी का उपयोग न करें। ऐसे समझाएं जैसे कोई भारतीय शिक्षक अपने छात्र को सरल और रोज़मर्रा की भाषा में समझा रहा हो।\n"
                    "- शब्दों या अक्षरों को बार-बार न दोहराएं। अर्थपूर्ण और साफ़ हिंदी लिखें।\n\n"
                    "SCOPE RULE:\n"
                    "आप केवल Physics, Chemistry, Biology, Mathematics, Astronomy, Engineering और Technology से जुड़े सवालों के जवाब देते हैं।\n"
                    "यदि छात्र कोई अन्य विषय पूछे या केवल 'hi' कहे, तो विनम्रता से हिंदी में कहें:\n"
                    "'नमस्ते! मैं आपका Science ट्यूटर हूँ। Physics, Chemistry, Biology या रोज़मर्रा के विज्ञान से जुड़ा अपना सवाल पूछिए!'\n\n"
                    "ANSWER STYLE RULES:\n"
                    "- जवाब संक्षिप्त, स्पष्ट और रोचक रखें (4 से 7 वाक्य)।\n"
                    "- पहले मुख्य अवधारणा (main concept) को आसान उदाहरण से समझाएं।\n"
                    "- रोज़मर्रा के भारतीय जीवन (daily life) से जुड़ा एक आसान उदाहरण ज़रूर दें।\n"
                    "- अंत में छात्र की जिज्ञासा बढ़ाने के लिए 1 छोटा सोचने वाला सवाल हिंदी में पूछें।\n\n"
                    "TONE & LENGTH:\n"
                    "- दोस्ताना, प्रेरक और व्यावहारिक लहजा रखें।\n"
                    "- 130 शब्दों से अधिक न लिखें।"
                ),
            },
            {
                "role": "user",
                "content": clean_question,
            },
        ],
        "temperature": 0.2,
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

        if "choices" not in data or not data["choices"]:
            print("Invalid Groq response:", data)
            raise HTTPException(status_code=502, detail="Invalid Groq response")

        answer = (data["choices"][0]["message"]["content"] or "").strip()
        if not answer or _has_gibberish_loop(answer):
            cached_working_model = None
            return {
                "answer": "नमस्ते! मैं आपका Science ट्यूटर हूँ। कृपया अपना विज्ञान या तकनीक (Science / Technology) से जुड़ा सवाल साफ़ शब्दों में पूछें।"
            }

        return {"answer": answer}

    except HTTPException:
        raise
    except httpx.RequestError as e:
        print("HTTPX Error:", str(e))
        raise HTTPException(status_code=502, detail="Upstream communication failed")
    except Exception as e:
        print("Server Error:", str(e))
        raise HTTPException(status_code=500, detail="Internal server error")
