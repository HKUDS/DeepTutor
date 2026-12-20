"""Arabic runtime messages keep the same format contract as other locales."""

from collections import Counter
from string import Formatter

import pytest

from deeptutor.services.i18n import _MESSAGES, _parse_language, t


@pytest.mark.parametrize("raw", ["ar", "AR", "ar-SA", "ar_EG", "Arabic", "العربية"])
def test_runtime_messages_accept_arabic_variants(raw):
    assert _parse_language(raw) == "ar"
    assert t("api.partner_already_exists", language=raw, name="Ada") == (
        "الرفيق الذكي 'Ada' موجود بالفعل"
    )


def test_arabic_runtime_messages_preserve_every_format_field():
    assert _MESSAGES["ar"].keys() == _MESSAGES["en"].keys()

    def fields(text):
        return Counter(
            (name, spec, conversion)
            for _, name, spec, conversion in Formatter().parse(text)
            if name is not None
        )

    for key, source in _MESSAGES["en"].items():
        assert fields(_MESSAGES["ar"][key]) == fields(source), key
