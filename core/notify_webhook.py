"""
Webhook Notification - Discord/Slack 알림

환경변수로 웹훅 URL 설정:
  DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
  SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...

Usage:
  from core.notify_webhook import notify_from_env
  notify_from_env("ROLLBACK", "active=base로 롤백", {"reason": "..."})
"""

import json
import os
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any


def now_kst_iso() -> str:
    dt = datetime.now(timezone(timedelta(hours=9)))
    return dt.isoformat(timespec="seconds")


def _post_json(url: str, payload: Dict[str, Any], timeout: int = 8) -> bool:
    """JSON POST 요청. 성공 시 True, 실패 시 False."""
    try:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url=url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()
        return True
    except Exception as e:
        print(f"⚠️ Webhook failed: {e}")
        return False


def notify_discord(webhook_url: str, title: str, message: str, 
                   extra: Optional[Dict[str, Any]] = None,
                   color: int = 0x5865F2) -> bool:
    """
    Discord webhook (Embed 형태)
    
    Args:
        color: 0x5865F2 (파랑), 0x57F287 (초록), 0xED4245 (빨강), 0xFEE75C (노랑)
    """
    extra = extra or {}
    
    # Embed 형태로 예쁘게
    embed = {
        "title": title,
        "description": message,
        "color": color,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "footer": {"text": "Variable Params Guard"}
    }
    
    if extra:
        embed["fields"] = []
        for k, v in list(extra.items())[:10]:  # 최대 10개 필드
            embed["fields"].append({
                "name": str(k),
                "value": f"```{json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)[:500]}```",
                "inline": len(str(v)) < 50
            })
    
    return _post_json(webhook_url, {"embeds": [embed]})


def notify_slack(webhook_url: str, title: str, message: str,
                 extra: Optional[Dict[str, Any]] = None) -> bool:
    """
    Slack Incoming Webhook
    """
    extra = extra or {}
    
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": title}
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": message}
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": f"_ts={now_kst_iso()}_"}]
        }
    ]
    
    if extra:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn", 
                "text": f"```{json.dumps(extra, ensure_ascii=False, indent=2)[:2000]}```"
            }
        })
    
    return _post_json(webhook_url, {"blocks": blocks})


def notify_from_env(title: str, message: str, 
                    extra: Optional[Dict[str, Any]] = None,
                    level: str = "info") -> bool:
    """
    환경변수에서 웹훅 URL을 읽어 알림 전송.
    
    Args:
        level: "info" (파랑), "success" (초록), "warning" (노랑), "error" (빨강)
    
    Returns:
        하나라도 성공하면 True
    """
    discord_url = os.getenv("DISCORD_WEBHOOK_URL")
    slack_url = os.getenv("SLACK_WEBHOOK_URL")
    
    if not discord_url and not slack_url:
        return False
    
    # Discord 색상 매핑
    colors = {
        "info": 0x5865F2,
        "success": 0x57F287,
        "warning": 0xFEE75C,
        "error": 0xED4245,
    }
    color = colors.get(level, 0x5865F2)
    
    success = False
    
    if discord_url:
        if notify_discord(discord_url, title, message, extra, color):
            success = True
    
    if slack_url:
        if notify_slack(slack_url, title, message, extra):
            success = True
    
    return success


# 편의 함수들
def notify_success(title: str, message: str, extra: Optional[Dict] = None) -> bool:
    return notify_from_env(title, message, extra, "success")

def notify_warning(title: str, message: str, extra: Optional[Dict] = None) -> bool:
    return notify_from_env(title, message, extra, "warning")

def notify_error(title: str, message: str, extra: Optional[Dict] = None) -> bool:
    return notify_from_env(title, message, extra, "error")
