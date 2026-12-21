"""
Alert message text for every remote channel: long form (Telegram, ntfy) and short form (SMS).

Times are shown in local time (config.ALERT_UTC_OFFSET_MINUTES, IST by default) when the event timestamp carries a
time zone; a message delivered more than ALERT_STALE_SECONDS after the sighting says so, with the sighting time.
Only values that exist are shown; nothing is invented.
"""

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Union

from zogan import config
from zogan.alerts.models import AlertEvent

KIND_ALERT = "ALERT"
KIND_UPDATE = "UPDATE"
KIND_REMINDER = "REMINDER"
KIND_ALL_CLEAR = "ALL_CLEAR"
KIND_SYSTEM = "SYSTEM"
KIND_ESCALATION = "ESCALATION"
KIND_REPORT = "REPORT"  # a sighting reported by a person through the bot, not seen by the camera
# Logged kinds that are not camera detections: no photo, clip or verdict to review.
NOT_SIGHTINGS = (KIND_ALL_CLEAR, KIND_SYSTEM, KIND_ESCALATION, KIND_REPORT)


def is_camera_sighting(rec: Dict[str, Any]) -> bool:
    return rec.get("event_state") != "RESOLVED" and rec.get("kind") not in NOT_SIGHTINGS


TITLES = {
    KIND_UPDATE: "⬆️ PROJECT ZOGAN UPDATE: RISK ROSE",
    KIND_REMINDER: "🔁 PROJECT ZOGAN REMINDER: ELEPHANT STILL PRESENT",
    KIND_ALL_CLEAR: "✅ PROJECT ZOGAN ALL CLEAR",
    KIND_SYSTEM: "⚠️ PROJECT ZOGAN SYSTEM",
    KIND_ESCALATION: "⏫ PROJECT ZOGAN: NOBODY HAS ACKNOWLEDGED",
    KIND_REPORT: "👀 ELEPHANT REPORTED BY A PERSON",
}
DEFAULT_TITLE = "🚨 PROJECT ZOGAN ALERT"

SMS_ACTIONS = {
    KIND_ALL_CLEAR: "No elephant seen recently. Stay alert.",
    KIND_SYSTEM: "Device needs attention.",
    KIND_ESCALATION: "Elephant alert not acknowledged. Please respond.",
}
SMS_DEFAULT_ACTION = "Stay indoors and keep away."


def _data(event: Union[AlertEvent, Dict[str, Any]]) -> Dict[str, Any]:
    if isinstance(event, AlertEvent):
        return event.to_dict(exclude_none=True)
    if isinstance(event, dict):
        return {k: v for k, v in event.items() if v is not None}
    raise TypeError(f"Expected AlertEvent or dict, received: {type(event)}")


def parse_time(ts: Any) -> Optional[datetime]:
    """An aware datetime for ISO timestamps that carry a zone ('Z' or an offset); None otherwise."""
    if not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def local_time(dt: datetime, with_date: bool = True) -> str:
    local = dt.astimezone(timezone(timedelta(minutes=config.ALERT_UTC_OFFSET_MINUTES)))
    fmt = "%Y-%m-%d %H:%M" if with_date else "%H:%M"
    return f"{local.strftime(fmt)} {config.ALERT_TIMEZONE_LABEL}".strip()


def display_time(ts: Any) -> Optional[str]:
    """Local time for zone-aware timestamps; anything else is shown as recorded."""
    dt = parse_time(ts)
    return local_time(dt) if dt else (str(ts) if ts else None)


def delay_note(data: Dict[str, Any], now: Optional[float] = None) -> Optional[str]:
    """'DELAYED: seen 14:32 IST (47 min ago)' when the message goes out late, else None."""
    dt = parse_time(data.get("timestamp"))
    if dt is None:
        return None
    age = (time.time() if now is None else now) - dt.timestamp()
    if age < config.ALERT_STALE_SECONDS:
        return None
    return f"⏳ DELAYED: seen {local_time(dt, with_date=age >= 86400)} ({int(age // 60)} min ago)"


def title(event: Union[AlertEvent, Dict[str, Any]]) -> str:
    return TITLES.get(_data(event).get("kind") or "", DEFAULT_TITLE)


def render_long(event: Union[AlertEvent, Dict[str, Any]], now: Optional[float] = None) -> str:
    """Full message for Telegram and ntfy."""
    data = _data(event)
    kind = data.get("kind")
    blocks = []
    note = delay_note(data, now)
    if note:
        blocks.append(note)
    blocks.append(TITLES.get(kind or "", DEFAULT_TITLE))

    place = []
    if config.SITE_NAME:
        place.append(f"Site: {config.SITE_NAME}")
    if data.get("camera_id"):
        place.append(f"Camera: {data['camera_id']}")
    if place:
        blocks.append("\n".join(place))

    if data.get("message"):
        blocks.append(data["message"])

    if kind not in (KIND_ALL_CLEAR, KIND_SYSTEM, KIND_REPORT):
        risk_lines = []
        if "risk_level" in data:
            risk_lines.append(f"Risk: {data['risk_level']}")
        if "risk_score" in data:
            risk_lines.append(f"Score: {data['risk_score']}")
        c = data.get("confidence")
        if isinstance(c, (int, float)):
            risk_lines.append(f"Confidence: {int(round(c * 100)) if c <= 1.0 else int(round(c))}%")
        if risk_lines:
            blocks.append("\n".join(risk_lines))

        track_lines = []
        if "track_id" in data:
            track_lines.append(f"Track: #{data['track_id']}")
        if "group_size" in data:
            track_lines.append(f"Group Size: {data['group_size']}")
        if track_lines:
            blocks.append("\n".join(track_lines))

        geo_lines = []
        if "place" in data:
            geo_lines.append(f"Place: {data['place']}")
        if "zone" in data:
            geo_lines.append(f"Zone: {data['zone']}")
        if "distance_m" in data:
            d = data["distance_m"]
            geo_lines.append(f"Distance: {int(round(d))} m" if isinstance(d, (int, float)) else f"Distance: {d}")
        if "movement" in data:
            geo_lines.append(f"Movement: {data['movement']}")
        if geo_lines:
            blocks.append("\n".join(geo_lines))

        reasons = data.get("reasons")
        if isinstance(reasons, list) and reasons:
            blocks.append("Assessment Reasons:\n" + "\n".join(f"• {r}" for r in reasons[:3]))

    shown = display_time(data.get("timestamp"))
    if shown:
        blocks.append(f"Time: {shown}")
    if config.SITE_MAP_URL:
        blocks.append(f"Map: {config.SITE_MAP_URL}")
    if "simulation" in data:
        blocks.append(f"Mode: {'SIMULATION' if data['simulation'] else 'LIVE'}")
    return "\n\n".join(blocks)


class _Blank(dict):
    def __missing__(self, key):
        return ""


def render_sms(event: Union[AlertEvent, Dict[str, Any]], now: Optional[float] = None) -> str:
    """
    Short text from config.ALERT_SMS_TEMPLATE. Indian SMS must match a DLT-approved template, so the text is only
    the template with its {placeholders} filled; unknown placeholders become empty rather than failing the alert.
    """
    data = _data(event)
    kind = data.get("kind") or KIND_ALERT
    dt = parse_time(data.get("timestamp"))
    note = delay_note(data, now)
    fields = _Blank(
        kind=kind.replace("_", " "),
        level=data.get("risk_level", ""),
        site=config.SITE_NAME or "-",
        camera=data.get("camera_id", ""),
        place=data.get("place") or f"cam {data.get('camera_id', '')}".strip(),
        time=(local_time(dt, with_date=False) if dt else display_time(data.get("timestamp")) or ""),
        action=data.get("message") or SMS_ACTIONS.get(kind, SMS_DEFAULT_ACTION),
        delayed="DELAYED " if note else "",
        incident=data.get("incident_id", ""),
    )
    return config.ALERT_SMS_TEMPLATE.format_map(fields)
