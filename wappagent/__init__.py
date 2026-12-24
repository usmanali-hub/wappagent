"""wappagent: WhatsApp business conversation flows with tests.

Simulated transport only: parses webhook-shaped payloads and builds
API-shaped reply payloads. No live WhatsApp sending.
"""
from .engine import ConversationEngine, CustomerServiceWindowClosed
from .intent import detect_intent, naive_baseline_intent
from .parser import parse_webhook

__all__ = ["ConversationEngine", "CustomerServiceWindowClosed",
           "detect_intent", "naive_baseline_intent", "parse_webhook"]
__version__ = "0.1.0"
