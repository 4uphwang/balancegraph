"""오픈라우터(OpenAI 호환) 호출. 키는 .env의 OPENROUTER_API_KEY에서 읽고 출력하지 않는다.

모델 이름 형식은 proviso와 같다: 'openrouter:<모델 id>[@추론 단계]'. @none이면 추론을 끈다.
v1에서 deepseek-v4-flash가 추론에 출력 한도(4,000)를 다 써서 빈 답을 낸 일이 있어 단계를 고를 수 있게 했다.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

import httpx
from dotenv import load_dotenv

load_dotenv()
URL = "https://openrouter.ai/api/v1/chat/completions"


@dataclass
class Reply:
    text: str
    prompt_tokens: int
    output_tokens: int
    cost: float
    seconds: float


def chat(model: str, system: str, user: str, schema: dict | None = None, max_tokens: int = 4000,
         temperature: float = 0.0) -> Reply:
    mid = model.split(":", 1)[1] if model.startswith("openrouter:") else model
    mid, _, effort = mid.partition("@")
    body: dict = {
        "model": mid,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "usage": {"include": True},
    }
    if effort:
        body["reasoning"] = {"enabled": False} if effort == "none" else {"effort": effort}
    if schema:
        body["response_format"] = {"type": "json_schema",
                                   "json_schema": {"name": "extraction", "strict": True, "schema": schema}}
    key = os.environ["OPENROUTER_API_KEY"]
    t0 = time.perf_counter()
    for attempt in range(5):
        try:
            r = httpx.post(URL, json=body, timeout=180,
                           headers={"Authorization": f"Bearer {key}", "X-Title": "balancegraph"})
        except httpx.TransportError:
            time.sleep(2 ** attempt)
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt * 2)
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"API 오류 {r.status_code}: {r.text[:300]}")
        d = r.json()
        if "choices" not in d:
            time.sleep(2 ** attempt)
            continue
        u = d.get("usage") or {}
        return Reply(d["choices"][0]["message"].get("content") or "", u.get("prompt_tokens", 0),
                     u.get("completion_tokens", 0), float(u.get("cost") or 0), time.perf_counter() - t0)
    raise RuntimeError("재시도 초과")


def parse_json(text: str) -> dict:
    s = text.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1].rsplit("```", 1)[0]
    i, j = s.find("{"), s.rfind("}")
    return json.loads(s[i:j + 1])
