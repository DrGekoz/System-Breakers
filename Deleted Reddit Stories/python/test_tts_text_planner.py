import hashlib
import tts_text_planner as p


def test_single_quote_speech_vs_term_and_apostrophe():
    xs=p.quote_candidates("He said, 'got the author's writing style like this'.")
    assert any(x["body"]=="got the author's writing style like this" and x["attributed"] for x in xs)
    assert p.quote_candidates("The author's style includes don't and it's") == []
    term=p.quote_candidates("The word 'important' mattered.")
    assert term and term[0]["term_context"]


def test_bracket_nested_and_markdown_link():
    xs=p.bracket_candidates("[she (whispers)] and [More](https://example.com)")
    assert any(x["body"]=="she (whispers)" for x in xs)
    assert not any(x["body"].startswith("More") for x in xs)


def test_apply_keeps_facts_and_removes_stage_direction():
    text="He (only twelve) whispered [softly]."
    spans=[{"start":3,"end":16,"text":"(only twelve)","body":"only twelve","kind":"bracket_span","classification":"genuine_information"},
           {"start":26,"end":35,"text":"[softly]","body":"softly","kind":"bracket_span","classification":"stage_direction","delivery_style":"quiet"}]
    receipt={"source_sha256":hashlib.sha256(text.encode()).hexdigest(),"speakable":True,"spans":spans}
    spoken,style,_=p.apply_decisions(text,receipt)
    assert "only twelve" in spoken and "softly" not in spoken and style=="quiet, hushed delivery"


def test_cached_llm_classification_preserves_facts_emphasizes_terms_and_maps_stage_directions(tmp_path):
    text="She described the 'living unit' as strange. [whispering] (only twelve)"
    calls=[]
    def fake(prompt):
        calls.append(prompt)
        span=prompt.rsplit('Span: ',1)[-1].splitlines()[0]
        if span=='[whispering]': return '{"classification":"stage_direction","delivery_style":"quiet","rationale":"delivery"}'
        if span=='(only twelve)': return '{"classification":"genuine_information","delivery_style":"neutral","rationale":"fact"}'
        if span=="'living unit'": return '{"classification":"quoted_term","delivery_style":"neutral","rationale":"term"}'
        return '{"classification":"dialogue","delivery_style":"neutral","rationale":"speech"}'
    output,style,receipt=p.classify_cached(text,tmp_path/'r.json',fake)
    assert 'only twelve' in output and 'whispering' not in output
    assert 'living unit' in output and '"living unit"' not in output
    assert 'hushed delivery' in style and 'emphasize' in style
    before=len(calls)
    output2,style2,_=p.classify_cached(text,tmp_path/'r.json',lambda _: (_ for _ in ()).throw(AssertionError('cache miss')))
    assert (output2,style2)==(output,style) and len(calls)==before


def test_uncertain_fails_closed():
    text="A [maybe] fact."
    r={"source_sha256":hashlib.sha256(text.encode()).hexdigest(),"speakable":False,"spans":[]}
    try: p.apply_decisions(text,r)
    except ValueError: return
    assert False, "uncertain must block"


def test_classifier_failure_uses_conservative_narration_fallback():
    text="She said, 'hello'. (factual detail) [laughs]"
    receipt=p.classify_passage(text,lambda _: "not valid JSON")
    assert receipt["speakable"] is True
    classes={row["text"]:row["classification"] for row in receipt["spans"]}
    assert classes["'hello'"]=="quoted_term"
    assert classes["(factual detail)"]=="genuine_information"
    assert classes["[laughs]"]=="stage_direction"
    spoken,_,_=p.apply_decisions(text,receipt)
    assert "factual detail" in spoken and "hello" in spoken and "laughs" not in spoken

