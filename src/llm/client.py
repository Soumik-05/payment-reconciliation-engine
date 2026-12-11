"""
client.py - the only module that talks to the language model (Groq's API).

One public function, call_model(): send a system prompt, a user message and the JSON shape
the answer must have; get the reply text back, plus how many tokens, tries and seconds it took. Three safety nets:
  - a timeout on every request, so a stuck request cannot hang the run;
  - retries with a growing wait, for errors that usually pass (rate limit, network, server);
  - a local cache on disk: the same prompt is answered from the cache, so a re-run makes no
    API calls, costs nothing and gives exactly the same answers.

Like db.py for the database, this module is the boundary to the outside world: it reads the
API key from .env and reads and writes the cache files. The key is never printed or saved.
"""

import hashlib
import json
import os
import re
import time

import groq
from dotenv import load_dotenv

from src import config

# Errors that usually go away if we wait and try again. A timeout (APITimeoutError) is a kind
# of APIConnectionError, so timeouts are retried too.
RETRYABLE_ERRORS = (groq.RateLimitError, groq.APIConnectionError, groq.InternalServerError)

# Errors that will not go away by trying again: a wrong key, no access, a wrong model name.
FATAL_ERRORS = (groq.AuthenticationError, groq.PermissionDeniedError, groq.NotFoundError)

class ModelUnavailable(Exception):
    """The model cannot be used now: no key, wrong model name, network down or limit reached."""

    def __init__(self, message, attempts=0, seconds=0.0):
        super().__init__(message)
        self.attempts = attempts   # requests sent before giving up: they still count as API calls
        self.seconds = seconds


_groq_client = None   # created once, on the first real request


def groq_client():
    """The Groq client, created on first use with the API key from .env."""
    global _groq_client
    if _groq_client is None:
        load_dotenv(config.ROOT / ".env")
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            raise ModelUnavailable("GROQ_API_KEY is not set in .env")
        # max_retries=0 turns off the library's own retries: ours below are easier to follow.
        _groq_client = groq.Groq(api_key=api_key, timeout=config.LLM_TIMEOUT_SECONDS,
                                 max_retries=0)
    return _groq_client


def cache_key(system_prompt, user_message, answer_format):
    """A fingerprint of everything that shapes the answer. Same inputs -> same file name."""
    settings = [config.LLM_MODEL, config.LLM_REASONING_EFFORT, config.LLM_TEMPERATURE,
                config.LLM_SEED, config.LLM_MAX_OUTPUT_TOKENS, answer_format,
                system_prompt, user_message]
    return hashlib.sha256(json.dumps(settings).encode("utf-8")).hexdigest()


def read_cache(key):
    """The saved reply for this key, or None if this prompt was never answered."""
    path = config.LLM_CACHE_DIR / f"{key}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def write_cache(key, reply):
    """Save a reply so the same prompt is never sent again."""
    config.LLM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = config.LLM_CACHE_DIR / f"{key}.json"
    path.write_text(json.dumps(reply, indent=2), encoding="utf-8")


def send_once(system_prompt, user_message, answer_format):
    """One request to the model: the reply text and the tokens it used."""
    response = groq_client().chat.completions.create(
        model=config.LLM_MODEL,
        messages=[{"role": "system", "content": system_prompt},
                  {"role": "user", "content": user_message}],
        reasoning_effort=config.LLM_REASONING_EFFORT,
        include_reasoning=False,   # we only want the final answer, not the model's thinking
        temperature=config.LLM_TEMPERATURE,
        seed=config.LLM_SEED,
        max_completion_tokens=config.LLM_MAX_OUTPUT_TOKENS,
        response_format=answer_format,   # the API makes the answer follow this JSON shape
    )
    return {
        "text": response.choices[0].message.content,
        "prompt_tokens": response.usage.prompt_tokens,
        "completion_tokens": response.usage.completion_tokens,   # includes thinking tokens
    }


def seconds_to_wait(error, attempt):
    """How long to wait before the next try: what the API asks for, else 2, 4, 8... seconds."""
    if isinstance(error, groq.RateLimitError):
        asked = error.response.headers.get("retry-after")
        if asked is not None:
            return float(asked)
    return config.LLM_RETRY_WAIT_SECONDS * 2 ** (attempt - 1)


def api_message(error):
    """The API's own words about an error (it names the limit that was hit), shortened,
    with the organisation id hidden."""
    return re.sub(r"org_\w+", "org_(hidden)", str(error))[:300]


def send_with_retries(system_prompt, user_message, answer_format):
    """send_once(), tried again after errors that usually pass. Adds attempts and seconds."""
    start = time.perf_counter()
    for attempt in range(1, config.LLM_MAX_ATTEMPTS + 1):
        try:
            reply = send_once(system_prompt, user_message, answer_format)
            break
        except RETRYABLE_ERRORS as error:
            wait = seconds_to_wait(error, attempt)
            if attempt == config.LLM_MAX_ATTEMPTS or wait > config.LLM_MAX_WAIT_SECONDS:
                raise ModelUnavailable(
                    f"{type(error).__name__} after {attempt} tries (next wait {wait:.0f}s): "
                    f"{api_message(error)}",
                    attempt, round(time.perf_counter() - start, 3),
                ) from error
            time.sleep(wait)
        except FATAL_ERRORS as error:
            raise ModelUnavailable(f"{type(error).__name__}: check GROQ_API_KEY and LLM_MODEL",
                                   attempt, round(time.perf_counter() - start, 3)) from error
        except groq.BadRequestError as error:
            # The API refused this one prompt (for example the answer broke the JSON format).
            # Return an empty reply so the caller uses its template; do not cache it.
            return {"text": "", "prompt_tokens": 0, "completion_tokens": 0,
                    "attempts": attempt, "seconds": round(time.perf_counter() - start, 3),
                    "error": f"BadRequestError: {error.message}"}
    reply["attempts"] = attempt
    reply["seconds"] = round(time.perf_counter() - start, 3)
    return reply


def call_model(system_prompt, user_message, answer_format):
    """Answer from the cache if this prompt was answered before, otherwise ask the model.

    Returns a dict: text, prompt_tokens, completion_tokens, attempts, seconds, from_cache.
    Tokens, attempts and seconds are those of the original request, also for cached replies.
    Raises ModelUnavailable when the model cannot be reached.
    """
    key = cache_key(system_prompt, user_message, answer_format)
    cached = read_cache(key)
    if cached is not None:
        return {**cached, "from_cache": True}
    reply = send_with_retries(system_prompt, user_message, answer_format)
    if "error" not in reply:
        write_cache(key, reply)
    return {**reply, "from_cache": False}
