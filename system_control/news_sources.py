"""
News Sources — topic-to-URL routing for the news briefing pipeline.
Single source: worldmonitor.app covers all major categories.
Topic is passed to Gemini Vision as context to focus the summary.
"""

import urllib.parse

BASE_URL = "https://www.worldmonitor.app/"

TOPIC_URLS: dict[str, str] = {
    "world":                    BASE_URL,
    "world news":               BASE_URL,
    "tech":                     BASE_URL,
    "technology":               BASE_URL,
    "ai":                       BASE_URL,
    "artificial intelligence":  BASE_URL,
    "market":                   BASE_URL,
    "markets":                  BASE_URL,
    "finance":                  BASE_URL,
    "stocks":                   BASE_URL,
    "science":                  BASE_URL,
    "sports":                   BASE_URL,
    "weather":                  BASE_URL,
    "crypto":                   BASE_URL,
    "cryptocurrency":           BASE_URL,
    "politics":                 BASE_URL,
    "health":                   BASE_URL,
    "business":                 BASE_URL,
    "entertainment":            BASE_URL,
}

# Human-readable canonical names for TTS
TOPIC_NAMES: dict[str, str] = {
    "ai":                      "AI",
    "artificial intelligence": "AI",
    "tech":                    "tech",
    "technology":              "tech",
    "market":                  "markets",
    "markets":                 "markets",
    "stocks":                  "markets",
    "crypto":                  "crypto",
    "cryptocurrency":          "crypto",
}


def resolve_news_source(topic: str) -> tuple[str, str]:
    """
    Return (url, canonical_name) for a topic string.

    All topics resolve to worldmonitor.app. The topic string is passed
    separately to Gemini Vision to focus the summary on relevant stories.

    Args:
        topic: Free-text topic from user voice command (lowercased).

    Returns:
        (url, canonical_name) tuple.
    """
    key = topic.strip().lower()
    url = TOPIC_URLS.get(key, BASE_URL)
    name = TOPIC_NAMES.get(key, key if key else "world")
    return url, name
