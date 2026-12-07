from tts_sentence_utils import normalize_tts_text


def test_authoritative_pronunciation_rewrites():
    spoken, rules = normalize_tts_text("Mr. Smith said it's 3:02am in 1992. Mom says w-we are fine.")
    assert "mister Smith" in spoken
    assert "3 oh two am" in spoken
    assert "nineteen ninety two" in spoken
    assert "mum" in spoken
    assert "wuh-we" in spoken
    assert {"honorifics", "clock_time", "context_years", "mom_to_mum", "intentional_stutters"} <= set(rules)


def test_apostrophe_cleanup_keeps_contractions_speakable():
    spoken, _ = normalize_tts_text("Dr. O’Neil said, ‘I-i can’t.’")
    assert "doctor O'Neil" in spoken
    assert "eye-i can't" in spoken


def test_four_digit_code_without_date_context_is_not_guessed_as_year():
    spoken, _ = normalize_tts_text("The code is 1992.")
    assert "1992" in spoken
    assert "nineteen ninety two" not in spoken


def test_contextual_years_use_twenty_twenty_style_after_2009():
    assert normalize_tts_text("in 2027")[0] == "in twenty twenty seven"
    assert normalize_tts_text("dated 1992")[0] == "dated nineteen ninety two"
    assert normalize_tts_text("in 2012")[0] == "in twenty twelve"
    assert normalize_tts_text("in 2007")[0] == "in two thousand and seven"
    assert normalize_tts_text("in 2000")[0] == "in two thousand"

