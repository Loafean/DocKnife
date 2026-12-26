import pytest

from docknife.rules import PRESETS, Rule, RuleError


def found(rule, string):
    return [m.group() for m in rule.compile().finditer(string)]


def test_literal_options():
    assert found(Rule("jan"), "Jan Janet adios") == ["Jan", "Jan"]
    assert found(Rule("jan", whole_word=True), "Jan Janet jan.") == ["Jan", "jan"]
    assert found(Rule("Jan", match_case=True), "jan Jan") == ["Jan"]
    assert found(Rule("Jan Jansen"), "Jan\nJansen, Jan   Jansen") == ["Jan\nJansen", "Jan   Jansen"]
    assert found(Rule("a.c"), "abc a.c") == ["a.c"]
    assert found(Rule("06-123"), "06–123") == ["06–123"]
    assert found(Rule("€"), "€5 and €6") == ["€", "€"]


def test_ignore_spacing():
    rule = Rule("NL12 ABNA 0123 4567 89", ignore_spacing=True)
    for variant in ("NL12ABNA0123456789", "NL12 ABNA 0123 4567 89", "NL12.ABNA.0123.4567.89", "NL12 ABNA 0123\n4567 89"):
        assert found(rule, variant) == [variant]


@pytest.mark.parametrize("rule", [Rule("  "), Rule("(", regex=True), Rule("x*", regex=True), Rule("- -", ignore_spacing=True)])
def test_unusable_rules_are_refused(rule):
    with pytest.raises(RuleError):
        rule.compile()


@pytest.mark.parametrize(
    ("name", "yes", "no"),
    [
        ("E-mail address", ["jan.v+x@mail.example.com"], ["jan at example", "@handle"]),
        ("IBAN", ["NL91 ABNA 0417 1643 00", "NL91ABNA0417164300", "BE68 5390 0754 7034", "DE89370400440532013000"], ["NL91", "AB12 CD"]),
        ("Dutch phone number", ["06-12345678", "+31 6 1234 5678", "0031612345678", "076 123 45 67", "+31 (0)6 12345678"], ["0612", "12345678901"]),
        ("Dutch postcode", ["4811 AB", "4811AB"], ["0811 AB", "48111 AB"]),
        ("BSN (any 9-digit number)", ["123456782", "123.456.782"], ["1234567820", "12345678"]),
        ("Phone number with +country code",
         ["+31 6 1234 5678", "+1 415-555-0132", "+44 20 7946 0958", "+49 (0)30 1234567", "+32470123456"],
         ["+5", "0612345678", "12345678", "+31 6"]),
        ("Payment card number (any 13-19 digits)",
         ["4111 1111 1111 1111", "4111-1111-1111-1111", "378282246310005"],
         ["1234 5678", "123456782", "4111 1111 1111 1111 1111 1"]),
    ],
)  # fmt: skip
def test_presets(name, yes, no):
    rule = Rule(PRESETS[name], regex=True, match_case=name in ("IBAN", "Dutch postcode"))
    for text in yes:
        assert found(rule, f"x {text} y") == [text]
    for text in no:
        assert found(rule, f"x {text} y") == []
