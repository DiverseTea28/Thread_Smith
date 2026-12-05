import json,sys,re
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
root=Path(sys.argv[1]); out=Path(sys.argv[2]); out.mkdir(parents=True,exist_ok=True)
items=json.load(open(Path(__file__).with_name('shirt_list.json')))
safe=lambda u:re.sub(r"[^A-Za-z0-9_-]","_",u)[:120]
TW,TH,COLS,ROWS=260,260,6,4
try: font=ImageFont.truetype("arial.ttf",14)
except: font=ImageFont.load_default()
first=None
for p in range(0,len(items),COLS*ROWS):
    sheet=Image.new("RGB",(COLS*TW,ROWS*(TH+18)),"white"); d=ImageDraw.Draw(sheet)
    for k,it in enumerate(items[p:p+COLS*ROWS]):
        x,y=(k%COLS)*TW,(k//COLS)*(TH+18)
        f=root/"_state"/"thumbs"/(safe(it['uid'])+".jpg")
        if f.is_file():
            im=Image.open(f).convert("RGB")
            if first is None: first=im.size; print("thumb size",im.size)
            im.thumbnail((TW-4,TH)); sheet.paste(im,(x+2,y+18))
        else: d.text((x+5,y+40),"NO PICTURE",fill="red",font=font)
        d.text((x+3,y+1),f"{it['id']} {it['name'][:26]}",fill="black",font=font)
    sheet.save(out/f"sheet_{p//(COLS*ROWS):02d}.jpg",quality=80)
print("sheets",(len(items)+COLS*ROWS-1)//(COLS*ROWS))
