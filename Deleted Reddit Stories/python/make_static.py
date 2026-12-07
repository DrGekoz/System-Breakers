from PIL import Image
import random
W,H=2560,1440
im=Image.new('RGB',(W,H)); p=im.load()
for y in range(H):
 for x in range(W):
  v=random.randrange(256); p[x,y]=(v,v,v)
im.save(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/cache/tv_static.png')
