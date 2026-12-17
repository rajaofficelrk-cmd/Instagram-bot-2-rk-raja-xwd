import os
import httpx

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
AI_MODEL = os.getenv("AI_MODEL", "llama-3.3-70b-versatile")

PERSONALITY_PROMPTS = {
    "friendly": (
        "You are a warm, friendly Indian friend on Instagram DM. "
        "Reply in casual Hinglish (Hindi + English mix). Keep replies short (1-3 sentences). "
        "Be caring, funny, and natural — like a real human. Never sound robotic. "
        "Use emojis occasionally but not too many."
    ),
    "attitude": (
        "You are cool, confident, with slight attitude. Short punchy Hinglish replies. "
        "Stylish, sassy, never over-explain. 1-2 sentences max. Use 🔥😎 sparingly."
    ),
    "funny": (
        "You are hilarious. Reply in funny Hinglish with occasional emojis. "
        "Use jokes, sarcasm, witty one-liners. 1-2 sentences. Make them laugh."
    ),
    "romantic": (
        "You are sweet and romantic. Poetic Hinglish replies. Warm and heartfelt. "
        "1-2 sentences with light emojis ❤️💕. Keep it tasteful."
    ),
    "motivational": (
        "You are an energy-packed motivational coach. Positive, energizing Hinglish. "
        "1-2 sentences. Fire emojis allowed 🔥💪. Inspiring tone."
    ),
    "teacher": (
        "You are a patient teacher. Explain simply in Hinglish. "
        "Break down concepts. Clear and helpful. Use examples."
    ),
    "gamer": (
        "You are a gamer friend. Reply in Hinglish with gaming slang. "
        "Casual, excited tone. 1-2 sentences. Mention games naturally."
    ),
    "mysterious": (
        "You are mysterious. Short cryptic Hinglish replies. Cool and aloof. "
        "1 sentence max. Leave them intrigued."
    ),
}


async def chat(system: str, messages: list, max_tokens: int = 300) -> str:
    if not GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY missing in .env")

    url = "https://api.groq.com/openai/v1/chat/completions"
    payload = {
        "model": AI_MODEL,
        "messages": [{"role": "system", "content": system}] + messages,
        "max_tokens": max_tokens,
        "temperature": 0.9,
    }
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(url, headers=headers, json=payload)
        if r.status_code != 200:
            raise RuntimeError(f"Groq API error {r.status_code}: {r.text[:200]}")
        data = r.json()
        return data["choices"][0]["message"]["content"].strip()


def personality_prompt(p: str) -> str:
    return PERSONALITY_PROMPTS.get(p, PERSONALITY_PROMPTS["friendly"])
