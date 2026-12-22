"""The subscriber and phone lists decide who is warned: a damaged file must never cost the whole list."""

import pytest

from zogan import config
from zogan.alerts import channels, subscribers
from zogan.alerts.subscribers import PhoneBook, SubscriberStore


def test_a_torn_file_is_kept_aside_not_overwritten(capsys):
    store = SubscriberStore()
    for i in range(20):
        store.request(str(i), f"Person {i}")
        store.decide(str(i), True, "admin")
    torn = store.path.read_text(encoding="utf-8")[:-10]
    store.path.write_text(torn, encoding="utf-8")

    store.request("99", "Newcomer")

    assert list(store.by_status("pending")) == ["99"]
    [kept] = store.path.parent.glob(store.path.name + ".corrupt-*")
    assert kept.read_text(encoding="utf-8") == torn and str(kept) in capsys.readouterr().out


@pytest.mark.parametrize("text", ["[]", '{"phones": []}', "\x00\x00\x00"])
def test_valid_json_of_the_wrong_shape_is_also_kept(text):
    book = PhoneBook()
    book.path.write_text(text, encoding="utf-8")
    assert book.add("+919876543210", "Asha", by="1") and list(book.numbers()) == ["+919876543210"]
    assert len(list(book.path.parent.glob(book.path.name + ".corrupt-*"))) == 1


def test_a_file_that_cannot_be_read_now_is_never_replaced(monkeypatch):
    book = PhoneBook()
    book.add("+919876543210", "Asha", by="1")
    before = book.path.read_bytes()

    def locked(self, **kwargs):
        raise PermissionError("in use")

    with monkeypatch.context() as m:
        m.setattr(subscribers.Path, "read_text", locked)
        with pytest.raises(PermissionError):
            book.add("+919876500000", "Ravi", by="1")
        m.setattr(config, "ALERT_SMS_RECIPIENTS", ["+911111111111"])
        assert channels.sms_recipients() == ["+911111111111"]  # the numbers in device.yaml still get the alert
    assert book.path.read_bytes() == before


def test_writes_are_flushed_to_disk(monkeypatch):
    written = []
    monkeypatch.setattr(subscribers, "write_durably", lambda path, text: written.append(path))
    PhoneBook().add("+919876543210", "Asha", by="1")
    SubscriberStore().request("1", "Ravi")
    assert [p.name for p in written] == ["sms_recipients.json", "subscribers.json"]
