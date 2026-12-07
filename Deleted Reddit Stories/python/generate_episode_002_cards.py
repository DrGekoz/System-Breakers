import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

BASE = Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories')
EP = BASE / 'episodes' / 'episode_002'
CARDS = EP / 'cards'
CARDS.mkdir(exist_ok=True)
W, H = 2560, 1440
FONT = 'C:/Windows/Fonts/arial.ttf'
BOLD = 'C:/Windows/Fonts/arialbd.ttf'

def wrap(draw, text, font, maxw):
    lines, line = [], ''
    for word in text.split():
        candidate = (line + ' ' + word).strip()
        if draw.textbbox((0, 0), candidate, font=font)[2] <= maxw:
            line = candidate
        else:
            if line: lines.append(line)
            line = word
    if line: lines.append(line)
    return lines

def draw_text(draw, text, x, y, font, fill, maxw, line_h):
    for para in text.split('\n\n'):
        for line in wrap(draw, para, font, maxw):
            draw.text((x, y), line, font=font, fill=fill)
            y += line_h
        y += int(font.size * .65)
    return y

manifest = json.loads((EP / 'tts_manifest.json').read_text(encoding='utf-8'))
stories = {i: json.loads((EP / f'story_{i:02d}.json').read_text(encoding='utf-8')) for i in range(1, 10)}
last_post = None
last_story_card = {}
for p in manifest['parts']:
    story = stories[p['story']]
    im = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rectangle((622, 220, 1938, 1220), fill=(36, 36, 36, 255))
    x, y, maxw = 700, 285, 1100
    title_font = ImageFont.truetype(BOLD, 34)
    meta_font = ImageFont.truetype(FONT, 25)
    body_font = ImageFont.truetype(FONT, 30)
    if p['kind'] == 'comments':
        # Comments deliberately hold the story's Final card on screen.
        final_card = last_story_card.get(p['story'])
        if final_card:
            p['card_path'] = final_card
            p['card_text'] = 'Final card hold during comments'
            continue
        d.text((x, y), 'FINAL', font=title_font, fill=(118, 168, 91)); y += 62
        text = 'Final'
    else:
        first_post = p.get('post_id') != last_post
        if first_post:
            # Reddit-style source header on the first card of every linked post.
            d.text((x, y), f"r/{story['subreddit']}", font=title_font, fill=(118, 168, 91)); y += 52
            d.text((x, y), f"u/{story['author']} · Reddit post", font=meta_font, fill=(146, 152, 158)); y += 48
            d.text((x, y), story['title'], font=title_font, fill=(235, 235, 235)); y += 70
        text = p['spoken_text']
        last_post = p.get('post_id')
    # Reduce font only when necessary; all cards remain within the Reddit panel.
    for size in range(30, 14, -1):
        body_font = ImageFont.truetype(FONT, size)
        lines = sum(len(wrap(d, para, body_font, maxw)) for para in text.split('\n\n'))
        estimated = y + lines * int(size * 1.45) + len(text.split('\n\n')) * int(size * .65)
        if estimated <= 1180: break
    draw_text(d, text.lower(), x, y, body_font, (213, 217, 220), maxw, int(size * 1.45))
    out = CARDS / f'part_{p["part"]:03d}.png'
    im.save(out)
    p['card_path'] = str(out)
    p['card_text'] = text
    last_story_card[p['story']] = str(out)
(EP / 'tts_manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
print(f'[CARDS] {len(manifest["parts"])}')
