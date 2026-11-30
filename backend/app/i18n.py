"""Bilingual UI strings and direction helpers (P6.8).

Language is a display preference only: it never carries identity or authorization.
"""

from __future__ import annotations

from typing import Any

SUPPORTED_LANGUAGES = ("ar", "en")

STRINGS: dict[str, dict[str, str]] = {
    "ar": {
        "app_name": "هيلكس-سي إكس",
        "nav_home": "لوحة التحكم",
        "nav_workspace": "مساحة الوكيل",
        "nav_approvals": "الموافقات",
        "nav_supervisor": "الإشراف",
        "nav_voice": "الصوت",
        "nav_admin": "الإدارة",
        "nav_customers": "العملاء",
        "nav_knowledge": "قاعدة المعرفة",
        "nav_tools": "الأدوات",
        "logout": "خروج",
        "language": "اللغة",
        "search": "بحث",
        "conversations": "المحادثات",
        "no_conversations": "لا توجد محادثات",
        "send": "إرسال",
        "composer_placeholder": "اكتب رسالة العميل...",
        "customer_profile": "ملف العميل",
        "case_history": "سجل الحالات",
        "knowledge_sources": "مصادر المعرفة",
        "agent_activity": "نشاط الوكلاء",
        "pending_approvals": "الموافقات المعلقة",
        "citations": "المراجع",
        "approve": "موافقة",
        "reject": "رفض",
        "expired": "منتهية",
        "pending": "قيد الانتظار",
        "completed": "مكتمل",
        "failed": "فاشل",
        "escalate": "تصعيد",
        "voice_start": "بدء جلسة صوتية",
        "voice_stop": "إيقاف",
        "voice_unavailable": "الصوت غير متاح — يلزم إعداد مزود",
        "listening": "يستمع",
        "processing": "يعالج",
        "responding": "يجيب",
        "supervisor_dashboard": "لوحة الإشراف",
        "admin_console": "وحدة الإدارة",
        "not_available": "غير متاح",
        "loading": "جار التحميل...",
    },
    "en": {
        "app_name": "Helix-CX",
        "nav_home": "Overview",
        "nav_workspace": "Agent Workspace",
        "nav_approvals": "Approvals",
        "nav_supervisor": "Supervisor",
        "nav_voice": "Voice",
        "nav_admin": "Admin",
        "nav_customers": "Customers",
        "nav_knowledge": "Knowledge",
        "nav_tools": "Tools",
        "logout": "Sign out",
        "language": "Language",
        "search": "Search",
        "conversations": "Conversations",
        "no_conversations": "No conversations",
        "send": "Send",
        "composer_placeholder": "Type the customer message...",
        "customer_profile": "Customer profile",
        "case_history": "Case history",
        "knowledge_sources": "Knowledge sources",
        "agent_activity": "Agent activity",
        "pending_approvals": "Pending approvals",
        "citations": "Citations",
        "approve": "Approve",
        "reject": "Reject",
        "expired": "Expired",
        "pending": "Pending",
        "completed": "Completed",
        "failed": "Failed",
        "escalate": "Escalate",
        "voice_start": "Start voice session",
        "voice_stop": "Stop",
        "voice_unavailable": "Voice unavailable — provider configuration required",
        "listening": "Listening",
        "processing": "Processing",
        "responding": "Responding",
        "supervisor_dashboard": "Supervisor dashboard",
        "admin_console": "Admin console",
        "not_available": "Not available",
        "loading": "Loading...",
    },
}


def dir_for(lang: str | None) -> str:
    """Return the HTML `dir` value for a language preference."""
    return "rtl" if (lang or "ar") == "ar" else "ltr"


def normalize_language(value: str | None) -> str:
    return value if value in SUPPORTED_LANGUAGES else "ar"


def translate(key: str, lang: str | None = None, **kwargs: Any) -> str:
    """Translate a UI key; unknown keys fall back to the key itself."""
    language = normalize_language(lang)
    text = STRINGS.get(language, {}).get(key, key)
    try:
        return text.format(**kwargs)
    except (KeyError, ValueError):
        return text


__all__ = ["SUPPORTED_LANGUAGES", "STRINGS", "dir_for", "normalize_language", "translate"]
