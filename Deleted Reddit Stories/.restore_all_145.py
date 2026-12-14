from pathlib import Path

# ---------------- queue_admin: tail run + override authors ----------------
p = Path('python/queue_admin.py'); s = p.read_text(encoding='utf-8')

# 1) alternation helper: paired prefix + legal tail run of one kind
anchor = 'def proof_eligible_authors('
assert s.count(anchor) == 1
helper = '''def alternation_ok(kinds: list) -> bool:
    """True when `kinds` alternates, allowing one trailing run of a single kind.

    Strict Stories/Confessions alternation is required for the paired region. When
    one pool runs dry the remaining kind is queued as a tail run so eligible
    Stories are never withheld from the queue purely for lack of a partner
    (Joe, 2026-10-09: "we want those 145 stories back").
    """
    i = 1
    while i < len(kinds) and kinds[i] != kinds[i - 1]:
        i += 1
    if i >= len(kinds):
        return True
    return all(k == kinds[i] for k in kinds[i:])


'''
s = s.replace(anchor, helper + anchor, 1)

# 2) owner-override authors are eligible too
old = '''    exempt = {str(a).strip().casefold() for a in proof_data.get("exempt_authors", []) if str(a).strip()}'''
assert s.count(old) == 1
s = s.replace(old, '''    exempt = {str(a).strip().casefold() for a in proof_data.get("exempt_authors", []) if str(a).strip()}
    exempt |= {str(a).strip().casefold() for a in proof_data.get("owner_override_authors", []) if str(a).strip()}''', 1)

# 3) pre-write gate uses alternation_ok
old = '''    if any(proposed_kinds[i] == proposed_kinds[i-1] for i in range(1, len(proposed_kinds))):
        raise RuntimeError(f"strict alternation gate failed before write: {proposed_kinds}")'''
assert s.count(old) == 1
s = s.replace(old, '''    if not alternation_ok(proposed_kinds):
        raise RuntimeError(f"alternation gate failed before write (only a single trailing run is allowed): {proposed_kinds}")''', 1)

# 4) pack loop continues with the remaining kind instead of stopping
old = '''    next_kind = first_kind
    while pools_packed["reddit_stories_submitted"] or pools_packed["confessions_scraped"]:
        if not pools_packed[next_kind]:
            break
        plan.append((next_kind, pools_packed[next_kind].pop(0)))
        next_kind = "confessions_scraped" if next_kind == "reddit_stories_submitted" else "reddit_stories_submitted"'''
assert s.count(old) == 1
new = '''    next_kind = first_kind
    while pools_packed["reddit_stories_submitted"] or pools_packed["confessions_scraped"]:
        other = ("confessions_scraped" if next_kind == "reddit_stories_submitted"
                 else "reddit_stories_submitted")
        if not pools_packed[next_kind]:
            if not pools_packed[other]:
                break
            # One pool is exhausted: queue the remainder as a single trailing run
            # rather than withholding eligible episodes for want of a partner.
            next_kind = other
        plan.append((next_kind, pools_packed[next_kind].pop(0)))
        next_kind = ("confessions_scraped" if next_kind == "reddit_stories_submitted"
                     else "reddit_stories_submitted")'''
s = s.replace(old, new, 1)
p.write_text(s, encoding='utf-8')
print('queue_admin: tail run + owner-override authors wired')

# ---------------- master: proof audit unions exempt/override ----------------
m = Path('python/drs_master_discovery.py'); t = m.read_text(encoding='utf-8')
old = '''    authors={str(x.get("author") or "").strip().casefold():x for x in ledger.get("entries",[])'''
assert t.count(old) == 1
t = t.replace(old, '''    _exempt={str(a).strip().casefold() for a in ledger.get("exempt_authors",[]) if str(a).strip()}
    _exempt|={str(a).strip().casefold() for a in ledger.get("owner_override_authors",[]) if str(a).strip()}
    authors={str(x.get("author") or "").strip().casefold():x for x in ledger.get("entries",[])''', 1)
old = '''            (good if author in authors else bad).append(row)'''
assert t.count(old) == 1
t = t.replace(old, '''            (good if (author in authors or author in _exempt) else bad).append(row)''', 1)
old = '''    verified=[]
    for x in good:
        receipt=authors[str(x['author']).strip().casefold()]'''
assert t.count(old) == 1
t = t.replace(old, '''    verified=[]
    for x in good:
        receipt=authors.get(str(x['author']).strip().casefold(), {})''', 1)
m.write_text(t, encoding='utf-8')
print('master: proof audit unions exempt/override authors')
