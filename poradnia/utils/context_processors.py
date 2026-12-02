from __future__ import annotations

from .ui_mode import UI_MODE_NORMAL


def ui_mode(request):
    return {"ui_mode": getattr(request, "ui_mode", UI_MODE_NORMAL)}


def account_layout(request):
    if getattr(request, "mobile_account_page", False):
        return {
            "account_layout": "mobile/account_manage.html",
            "show_error_summary": True,
        }
    return {}
