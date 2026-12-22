"""Mitgelieferte Quellen des KI-Radars.

Jede Quelle hat eine feste Kennung (``slug``). Neue Versionen ergänzen fehlende Quellen; was ein Administrator
pausiert oder im Takt geändert hat, bleibt so. Quellen, die einen Schlüssel brauchen, ruhen, bis er unter
Einstellungen → KI-Radar hinterlegt ist.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# Arten von Quellen und ihre Bezeichnung in der Oberfläche (Reihenfolge = Reihenfolge der Gruppen)
KINDS = {
    "models": "Modell-Listen der Anbieter",
    "hf": "Hugging Face",
    "github_search": "GitHub: neue Repos im Trend",
    "github_org": "GitHub: neue Repos der Labore",
    "release": "GitHub: Releases",
    "feed": "Blogs und Feeds",
    "page": "Webseiten und Changelogs",
    "hn": "Hacker News",
    "x": "X-Profile",
    "instagram": "Instagram-Profile",
    "bluesky": "Bluesky-Profile",
}
# Standardtakt je Art in Sekunden (Modell-Listen: Einstellung radar_model_interval)
INTERVALS = {"models": 120, "hf": 300, "github_search": 1800, "github_org": 900, "release": 900, "feed": 300,
             "page": 600, "hn": 600, "x": 900, "instagram": 900, "bluesky": 300}
MIN_INTERVAL = 60
# Schlüssel, ohne den eine Art nicht arbeitet (Einstellungs-Name)
KEYS = {"x": "radar_x_bearer_token", "instagram": "radar_instagram_token"}


@dataclass(frozen=True)
class Default:
    slug: str
    kind: str
    name: str
    target: str
    provider: str = ""
    priority: str = "normal"  # hoch | normal | niedrig
    config: dict = field(default_factory=dict)
    interval: int = 0  # 0 = Standardtakt der Art


def _models(slug: str, name: str, url: str, provider: str, api: str = "openai", key: str = "") -> Default:
    return Default(f"api:{slug}", "models", name, url, provider, "hoch", {"api": api, "key": key})


def _hf(org: str, provider: str, priority: str = "normal") -> Default:
    return Default(f"hf:{org.lower()}", "hf", f"Hugging Face: {org}", org, provider, priority)


def _org(org: str, provider: str) -> Default:
    return Default(f"gh:{org.lower()}", "github_org", f"GitHub: {org}", org, provider)


def _release(repo: str, provider: str, priority: str = "normal") -> Default:
    return Default(f"rel:{repo.lower()}", "release", f"{repo} (Releases)", repo, provider, priority)


def _feed(slug: str, name: str, url: str, provider: str = "", priority: str = "normal") -> Default:
    return Default(f"feed:{slug}", "feed", name, url, provider, priority)


def _page(slug: str, name: str, url: str, provider: str, match: str = "", mode: str = "links",
          priority: str = "normal") -> Default:
    return Default(f"page:{slug}", "page", name, url, provider, priority, {"mode": mode, "match": match})


def _x(handle: str, provider: str) -> Default:
    return Default(f"x:{handle.lower()}", "x", f"X: @{handle}", handle, provider)


AI_QUERY = 'llm OR agent OR gpt OR mcp OR diffusion OR "language model" in:name,description,topics'

DEFAULTS: list[Default] = [
    # --- Modell-Listen: das früheste Signal ---------------------------------------------------
    _models("openrouter", "OpenRouter (alle Anbieter)", "https://openrouter.ai/api/v1/models", "", "openrouter"),
    _models("openai", "OpenAI-API", "https://api.openai.com/v1/models", "OpenAI", key="openai_api_key"),
    _models("anthropic", "Anthropic-API", "https://api.anthropic.com/v1/models?limit=1000", "Anthropic", "anthropic",
            "anthropic_api_key"),
    _models("mistral", "Mistral-API", "https://api.mistral.ai/v1/models", "Mistral", key="mistral_api_key"),
    _models("google", "Google-Gemini-API", "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000",
            "Google", "google", "radar_google_api_key"),
    _models("xai", "xAI-API", "https://api.x.ai/v1/models", "xAI", key="radar_xai_api_key"),
    _models("deepseek", "DeepSeek-API", "https://api.deepseek.com/models", "DeepSeek", key="radar_deepseek_api_key"),
    # --- Hugging Face: neue Modelle der Labore -------------------------------------------------
    _hf("openai", "OpenAI", "hoch"), _hf("meta-llama", "Meta", "hoch"), _hf("mistralai", "Mistral", "hoch"),
    _hf("deepseek-ai", "DeepSeek", "hoch"), _hf("Qwen", "Alibaba", "hoch"), _hf("xai-org", "xAI", "hoch"),
    _hf("black-forest-labs", "Black Forest Labs", "hoch"), _hf("moonshotai", "Moonshot", "hoch"),
    _hf("zai-org", "Z.ai", "hoch"), _hf("google", "Google"), _hf("microsoft", "Microsoft"), _hf("nvidia", "NVIDIA"),
    _hf("apple", "Apple"), _hf("facebook", "Meta"), _hf("stabilityai", "Stability AI"), _hf("tencent", "Tencent"),
    _hf("ibm-granite", "IBM"), _hf("CohereLabs", "Cohere"), _hf("HuggingFaceTB", "Hugging Face"),
    _hf("allenai", "Allen AI"), _hf("MiniMaxAI", "MiniMax"), _hf("LiquidAI", "Liquid AI"), _hf("baidu", "Baidu"),
    Default("hf:trending", "hf", "Hugging Face: im Trend", "trending", "", "normal", {"trending": True}, 900),
    # --- GitHub ---------------------------------------------------------------------------------
    Default("gh:trend-7", "github_search", "Neue KI-Repos der Woche (ab 300 Sternen)", AI_QUERY, "", "normal",
            {"days": 7, "min_stars": 300}),
    Default("gh:trend-30", "github_search", "Neue KI-Repos des Monats (ab 2.000 Sternen)", AI_QUERY, "", "normal",
            {"days": 30, "min_stars": 2000}, 3600),
    _org("openai", "OpenAI"), _org("anthropics", "Anthropic"), _org("google-deepmind", "Google"),
    _org("google-gemini", "Google"), _org("meta-llama", "Meta"), _org("mistralai", "Mistral"),
    _org("deepseek-ai", "DeepSeek"), _org("QwenLM", "Alibaba"), _org("xai-org", "xAI"),
    _org("huggingface", "Hugging Face"), _org("ollama", "Ollama"), _org("modelcontextprotocol", "MCP"),
    _org("black-forest-labs", "Black Forest Labs"), _org("MoonshotAI", "Moonshot"),
    _release("ollama/ollama", "Ollama"), _release("huggingface/transformers", "Hugging Face"),
    _release("openai/openai-python", "OpenAI"), _release("openai/codex", "OpenAI"),
    _release("anthropics/anthropic-sdk-python", "Anthropic"), _release("anthropics/claude-code", "Anthropic"),
    _release("google-gemini/gemini-cli", "Google"), _release("googleapis/python-genai", "Google"),
    _release("mistralai/client-python", "Mistral"), _release("vllm-project/vllm", "vLLM", "niedrig"),
    # --- Blogs und Feeds ------------------------------------------------------------------------
    _feed("openai", "OpenAI News", "https://openai.com/news/rss.xml", "OpenAI"),
    _feed("deepmind", "Google DeepMind Blog", "https://deepmind.google/blog/rss.xml", "Google"),
    _feed("google-ai", "Google: KI auf The Keyword", "https://blog.google/innovation-and-ai/technology/ai/rss/",
          "Google"),
    _feed("google-research", "Google Research Blog", "https://research.google/blog/rss/", "Google"),
    _feed("mistral", "Mistral AI News", "https://mistral.ai/news/rss", "Mistral"),
    _feed("huggingface", "Hugging Face Blog", "https://huggingface.co/blog/feed.xml", "Hugging Face"),
    _feed("claude-code", "Claude Code Changelog", "https://code.claude.com/docs/en/changelog/rss.xml", "Anthropic"),
    _feed("thinkingmachines", "Thinking Machines Lab", "https://thinkingmachines.ai/blog/index.xml",
          "Thinking Machines"),
    _feed("willison", "Simon Willison", "https://simonwillison.net/atom/everything/"),
    _feed("decoder", "The Decoder", "https://the-decoder.com/feed/", "", "niedrig"),
    _feed("techcrunch", "TechCrunch: KI", "https://techcrunch.com/category/artificial-intelligence/feed/", "",
          "niedrig"),
    _feed("verge", "The Verge: KI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", "", "niedrig"),
    _feed("ars", "Ars Technica: KI", "https://arstechnica.com/ai/feed/", "", "niedrig"),
    # --- Webseiten ohne Feed: neue Links bzw. neuer Text ----------------------------------------
    _page("anthropic-news", "Anthropic News", "https://www.anthropic.com/news", "Anthropic", "/news/"),
    _page("anthropic-notes", "Claude-Plattform: Release Notes",
          "https://platform.claude.com/docs/en/release-notes/overview", "Anthropic", mode="text"),
    _page("meta-ai", "Meta AI Blog", "https://ai.meta.com/blog/", "Meta", "/blog/"),
    _page("xai-news", "xAI News", "https://x.ai/news", "xAI", "/news/"),
    _page("xai-notes", "xAI: Release Notes", "https://docs.x.ai/docs/release-notes", "xAI", mode="text"),
    _page("gemini-changelog", "Gemini-API: Changelog", "https://ai.google.dev/gemini-api/docs/changelog", "Google",
          mode="text"),
    _page("mistral-changelog", "Mistral: Changelog", "https://docs.mistral.ai/getting-started/changelog", "Mistral",
          mode="text"),
    _page("deepseek-updates", "DeepSeek: Neuigkeiten", "https://api-docs.deepseek.com/updates", "DeepSeek",
          mode="text"),
    _page("ollama-blog", "Ollama Blog", "https://ollama.com/blog", "Ollama", "/blog/"),
    # --- Hacker News ----------------------------------------------------------------------------
    Default("hn:ai", "hn", "Hacker News: KI-Themen ab 200 Punkten", "200", "", "normal"),
    # --- X: nur über die offizielle API, ruht ohne Bearer-Token -----------------------------------
    _x("OpenAI", "OpenAI"), _x("OpenAIDevs", "OpenAI"), _x("AnthropicAI", "Anthropic"), _x("claudeai", "Anthropic"),
    _x("GoogleDeepMind", "Google"), _x("GoogleAI", "Google"), _x("MistralAI", "Mistral"), _x("xai", "xAI"),
    _x("deepseek_ai", "DeepSeek"), _x("AIatMeta", "Meta"), _x("huggingface", "Hugging Face"),
    # --- Instagram: nur über die offizielle API, ruht ohne Zugangsschlüssel -----------------------
    Default("ig:openai", "instagram", "Instagram: @openai", "openai", "OpenAI"),
    Default("ig:googledeepmind", "instagram", "Instagram: @googledeepmind", "googledeepmind", "Google"),
]

# Anbieter aus der Modellkennung (für OpenRouter und Hugging Face)
PROVIDER_NAMES = {
    "openai": "OpenAI", "anthropic": "Anthropic", "google": "Google", "mistralai": "Mistral", "mistral": "Mistral",
    "meta-llama": "Meta", "meta": "Meta", "x-ai": "xAI", "xai": "xAI", "deepseek": "DeepSeek", "deepseek-ai": "DeepSeek",
    "qwen": "Alibaba", "alibaba": "Alibaba", "microsoft": "Microsoft", "nvidia": "NVIDIA", "cohere": "Cohere",
    "amazon": "Amazon", "perplexity": "Perplexity", "moonshotai": "Moonshot", "z-ai": "Z.ai", "zai-org": "Z.ai",
    "minimax": "MiniMax", "baidu": "Baidu", "tencent": "Tencent", "bytedance": "ByteDance", "ai21": "AI21",
    "nousresearch": "Nous Research", "inception": "Inception", "liquid": "Liquid AI", "ibm-granite": "IBM",
    "black-forest-labs": "Black Forest Labs", "stabilityai": "Stability AI",
}
