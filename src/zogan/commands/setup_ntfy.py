"""
One-command ntfy phone-push setup.

    zogan ntfy-setup                 # make a secret topic (or reuse the saved one) and send a test
    zogan ntfy-setup --level CRITICAL  # test the urgent sound (rings through Do Not Disturb)
    zogan ntfy-setup --topic NAME    # use a topic you already subscribed to
    zogan ntfy-setup --new           # replace the topic (e.g. it leaked)

The topic is saved as NTFY_TOPIC in the device config (config/device.yaml, git-ignored). On ntfy.sh a topic
name is the only thing protecting the alerts, so it is long and random. See docs/ALERTING.md.
"""

from typing import Optional
import argparse
import secrets
import sys


from zogan import config  # noqa: E402
from zogan.alerts.channels import send_ntfy  # noqa: E402
from zogan.alerts.models import AlertEvent  # noqa: E402
from zogan.config.device import DEFAULT_PATH, resolve_device_config_path, write_settings  # noqa: E402

MIN_TOPIC_LENGTH = 16  # shorter public topics are guessable


def new_topic() -> str:
    return "zogan-" + secrets.token_urlsafe(12)


def choose_topic(given: Optional[str] = None, replace: bool = False) -> str:
    if given:
        if len(given) < MIN_TOPIC_LENGTH:
            raise ValueError(
                f"Topic '{given}' is too short to keep secret: use at least {MIN_TOPIC_LENGTH} characters."
            )
        return given
    if config.NTFY_TOPIC and not replace:
        return config.NTFY_TOPIC
    return new_topic()


def send_test(level: str = "HIGH") -> dict:
    event = AlertEvent(
        alert_level=level,
        camera_id=config.DEVICE_ID,
        kind="ALERT",
        event_id=f"zogan-test-{secrets.token_hex(4)}",
        message="🧪 TEST ALERT: no elephant. Checking that ntfy push reaches this phone.",
    )
    return send_ntfy(event)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Set up ntfy phone push for Project Zogan.")
    parser.add_argument("--topic", help="Use this topic instead of a generated one")
    parser.add_argument("--new", action="store_true", help="Replace the saved topic with a new random one")
    parser.add_argument("--level", choices=["HIGH", "CRITICAL"], default="HIGH", help="Level of the test alert")
    parser.add_argument("--no-test", action="store_true", help="Only save the topic")
    args = parser.parse_args(argv)

    try:
        topic = choose_topic(args.topic, args.new)
    except ValueError as e:
        print(e)
        return 2
    path = resolve_device_config_path() or DEFAULT_PATH
    if topic != config.NTFY_TOPIC:
        write_settings(path, {"NTFY_TOPIC": topic})
        config.NTFY_TOPIC = topic
        print(f"Saved NTFY_TOPIC in {path}")

    server = config.NTFY_SERVER.rstrip("/")
    print(
        f"\nTopic: {topic}\n"
        "Keep it private: anyone who knows it can read the alerts.\n\n"
        "On each phone that should get alerts:\n"
        "  1. Install the ntfy app (Play Store / App Store).\n"
        f"  2. Tap +, enter the topic above, server {server}, Subscribe.\n"
        f"     (Or open {server}/{topic} on the phone and choose Subscribe.)\n"
        "  3. Android: Settings > Apps > ntfy > Battery > Unrestricted, and in ntfy allow urgent messages\n"
        "     to override Do Not Disturb, so CRITICAL alerts ring at night.\n"
    )
    if args.no_test:
        return 0
    res = send_test(args.level)
    if res.get("success"):
        print(f"Test {args.level} alert sent. It should be on the subscribed phones within seconds.")
        return 0
    print(f"Test alert failed: {res.get('error') or res.get('status')}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
