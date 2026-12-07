from pathlib import Path
from PIL import Image
p=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_001/thumbnail.png')
out=p.with_name('thumbnail_youtube.jpg')
im=Image.open(p).convert('RGB')
for q in (92,88,84,80,75):
    im.save(out,'JPEG',quality=q,optimize=True,progressive=True)
    if out.stat().st_size <= 2*1024*1024: break
print(out, out.stat().st_size)
