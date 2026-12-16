"""
OASIS Common Alerting Protocol 1.2 (CAP) for Zogan alerts, the XML format NDMA SACHET and many alert
aggregators take in. Used by the webhook channel (src/zogan/alerts/channels.py) when WEBHOOK_FORMAT = "cap".

Mapping:
  ALERT                    msgType Alert, responseType Avoid
  UPDATE / REMINDER / ESC  msgType Update, references the incident's first message when this process sent it
  ALL_CLEAR                msgType Update, responseType AllClear, urgency Past
  SYSTEM                   status System (device health, not an elephant)
  simulated location       status Exercise, so a demo never reads as a real alert
Certainty is "Likely": a confirmed detection is still a model's judgement, not a ranger's sighting. A REPORT
(a person's /report in the bot) is "Observed".
The area has a <circle> only when CAP_AREA_CIRCLE is set, so demo coordinates never go out.
"""

import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Dict, Tuple

from zogan import config
from zogan.alerts.messages import KIND_ALERT, KIND_ALL_CLEAR, KIND_REPORT, KIND_SYSTEM, render_long, title
from zogan.alerts.models import AlertEvent

NAMESPACE = "urn:oasis:names:tc:emergency:cap:1.2"
URGENCY = {"CRITICAL": "Immediate", "HIGH": "Immediate", "MEDIUM": "Expected", "LOW": "Future"}
SEVERITY = {"CRITICAL": "Severe", "HIGH": "Moderate", "MEDIUM": "Minor", "LOW": "Minor"}

# incident_id -> (identifier, sent) of the incident's first message, for <references> in later updates.
# shortcut: in memory, so updates after a restart carry no <references>; persist it if a receiver needs them.
_first_message: Dict[str, Tuple[str, str]] = {}


def cap_time(timestamp: str) -> str:
    """CAP dateTime: seconds precision with an explicit offset ("Z" is not allowed)."""
    try:
        dt = datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.replace(microsecond=0).isoformat()


def sender() -> str:
    return config.CAP_SENDER or f"{config.DEVICE_ID}@zogan"


def render_cap(event: AlertEvent) -> bytes:
    kind = event.kind or KIND_ALERT
    level = (event.alert_level or "HIGH").upper()
    sent = cap_time(event.timestamp)

    root = ET.Element("alert", xmlns=NAMESPACE)

    def add(parent, tag, text):
        ET.SubElement(parent, tag).text = str(text)

    add(root, "identifier", event.event_id)
    add(root, "sender", sender())
    add(root, "sent", sent)
    status = "System" if kind == KIND_SYSTEM else "Exercise" if event.simulation_mode else "Actual"
    add(root, "status", status)
    first = _first_message.get(event.incident_id) if event.incident_id else None
    add(root, "msgType", "Alert" if kind in (KIND_ALERT, KIND_SYSTEM) or not first else "Update")
    add(root, "scope", "Public")
    if first and kind not in (KIND_ALERT, KIND_SYSTEM):
        add(root, "references", f"{sender()},{first[0]},{first[1]}")
    if event.incident_id:
        add(root, "incidents", event.incident_id)
    if kind == KIND_ALERT and event.incident_id:
        _first_message[event.incident_id] = (event.event_id, sent)

    info = ET.SubElement(root, "info")
    add(info, "language", "en-IN")
    add(info, "category", "Infra" if kind == KIND_SYSTEM else "Safety")
    add(info, "event", "Zogan camera status" if kind == KIND_SYSTEM else "Wild elephant near people")
    if kind == KIND_ALL_CLEAR:
        add(info, "responseType", "AllClear")
        urgency, severity = "Past", "Minor"
    elif kind == KIND_SYSTEM:
        add(info, "responseType", "None")
        urgency, severity = "Unknown", "Unknown"
    else:
        add(info, "responseType", "Avoid")
        urgency, severity = URGENCY.get(level, "Immediate"), SEVERITY.get(level, "Moderate")
    add(info, "urgency", urgency)
    add(info, "severity", severity)
    add(info, "certainty", "Observed" if kind == KIND_REPORT else "Likely")
    add(info, "senderName", config.SITE_NAME or "Project Zogan")
    add(info, "headline", title(event))
    add(info, "description", render_long(event))
    for name, value in (("zogan_incident", event.incident_id), ("zogan_risk_score", event.risk_score)):
        if value is not None:
            param = ET.SubElement(info, "parameter")
            add(param, "valueName", name)
            add(param, "value", value)

    area = ET.SubElement(info, "area")
    place = [p for p in (config.SITE_NAME, f"camera {event.camera_id}" if event.camera_id else "") if p]
    add(area, "areaDesc", ", ".join(place) or config.DEVICE_ID)
    if config.CAP_AREA_CIRCLE:
        add(area, "circle", config.CAP_AREA_CIRCLE)

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
