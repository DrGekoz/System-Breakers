import pytest
from video_core.editorial import source_plan, decode_script
from video_core.llm import LLM, LLMError


def sample():
    return [dict(title='Deep', url='https://example.org/deep', tier=4),
            dict(title='Surface',url='https://example.org/surface',tier=1),
            dict(title='Duplicate',url='https://example.org/surface?ref=rss',tier=1)]


def test_sorts_iceburg_tiers_allots_by_depth_and_dedupes_sources():
    plan=source_plan(sample(),114,'iceberg')
    assert [x.title for x in plan]==['Surface','Deep']
    assert plan[1].words>plan[0].words


def test_unknown_ids_and_repeated_paragraphs_do_not_reach_tts():
    plan=source_plan(sample(),16,'iceberg')
    script={'cold_open':'Let us begin.', 'items':[{'source_id':'BAD','paragraphs':['First tell the story.']}], 'sign_off':'This is the end.'}
    with pytest.raises(ValueError,match='unknown'):
        decode_script(script,plan,16)
    script['items']=[{'source_id':s.id,'paragraphs':['First tell the story.']} for s in plan]
    with pytest.raises(ValueError,match='repeated narration'):
        decode_script(script,plan,16)


def test_validated_copy_uses_source_metadata_and_canonical_order():
    plan=source_plan(sample(),16,'iceberg')
    script={'cold_open':'Let us begin.', 'items':[
        {'source_id':plan[1].id,'paragraphs':['First inspect the implementation.']},
        {'source_id':plan[0].id,'paragraphs':['Start with the basics.'],'url':'https://invented.test'}],
        'sign_off':'This is the end.'}
    blocks, count=decode_script(script,plan,16,1)
    assert [b['url'] for b in blocks[1:-1]]==[x.url for x in plan]
    assert count==15


def test_runtime_slate_fills_with_distinct_sources_not_duplicate_headlines():
    titles=['New geothermal drilling method','Apple releases a compact handset','Python adds free threading',
            'A new rail computing network','Japanese orbital telescope opens','Quantum battery team publishes data',
            'Linux scheduler moves forward','Australia adds two internet cables']
    evidence='The supplied article includes dates, places, attributed statements, a documented sequence of events, reported outcomes and comparisons, practical constraints, multiple perspectives, original reporting, checked numbers, named participants, contextual background, an explanation of the present change, its consequences for people using the product, and several details about how the institution arrived at the decision. The reporting also describes the timeline, alternatives considered, and prior attempts.'
    rows=[{'title':t,'url':f'https://example.org/{i}','summary':evidence} for i,t in enumerate(titles)]
    rows.insert(1,{'title':'Geothermal drilling gets a new method','url':'https://news.example.net/dup','summary':evidence})
    rows[1]['title']='A new geothermal drilling method'
    plan=source_plan(rows,2205,'radio',production=True)
    assert [s.title for s in plan]==titles
    with pytest.raises(ValueError,match='needs 8 distinct'):
        source_plan(rows[:-1],2205,'radio',production=True)


def test_iceburg_reserves_room_for_each_tier_from_a_surplus():
    names='sable,scarlet,orange,orange cable,platinum,chartreuse,mauve,amber,azure,bronze,rust,lavender,teal,silver,lemon,calcite,sapphire,granite,ruby,shadow,ivory,jade,copper,marble'.split(',')
    rows=[dict(title=t,url=f'https://example.org/{i}',summary='The entry explains how the documented system works, the audience it serves, the original problem it solved, and why the implementation was unusually specialized.',tier=1 if i<20 else i-18) for i,t in enumerate(names)]
    plan=source_plan(rows,2600,'iceberg',production=True)
    assert len(plan)==18 and {s.tier for s in plan}=={1,2,3,4,5}


def test_production_rejects_light_rephrasing_between_blocks():
    plan=source_plan(sample(),48,'iceberg')
    repeat='The first generation of this system bundled both the client and server in one installer.'
    data={'cold_open':'This release changes the installation model.', 'items':[
        {'source_id':plan[0].id,'paragraphs':[repeat]},
        {'source_id':plan[1].id,'paragraphs':[repeat.replace('installer','package')]}
    ],'sign_off':'That is the main distinction between the two versions.'}
    with pytest.raises(ValueError,match='lightly rephrased'):
        decode_script(data,plan,48,1,production=True)


def test_rejects_interactive_model_before_resolving_credentials():
    with pytest.raises(LLMError,match='requires deepseek-v4.1-flash'):
        LLM(model='gpt-6.2-sol')
