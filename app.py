import os, re, uuid, subprocess
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse
import requests
from flask import Flask, request, jsonify, send_from_directory
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance, ImageOps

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

TEMPLATE = BASE / "assets" / "a76-reel-approved.jpg"
TEMPLATE_REVISION = "arte-aprovada-2"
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

@lru_cache(maxsize=1)
def approved_art():
    with Image.open(TEMPLATE) as source:
        return source.convert("RGB").resize((W,H),Image.Resampling.LANCZOS)

@lru_cache(maxsize=1)
def photo_mask():
    mask = Image.new("L", (W,H))
    # Follow the lower edge of the approved ribbon, then the dark header.
    ImageDraw.Draw(mask).polygon([
        (0, 547), (93, 522), (210, 492), (304, 461), (422, 432),
        (510, 409), (605, 382), (664, 358), (693, 326),
        (755, 317), (842, 308), (960, 300), (1079, 292),
        (1079, 1080), (0, 1073),
    ], fill=255)
    # Preserve original golden brush flecks at the photo seam.
    art = approved_art()
    red, green, blue = art.split()
    from PIL import ImageChops
    gold = ImageChops.subtract(red, blue).point(lambda p: 255 if p >= 29 else 0)
    seam = Image.new("L", (W,H))
    ImageDraw.Draw(seam).polygon([
        (0, 511), (600, 336), (665, 286), (702, 227),
        (715, 348), (670, 401), (0, 559),
    ],fill=255)
    return ImageChops.subtract(mask, ImageChops.multiply(seam, gold))

def decimal_pt(value):
    if value is None or value == "" or isinstance(value, bool):
        return None
    token = re.sub(r"[^0-9,.-]", "", str(value))
    if "," in token:
        token = token.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+", token):
        token = token.replace(".", "")
    try:
        result = Decimal(token)
        return result if result.is_finite() and result >= 0 else None
    except InvalidOperation:
        return None

def fmt_number(value, cents=False):
    number = decimal_pt(value)
    if number is None:
        return "—"
    if cents and number != int(number):
        return f"{number:,.2f}".translate(str.maketrans(",.", ".,"))
    return f"{int(number):,}".replace(",", ".")

ITALIC="/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf"

def fit_text(d, value, center, width, size, color, font_path=FONT_BOLD, anchor="mm"):
    value = " ".join(str(value or "—").split())[:130]
    while size > 10 and d.textlength(value, font=F(font_path,size)) > width:
        size -= 1
    d.text(center, value, font=F(font_path,size), fill=color, anchor=anchor)

def field_text(value):
    source = str(value or "—").strip()
    variants = {"automatico":"Automático", "automatica":"Automático",
                "semi automatico":"Semiautomático", "gasolina":"Gasolina",
                "flex":"Flex", "diesel":"Diesel", "manual":"Manual",
                "hibrido":"Híbrido", "eletrico":"Elétrico"}
    return variants.get(source.lower(), source)

def build_frame(photo, data, out):
    im = approved_art().copy()
    with Image.open(photo) as image:
        src = ImageOps.exif_transpose(image).convert("RGB")
    # The blurred background fills the whole slot. The foreground is contained,
    # keeps its original ratio and remains below the diagonal ribbon.
    base = Image.new("RGB", (W,H))
    bg = ImageOps.fit(src, (W,785), Image.Resampling.LANCZOS)
    bg = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(38))).enhance(0.47)
    base.paste(bg, (0,292))
    mask = photo_mask()
    bottom = 1071
    for top in (514, 528, 548, 558):
        fg = ImageOps.contain(src, (W,bottom-top), Image.Resampling.LANCZOS)
        x, y = (W-fg.width)//2, top+(bottom-top-fg.height)//2
        if mask.crop((x,y,x+fg.width,y+fg.height)).getextrema() == (255,255):
            break
    else:
        raise ValueError("Não foi possível encaixar a foto inteira no template.")
    base.paste(fg,(x,y))
    im.paste(base,(0,0),mask)

    d = ImageDraw.Draw(im)
    # Replace only the original model, placeholder dashes and numeric price.
    # The logo, photo ribbon, dividers, icons, labels, R$ and contacts stay raster art.
    d.rectangle((61,1108,1020,1191), fill=(8,8,8))
    model = str(data.get("modelo") or data.get("marca") or "—").upper()
    fit_text(d, model, (W//2,1150), 930, 75, WHITE, ITALIC)
    values = (
        (172, (140,1319,213,1346), str(data.get("ano_modelo") or data.get("ano") or data.get("ano_fabricacao") or "—"), 102),
        (423, (370,1319,447,1347), fmt_number(data.get("km")), 109),
        (652, (611,1319,669,1347), field_text(data.get("cambio")), 126),
        (930, (901,1319,961,1347), field_text(data.get("combustivel")), 158),
    )
    for cx, patch, value, width in values:
        d.rectangle(patch, fill=(5,5,5))
        fit_text(d,value,(cx,1330),width,26,WHITE)
    d.rectangle((457,1464,593,1557), fill=(4,4,4))
    fit_text(d,fmt_number(data.get("preco"),cents=True),(466,1503),375,88,(236,191,78),ITALIC,anchor="lm")
    im.save(out, quality=95, subsampling=0)

def render_video(data):
    job=uuid.uuid4().hex
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(prefix=job+"-", dir=TMP) as folder:
        return render_in_workdir(data, job, Path(folder))

def render_in_workdir(data, job, work):
    import gc
    log(f"{job}: início")

    fotos=data.get("fotos") or []
    if data.get("foto_capa") and data["foto_capa"] not in fotos:
        fotos=[data["foto_capa"]]+fotos
    fotos=list(dict.fromkeys(x for x in fotos if x))[:5]
    if not fotos:
        raise ValueError("Nenhuma foto recebida.")

    # Encode each static photo once. Repeat its three-second segment without
    # re-encoding so the free Render instance need not encode duplicate frames.
    segs=[]
    for i,url in enumerate(fotos):
        p=work/f"photo{i}.jpg"
        card=work/f"card{i}.jpg"
        seg=work/f"seg{i}.mp4"
        log(f"{job}: baixando foto {i+1}/{len(fotos)}")
        download(url,p)
        build_frame(p,data,card)
        slots = 5 // len(fotos) + (i < 5 % len(fotos))
        log(f"{job}: codificando foto {i+1}/{len(fotos)}")
        subprocess.run([
            "ffmpeg","-hide_banner","-loglevel","error","-y",
            "-loop","1","-framerate",str(FPS),"-i",str(card),
            "-t","3","-c:v","libx264","-threads","1",
            "-preset","ultrafast","-crf","20","-profile:v","main",
            "-level","4.0","-pix_fmt","yuv420p","-g","60",
            "-sc_threshold","0","-an",str(seg)
        ],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
        segs.extend([seg] * slots)
        p.unlink()
        card.unlink()
        gc.collect()

    concat = work/"concat.txt"
    concat.write_text("".join(f"file '{seg.name}'\n" for seg in segs))
    final = VIDEOS/f"{job}.mp4"
    music_url=data.get("music_url") or MUSIC_URL
    args = ["ffmpeg","-hide_banner","-loglevel","error","-y",
            "-f","concat","-safe","0","-i",str(concat)]
    if music_url:
        music=download(music_url,work/"music.mp3")
        args += ["-i",str(music),"-map","0:v:0","-map","1:a:0",
                 "-af","apad","-c:a","aac","-ar","44100","-ac","2","-b:a","128k"]
    args += ["-c:v","copy","-t","15","-movflags","+faststart",str(final)]
    subprocess.run(args,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)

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
        "reel_template": TEMPLATE_REVISION if TEMPLATE.is_file() else None,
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
        if not TEMPLATE.is_file() or not all((SUPABASE_URL, SUPABASE_BUCKET, SUPABASE_REELS_FOLDER, SUPABASE_SERVICE_KEY)):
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

