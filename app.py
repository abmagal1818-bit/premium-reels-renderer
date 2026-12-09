import os, uuid, subprocess, math
from pathlib import Path
from urllib.parse import urlparse
import requests
from flask import Flask, request, jsonify, send_from_directory
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

APP = Flask(__name__)
from app_story import story_bp
APP.register_blueprint(story_bp)
from app_post import post_bp
APP.register_blueprint(post_bp)
from app_ficha import ficha_bp
APP.register_blueprint(ficha_bp)
def log(msg):
    print(f"[a76-renderer] {msg}", flush=True)
BASE = Path(__file__).parent
TMP = BASE / "tmp"
VIDEOS = BASE / "videos"
TMP.mkdir(exist_ok=True)
VIDEOS.mkdir(exist_ok=True)

W,H,FPS = 1080,1920,30
RED=(235,35,42); WHITE=(248,248,248); BLACK=(5,5,5)
FONT_CANDIDATES = {
    "cond": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSansCondensed-Bold.ttf",
        "/usr/local/lib/python3.12/site-packages/PIL/fonts/DejaVuSansCondensed-Bold.ttf",
    ],
    "bold": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        "/usr/local/lib/python3.12/site-packages/PIL/fonts/DejaVuSans-Bold.ttf",
    ],
    "reg": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/usr/local/lib/python3.12/site-packages/PIL/fonts/DejaVuSans.ttf",
    ],
}

def resolve_font(kind):
    for p in FONT_CANDIDATES[kind]:
        if os.path.exists(p):
            return p
    # fc-match is installed with fontconfig pulled by Debian font packages in most images.
    try:
        family = {"cond":"DejaVu Sans Condensed:style=Bold","bold":"DejaVu Sans:style=Bold","reg":"DejaVu Sans"}[kind]
        p = subprocess.check_output(["fc-match","-f","%{file}",family], text=True).strip()
        if p and os.path.exists(p):
            return p
    except Exception:
        pass
    return None

FONT_COND=resolve_font("cond")
FONT_BOLD=resolve_font("bold")
FONT_REG=resolve_font("reg")

LOGO_URL=os.environ.get("A76_LOGO_URL") or "https://graph.facebook.com/1450002648203487/picture?type=large"
MUSIC_URL=os.environ.get("A76_MUSIC_URL","")

SUPABASE_URL=os.environ.get("SUPABASE_URL","").rstrip("/")
SUPABASE_BUCKET=os.environ.get("SUPABASE_BUCKET","")
SUPABASE_SERVICE_KEY=os.environ.get("SUPABASE_SERVICE_KEY","")
SUPABASE_REELS_FOLDER=os.environ.get("SUPABASE_REELS_FOLDER","")

def F(path,size):
    if path:
        try:
            return ImageFont.truetype(path,size)
        except Exception:
            pass
    # Last-resort fallback prevents "cannot open resource".
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size)
    except Exception:
        return ImageFont.load_default()

def download(url, dest):
    r=requests.get(url,timeout=40)
    r.raise_for_status()
    dest.write_bytes(r.content)
    return dest

def clean_logo(path):
    logo=Image.open(path).convert("RGBA")
    pix=logo.load()
    for y in range(logo.height):
        for x in range(logo.width):
            r,g,b,a=pix[x,y]
            lum=max(r,g,b)
            alpha=max(0,min(255,int((lum-10)*7.5)))
            pix[x,y]=(r,g,b,alpha)
    bb=logo.getbbox()
    return logo.crop(bb) if bb else logo

def make_bg(photo):
    src=Image.open(photo).convert("RGB")
    scale=max(W/src.width,H/src.height)
    bg=src.resize((int(src.width*scale),int(src.height*scale)),Image.Resampling.LANCZOS)
    l=(bg.width-W)//2; t=(bg.height-H)//2
    bg=bg.crop((l,t,l+W,t+H)).filter(ImageFilter.GaussianBlur(38))
    bg=ImageEnhance.Brightness(bg).enhance(.34).convert("RGBA")
    return Image.alpha_composite(bg,Image.new("RGBA",(W,H),(0,0,0,58)))

def integrated_car(im, photo, top=300, maxw=1070, maxh=760, feather=105):
    # Versão otimizada para pouca RAM/CPU:
    # sem loop Python pixel-a-pixel; cria máscara a partir de retângulos + GaussianBlur.
    src=Image.open(photo).convert("RGB")
    sc=min(maxw/src.width,maxh/src.height)
    fg=src.resize((int(src.width*sc),int(src.height*sc)),Image.Resampling.LANCZOS)
    fg=ImageEnhance.Contrast(fg).enhance(1.05)
    fg=ImageEnhance.Brightness(fg).enhance(1.02).convert("RGBA")
    fw,fh=fg.size
    x=(W-fw)//2

    # Máscara central opaca, bordas suavizadas por blur.
    mask=Image.new("L",(fw,fh),0)
    md=ImageDraw.Draw(mask)
    inset=max(24,min(62, min(fw,fh)//7))
    md.rounded_rectangle(
        (inset,inset,fw-inset,fh-inset),
        radius=max(20,inset//2),
        fill=255
    )
    mask=mask.filter(ImageFilter.GaussianBlur(max(16,inset//3)))
    fg.putalpha(mask)

    # Sombra menor para economizar memória.
    shadow=Image.new("RGBA",(fw+60,fh+60),(0,0,0,0))
    sd=ImageDraw.Draw(shadow)
    sd.rounded_rectangle((30,30,fw+30,fh+30),35,fill=(0,0,0,82))
    shadow=shadow.filter(ImageFilter.GaussianBlur(22))
    im.alpha_composite(shadow,(x-30,top-30))
    im.alpha_composite(fg,(x,top))

    # Libera referências grandes cedo.
    del shadow, mask, fg, src

def center_text(d,y,text,f,fill=WHITE,stroke=0,stroke_fill=BLACK):
    bb=d.textbbox((0,0),text,font=f,stroke_width=stroke)
    d.text(((W-(bb[2]-bb[0]))/2,y),text,font=f,fill=fill,stroke_width=stroke,stroke_fill=stroke_fill)

def icon_calendar(d,cx,cy):
    d.rounded_rectangle((cx-28,cy-24,cx+28,cy+24),6,outline=WHITE,width=4)
    d.line((cx-28,cy-8,cx+28,cy-8),fill=RED,width=4)
    d.line((cx-15,cy-31,cx-15,cy-17),fill=WHITE,width=4)
    d.line((cx+15,cy-31,cx+15,cy-17),fill=WHITE,width=4)

def icon_speed(d,cx,cy):
    d.arc((cx-30,cy-30,cx+30,cy+30),180,360,fill=WHITE,width=5)
    d.line((cx,cy,cx+18,cy-18),fill=RED,width=5)
    d.ellipse((cx-4,cy-4,cx+4,cy+4),fill=WHITE)

def icon_gear(d,cx,cy):
    d.line((cx,cy-27,cx,cy+18),fill=WHITE,width=5)
    d.ellipse((cx-6,cy-33,cx+6,cy-21),outline=RED,width=4)
    d.line((cx-24,cy+18,cx+24,cy+18),fill=WHITE,width=5)
    d.line((cx-20,cy+18,cx-20,cy+30),fill=WHITE,width=4)
    d.line((cx+20,cy+18,cx+20,cy+30),fill=WHITE,width=4)

def icon_fuel(d,cx,cy):
    d.rectangle((cx-20,cy-28,cx+14,cy+28),outline=WHITE,width=4)
    d.rectangle((cx-13,cy-19,cx+7,cy-5),outline=RED,width=3)
    d.arc((cx+10,cy-15,cx+35,cy+25),270,90,fill=RED,width=4)

def fmt_km(v):
    try: return f"{int(float(v)):,}".replace(",",".")+" KM"
    except: return str(v or "")

def fmt_price(v):
    try: return f"{int(float(v)):,}".replace(",",".")
    except: return str(v or "")

def build_frame(photo, logo, data, out):
    gold=(218,174,70)
    im=Image.new("RGBA",(W,H),(8,8,10,255))
    d=ImageDraw.Draw(im)
    def fit(text, width, size, minimum=20):
        while size>minimum and d.textlength(text,font=F(FONT_COND,size))>width:
            size-=2
        return F(FONT_COND,size)
    for offset in range(0,85,4):
        shade=(min(255,135+offset),min(220,100+offset),35+offset//3)
        d.line((0,offset+100,offset+100,0),fill=shade,width=3)
        d.line((W-offset-100,H,W,H-offset-100),fill=shade,width=3)
    # Identidade dourada aprovada, sem logotipo vermelho.
    d.polygon([(200,157),(350,111),(465,54),(570,48),(665,67),(805,119),(910,140),(805,146),(650,95),(570,69),(470,75),(390,115),(630,115),(510,134),(350,133)],fill=gold)
    brand=Image.new("RGBA",(920,130),(0,0,0,0))
    bd=ImageDraw.Draw(brand)
    bf=F(FONT_COND,100)
    bd.text((460,60),"A76 MOTORS",font=bf,fill=gold,anchor="mm")
    brand=brand.transform(brand.size,Image.Transform.AFFINE,(1,-0.20,15,0,1,0),resample=Image.Resampling.BICUBIC)
    im.alpha_composite(brand,(80,155))
    src=Image.open(photo).convert("RGB")
    src.thumbnail((1080,850),Image.Resampling.LANCZOS)
    im.paste(src,((W-src.width)//2,300+(850-src.height)//2))
    ribbon=Image.new("RGBA",(780,150),(0,0,0,0))
    rd=ImageDraw.Draw(ribbon)
    for y in range(150):
        k=1-abs(y-75)/75
        rd.line((0,y,779,y),fill=(int(165+80*k),int(119+80*k),int(35+55*k),255))
    rd.text((390,75),"REPASSE",font=F(FONT_COND,105),fill=(8,8,8),anchor="mm")
    mask=ribbon.getchannel("A")
    md=ImageDraw.Draw(mask)
    for y in range(150):
        edge=750+int(22*math.sin(y*1.7)+9*math.cos(y*3.1))
        md.line((edge,y,779,y),fill=0,width=1)
    ribbon.putalpha(mask)
    ribbon=ribbon.rotate(13,expand=True,resample=Image.Resampling.BICUBIC)
    im.alpha_composite(ribbon,(-45,225))
    modelo=str(data.get("modelo") or "").upper()
    center_text(d,1170,modelo,fit(modelo,980,64),WHITE)
    d.line((65,1260,1015,1260),fill=gold,width=3)
    ano=str(data.get("ano_modelo") or data.get("ano") or data.get("ano_fabricacao") or "—")
    km=fmt_km(data.get("km")) or "—"
    vals=[("ANO",ano),("KM",km),("CÂMBIO",str(data.get("cambio") or "—").upper()),("COMBUSTÍVEL",str(data.get("combustivel") or "—").upper())]
    d.rounded_rectangle((45,1290,1035,1445),radius=30,outline=gold,width=3)
    for i,(lab,val) in enumerate(vals):
        x=169+i*247
        d.text((x,1330),lab,font=fit(lab,220,27),fill=gold,anchor="mm")
        d.text((x,1390),val,font=fit(val,220,38),fill=WHITE,anchor="mm")
        if i<3: d.line((x+123,1310,x+123,1425),fill=gold,width=2)
    price="R$ "+fmt_price(data.get("preco"))
    d.rounded_rectangle((125,1480,955,1635),radius=70,outline=gold,width=5)
    d.text((540,1557),price,font=fit(price,750,100),fill=gold,anchor="mm")
    d.ellipse((100,1660,185,1745),fill=(28,175,83),outline=WHITE,width=4)
    d.text((142,1702),"☎",font=F(FONT_BOLD,52),fill=WHITE,anchor="mm")
    d.text((620,1702),"(51) 99480-9730",font=F(FONT_COND,58),fill=WHITE,anchor="mm")
    center_text(d,1755,"a76motors.com.br",F(FONT_BOLD,38),gold)
    im.convert("RGB").save(out,quality=96,subsampling=0)

def render_video(data):
    import gc
    job=uuid.uuid4().hex
    work=TMP/job
    work.mkdir(parents=True,exist_ok=True)
    log(f"{job}: início")

    fotos=data.get("fotos") or []
    if data.get("foto_capa") and data["foto_capa"] not in fotos:
        fotos=[data["foto_capa"]]+fotos
    fotos=[x for x in fotos if x][:5]
    if not fotos:
        raise ValueError("Nenhuma foto recebida.")

    log(f"{job}: baixando logo")
    logo_path=work/"logo.png"
    logo=Image.new("RGBA",(1,1),(0,0,0,0))
    log(f"{job}: logo OK")

    # Renderiza e codifica UMA cena por vez, liberando memória entre elas.
    segs=[]
    for i,url in enumerate(fotos):
        log(f"{job}: foto {i+1}/{len(fotos)} download")
        p=work/f"photo{i}.jpg"
        download(url,p)

        log(f"{job}: foto {i+1} card")
        card=work/f"card{i}.jpg"
        build_frame(p,logo,data,card)
        gc.collect()

        log(f"{job}: foto {i+1} ffmpeg")
        seg=work/f"seg{i}.mp4"
        segs.append(seg)
        duration=3
        frames=duration*FPS
        vf=(f"zoompan=z='min(zoom+0.00010,1.006)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={frames}:s=1080x1920:fps={FPS},format=yuv420p")
        subprocess.run([
            "ffmpeg","-y","-threads","1","-loop","1","-i",str(card),
            "-vf",vf,
            "-t",str(duration),
            "-r",str(FPS),
            "-vsync","cfr",
            "-c:v","libx264",
            "-preset","ultrafast",
            "-crf","21",
            "-profile:v","main",
            "-level","4.0",
            "-pix_fmt","yuv420p",
            "-g","60",
            "-keyint_min","60",
            "-sc_threshold","0",
            "-movflags","+faststart",
            "-an",
            str(seg)
        ],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
        # Remove foto/card depois de codificar para reduzir disco/RAM cache.
        try: p.unlink(missing_ok=True)
        except: pass
        try: card.unlink(missing_ok=True)
        except: pass
        gc.collect()

    while len(segs)<5:
        segs.append(segs[-1])

    log(f"{job}: concatenando")
    concat=work/"concat.txt"
    concat.write_text("".join([f"file '{s}'\n" for s in segs[:5]]))
    silent=work/"silent.mp4"
    subprocess.run([
        "ffmpeg","-y","-threads","1",
        "-fflags","+genpts",
        "-f","concat","-safe","0","-i",str(concat),
        "-c:v","copy",
        "-movflags","+faststart",
        "-an",
        str(silent)
    ],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)

    final=VIDEOS/f"{job}.mp4"
    music_url=data.get("music_url") or MUSIC_URL
    if music_url:
        log(f"{job}: áudio")
        music=work/"music.mp3"
        download(music_url,music)
        subprocess.run([
            "ffmpeg","-y","-threads","1",
            "-i",str(silent),"-i",str(music),
            "-map","0:v:0","-map","1:a:0",
            "-c:v","copy",
            "-c:a","aac",
            "-profile:a","aac_low",
            "-ar","44100",
            "-ac","2",
            "-b:a","128k",
            "-shortest",
            "-movflags","+faststart",
            str(final)
        ],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
    else:
        final.write_bytes(silent.read_bytes())

    log(f"{job}: pronto {final.name}")
    return job, final

def upload_to_supabase(file_path, job):
    if not SUPABASE_SERVICE_KEY:
        raise RuntimeError("SUPABASE_SERVICE_KEY não configurada no Render.")

    object_name=f"{SUPABASE_REELS_FOLDER}/{job}.mp4"
    upload_url=f"{SUPABASE_URL}/storage/v1/object/{SUPABASE_BUCKET}/{object_name}"

    headers={
        "Authorization": f"Bearer {SUPABASE_SERVICE_KEY}",
        "apikey": SUPABASE_SERVICE_KEY,
        "Content-Type": "video/mp4",
        "x-upsert": "true",
        "cache-control": "3600",
    }

    log(f"{job}: enviando MP4 para Supabase Storage")
    with open(file_path,"rb") as fh:
        r=requests.post(upload_url,headers=headers,data=fh,timeout=180)

    if r.status_code not in (200,201):
        raise RuntimeError(
            f"Falha upload Supabase HTTP {r.status_code}: {r.text[:1000]}"
        )

    public_url=(
        f"{SUPABASE_URL}/storage/v1/object/public/"
        f"{SUPABASE_BUCKET}/{object_name}"
    )
    log(f"{job}: Supabase OK")
    return public_url


@APP.get("/health")
def health():
    return {
        "ok": True,
        "service":"a76-renderer",
        "fonts": {
            "cond": FONT_COND,
            "bold": FONT_BOLD,
            "reg": FONT_REG
        },
        "supabase": {
            "configured": bool(SUPABASE_SERVICE_KEY),
            "url": SUPABASE_URL,
            "bucket": SUPABASE_BUCKET,
            "folder": SUPABASE_REELS_FOLDER
        }
    }

@APP.post("/render")
def render():
    try:
        if not all((LOGO_URL, SUPABASE_URL, SUPABASE_BUCKET, SUPABASE_REELS_FOLDER, SUPABASE_SERVICE_KEY)):
            return jsonify({"status":"error","error":"Configuração A76 incompleta"}),503
        data=request.get_json(force=True)
        job, final=render_video(data)
        base=request.host_url.rstrip("/")
        render_url=f"{base}/videos/{job}.mp4"
        supabase_url=upload_to_supabase(final,job)
        return jsonify({
            "status":"done",
            "id":job,
            "url":supabase_url,
            "supabase_url":supabase_url,
            "render_url":render_url
        })
    except subprocess.CalledProcessError as e:
        import traceback
        log("FFmpeg falhou")
        print(e.stderr or str(e), flush=True)
        traceback.print_exc()
        return jsonify({"status":"error","stage":"ffmpeg","error":str(e),"stderr":(e.stderr or "")[-3000:]}),500
    except Exception as e:
        import traceback
        log(f"erro: {e}")
        traceback.print_exc()
        return jsonify({"status":"error","error":str(e)}),500

@APP.get("/probe/<name>")
def probe(name):
    target=VIDEOS/name
    if not target.exists():
        return jsonify({"status":"error","error":"video not found"}),404
    try:
        p=subprocess.run([
            "ffprobe","-v","error",
            "-show_entries",
            "format=format_name,duration,bit_rate:"
            "stream=index,codec_name,codec_type,profile,pix_fmt,width,height,r_frame_rate,avg_frame_rate,sample_rate,channels",
            "-of","json",str(target)
        ],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        import json
        return jsonify(json.loads(p.stdout))
    except Exception as e:
        return jsonify({"status":"error","error":str(e)}),500


@APP.get("/videos/<name>")
def videos(name):
    return send_from_directory(VIDEOS,name,mimetype="video/mp4")

if __name__=="__main__":
    APP.run(host="0.0.0.0",port=int(os.environ.get("PORT","10000")))
