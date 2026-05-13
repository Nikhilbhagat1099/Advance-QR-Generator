"""
╔══════════════════════════════════════════════════════════════════════╗
║          ADVANCED QR CODE DESIGNER — Single File Flask App           ║
║  Run: python app.py  |  Visit: http://localhost:5000                 ║
╚══════════════════════════════════════════════════════════════════════╝

Dependencies (install before running):
    pip install flask qrcode[pil] pillow

Features:
  - 11 QR types (URL, Text, Email, Phone, WhatsApp, SMS, WiFi,
    Maps, vCard, Multi-link, File-link)
  - Full design control: colors, gradients, body style, eye style,
    logo embed, frame, shadow, glow, templates
  - Download PNG / SVG / high-res / transparent
  - Bulk generation, session history, dark/light mode
  - Glassmorphism UI, animated background, real-time preview
"""

# ─── stdlib ──────────────────────────────────────────────────────────────────
import io
import os
import re
import sys
import json
import math
import base64
import hashlib
import datetime
import textwrap
import traceback
from functools import wraps

# ─── third-party ─────────────────────────────────────────────────────────────
try:
    from flask import (Flask, render_template_string, request,
                       jsonify, session, send_file, redirect, url_for)
except ImportError:
    sys.exit("Flask not found.  pip install flask")

try:
    import qrcode
    from qrcode.image.styledpil import StyledPilImage
    from qrcode.image.styles.moduledrawers.pil import (
        SquareModuleDrawer, GappedSquareModuleDrawer,
        CircleModuleDrawer, RoundedModuleDrawer,
        HorizontalBarsDrawer, VerticalBarsDrawer
    )
    from qrcode.image.styles.colormasks import (
        SolidFillColorMask, RadialGradiantColorMask,
        SquareGradiantColorMask, HorizontalGradiantColorMask,
        VerticalGradiantColorMask
    )
    QR_STYLED = True
except ImportError:
    try:
        import qrcode
        QR_STYLED = False
    except ImportError:
        sys.exit("qrcode not found.  pip install 'qrcode[pil]'")

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
except ImportError:
    sys.exit("Pillow not found.  pip install pillow")

# ─── App setup ───────────────────────────────────────────────────────────────
app = Flask(__name__)
app.secret_key = os.urandom(32)
app.config['MAX_CONTENT_LENGTH'] = 10 * 1024 * 1024  # 10 MB upload cap

# In-memory session history (no DB)
QR_HISTORY: list = []          # [{id, label, b64, created_at, type}, ...]
MAX_HISTORY = 20

# Landing pages store (multi-link QR)
LANDING_PAGES: dict = {}       # {slug: {title, links:[{label,url}]}}

# Password-protected QR store
PROTECTED_QRS: dict = {}       # {token: {data, password_hash, expires, scan_limit, scan_count}}

# ─── Helpers ─────────────────────────────────────────────────────────────────

def hex_to_rgb(h: str) -> tuple:
    """Convert #RRGGBB or #RGB to (R,G,B)."""
    h = h.lstrip('#')
    if len(h) == 3:
        h = ''.join(c*2 for c in h)
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))


def rgb_to_hex(r, g, b) -> str:
    return f'#{r:02x}{g:02x}{b:02x}'


def contrast_ratio(c1: tuple, c2: tuple) -> float:
    """WCAG contrast ratio between two RGB tuples."""
    def lum(c):
        r, g, b = [x/255 for x in c]
        r, g, b = [x/12.92 if x <= 0.03928 else ((x+0.055)/1.055)**2.4 for x in (r,g,b)]
        return 0.2126*r + 0.7152*g + 0.0722*b
    L1, L2 = lum(c1), lum(c2)
    if L1 < L2:
        L1, L2 = L2, L1
    return (L1 + 0.05) / (L2 + 0.05)


def suggest_contrast(fg: str, bg: str) -> dict:
    """Return readability info."""
    try:
        fg_rgb = hex_to_rgb(fg)
        bg_rgb = hex_to_rgb(bg)
        ratio = contrast_ratio(fg_rgb, bg_rgb)
        ok = ratio >= 4.5
        return {
            "ratio": round(ratio, 2),
            "ok": ok,
            "message": (
                f"✅ Good contrast ({ratio:.1f}:1)" if ok
                else f"⚠️ Low contrast ({ratio:.1f}:1) — consider darker/lighter colors"
            )
        }
    except Exception:
        return {"ratio": 0, "ok": True, "message": ""}


def build_qr_data(qr_type: str, fields: dict) -> str:
    """Convert form fields into the correct QR payload string."""
    t = qr_type

    if t == 'url':
        url = fields.get('url', '').strip()
        if url and not re.match(r'^https?://', url):
            url = 'https://' + url
        return url

    elif t == 'text':
        return fields.get('text', '')

    elif t == 'email':
        to   = fields.get('email_to', '')
        subj = fields.get('email_subject', '')
        body = fields.get('email_body', '')
        return f"mailto:{to}?subject={subj}&body={body}"

    elif t == 'phone':
        return f"tel:{fields.get('phone','')}"

    elif t == 'whatsapp':
        num = re.sub(r'\D', '', fields.get('wa_number',''))
        msg = fields.get('wa_message','')
        return f"https://wa.me/{num}?text={msg}"

    elif t == 'sms':
        num = fields.get('sms_number','')
        msg = fields.get('sms_body','')
        return f"sms:{num}?body={msg}"

    elif t == 'wifi':
        ssid     = fields.get('wifi_ssid','')
        password = fields.get('wifi_password','')
        security = fields.get('wifi_security','WPA')
        hidden   = 'true' if fields.get('wifi_hidden') else 'false'
        return f"WIFI:T:{security};S:{ssid};P:{password};H:{hidden};;"

    elif t == 'maps':
        lat = fields.get('maps_lat','')
        lng = fields.get('maps_lng','')
        if lat and lng:
            return f"geo:{lat},{lng}"
        query = fields.get('maps_query','')
        return f"https://www.google.com/maps/search/?api=1&query={query}"

    elif t == 'vcard':
        fn   = fields.get('vc_name','')
        org  = fields.get('vc_org','')
        tel  = fields.get('vc_tel','')
        email= fields.get('vc_email','')
        url  = fields.get('vc_url','')
        addr = fields.get('vc_addr','')
        return (
            f"BEGIN:VCARD\nVERSION:3.0\n"
            f"FN:{fn}\nORG:{org}\nTEL:{tel}\n"
            f"EMAIL:{email}\nURL:{url}\nADR:{addr}\n"
            f"END:VCARD"
        )

    elif t == 'multilink':
        slug = fields.get('ml_slug','').strip().replace(' ','-') or 'page'
        title = fields.get('ml_title','My Links')
        links_raw = fields.get('ml_links','')  # JSON array [{label,url},...]
        try:
            links = json.loads(links_raw) if links_raw else []
        except Exception:
            links = []
        LANDING_PAGES[slug] = {'title': title, 'links': links}
        return request.host_url + f'landing/{slug}'

    elif t == 'filelink':
        return fields.get('file_url','').strip()

    return fields.get('url', '')


def apply_expiry_and_limits(data: str, fields: dict) -> str:
    """Wrap data URL with expiry/scan-limit proxy if requested."""
    expiry     = fields.get('expiry','').strip()
    scan_limit = fields.get('scan_limit','').strip()
    password   = fields.get('qr_password','').strip()

    if not (expiry or scan_limit or password):
        return data

    token = hashlib.sha256(os.urandom(16)).hexdigest()[:12]
    exp_dt = None
    if expiry:
        try:
            exp_dt = datetime.datetime.fromisoformat(expiry)
        except Exception:
            pass

    PROTECTED_QRS[token] = {
        'data': data,
        'password_hash': hashlib.sha256(password.encode()).hexdigest() if password else None,
        'expires': exp_dt,
        'scan_limit': int(scan_limit) if scan_limit.isdigit() else None,
        'scan_count': 0,
    }
    return request.host_url + f'scan/{token}'


EC_MAP = {'L': qrcode.constants.ERROR_CORRECT_L,
          'M': qrcode.constants.ERROR_CORRECT_M,
          'Q': qrcode.constants.ERROR_CORRECT_Q,
          'H': qrcode.constants.ERROR_CORRECT_H}


def make_qr_image(data: str, opts: dict) -> Image.Image:
    """
    Generate a styled PIL Image from data + design options dict.
    opts keys: fg_color, bg_color, gradient, gradient_end, transparent,
               size, margin, error_correct, body_style, eye_style,
               eye_color, logo_b64, logo_size, logo_radius
    """
    fg  = opts.get('fg_color', '#000000')
    bg  = opts.get('bg_color', '#ffffff')
    ec  = EC_MAP.get(opts.get('error_correct','M'), qrcode.constants.ERROR_CORRECT_M)
    box = max(1, int(opts.get('size', 300)) // 33)
    brd = max(0, int(opts.get('margin', 4)))
    gradient     = opts.get('gradient', False)
    gradient_end = opts.get('gradient_end','#0000ff')
    transparent  = opts.get('transparent', False)
    body_style   = opts.get('body_style','square')
    eye_color    = opts.get('eye_color', fg)

    # ── Module drawer
    drawer_map = {
        'square':  SquareModuleDrawer()  if QR_STYLED else None,
        'rounded': RoundedModuleDrawer() if QR_STYLED else None,
        'dots':    CircleModuleDrawer()  if QR_STYLED else None,
        'hbars':   HorizontalBarsDrawer() if QR_STYLED else None,
        'vbars':   VerticalBarsDrawer()   if QR_STYLED else None,
        'gapped':  GappedSquareModuleDrawer() if QR_STYLED else None,
    }
    drawer = drawer_map.get(body_style) if QR_STYLED else None

    # ── Color mask for gradient
    fg_rgb  = hex_to_rgb(fg)
    bg_rgb  = hex_to_rgb(bg)
    ge_rgb  = hex_to_rgb(gradient_end)

    if QR_STYLED and gradient and not transparent:
        mask = RadialGradiantColorMask(
            back_color=bg_rgb,
            center_color=fg_rgb,
            edge_color=ge_rgb
        )
    elif QR_STYLED:
        mask = SolidFillColorMask(
            back_color=bg_rgb if not transparent else (255,255,255,0),
            front_color=fg_rgb
        )
    else:
        mask = None

    qr = qrcode.QRCode(
        version=None,
        error_correction=ec,
        box_size=box,
        border=brd,
    )
    qr.add_data(data)
    qr.make(fit=True)

    if QR_STYLED and drawer:
        img = qr.make_image(
            image_factory=StyledPilImage,
            module_drawer=drawer,
            color_mask=mask,
            embeded_image=None
        ).convert('RGBA')
    else:
        img = qr.make_image(
            fill_color=fg if not transparent else fg,
            back_color=bg if not transparent else (255,255,255,0)
        ).convert('RGBA')

    # ── Transparent bg post-process
    if transparent:
        data_arr = img.load()
        w, h = img.size
        for y in range(h):
            for x in range(w):
                r,g,b,a = data_arr[x,y]
                # white pixels → transparent
                if r > 200 and g > 200 and b > 200:
                    data_arr[x,y] = (r,g,b,0)

    # ── Custom eye color overlay (tint finder-patterns)
    if eye_color and eye_color != fg:
        eye_rgb = hex_to_rgb(eye_color)
        _tint_eyes(img, fg_rgb, eye_rgb, box, brd)

    # ── Logo embed
    logo_b64 = opts.get('logo_b64','')
    if logo_b64:
        try:
            logo_bytes = base64.b64decode(logo_b64.split(',')[-1])
            logo = Image.open(io.BytesIO(logo_bytes)).convert('RGBA')
            logo_pct  = max(10, min(40, int(opts.get('logo_size', 20))))
            logo_rad  = int(opts.get('logo_radius', 8))
            qr_w, qr_h = img.size
            logo_max = int(qr_w * logo_pct / 100)
            logo.thumbnail((logo_max, logo_max), Image.LANCZOS)
            lw, lh = logo.size
            # Rounded mask for logo
            if logo_rad > 0:
                logo_mask = Image.new('L', (lw,lh), 0)
                draw = ImageDraw.Draw(logo_mask)
                draw.rounded_rectangle([0,0,lw-1,lh-1], radius=logo_rad, fill=255)
                logo.putalpha(logo_mask)
            # White padding
            pad = 4
            padded = Image.new('RGBA', (lw+pad*2, lh+pad*2), (255,255,255,255))
            padded.paste(logo, (pad,pad), logo)
            pw, ph = padded.size
            pos = ((qr_w-pw)//2, (qr_h-ph)//2)
            img.paste(padded, pos, padded)
        except Exception as e:
            pass  # logo embed failed — continue without it

    return img


def _tint_eyes(img: Image.Image, fg_rgb: tuple, eye_rgb: tuple, box: int, brd: int):
    """
    Very rough: replace fg_rgb pixels inside the three finder-pattern corners
    with eye_rgb.  Works well for solid square QRs.
    """
    w, h = img.size
    # Finder pattern occupies 7 modules each; we do 3 corners
    corner_size = (7 + brd) * box
    regions = [
        (0, 0, corner_size, corner_size),
        (w - corner_size, 0, w, corner_size),
        (0, h - corner_size, corner_size, h),
    ]
    arr = img.load()
    def close(c1, c2, tol=30):
        return all(abs(a-b) < tol for a,b in zip(c1,c2))

    for rx1, ry1, rx2, ry2 in regions:
        for y in range(ry1, min(ry2, h)):
            for x in range(rx1, min(rx2, w)):
                pixel = arr[x,y]
                if close(pixel[:3], fg_rgb):
                    arr[x,y] = (*eye_rgb, pixel[3])


def apply_frame(img: Image.Image, opts: dict) -> Image.Image:
    """Add a decorative frame + text label around the QR image."""
    frame_text   = opts.get('frame_text','Scan Me')
    frame_color  = opts.get('frame_color','#000000')
    border_px    = max(0, int(opts.get('border_thickness', 2)))

    if not frame_text and border_px == 0:
        return img

    fc_rgb = hex_to_rgb(frame_color)
    qr_w, qr_h = img.size
    pad_top    = border_px
    pad_sides  = border_px
    pad_bottom = border_px + (36 if frame_text else 0)

    new_w = qr_w + pad_sides * 2
    new_h = qr_h + pad_top + pad_bottom
    framed = Image.new('RGBA', (new_w, new_h), (*fc_rgb, 255))
    # paste QR
    framed.paste(img, (pad_sides, pad_top), img)

    if frame_text:
        draw = ImageDraw.Draw(framed)
        try:
            font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 20)
        except Exception:
            font = ImageFont.load_default()
        # contrasting text color
        text_color = (255,255,255,255) if sum(fc_rgb) < 384 else (0,0,0,255)
        bbox = draw.textbbox((0,0), frame_text, font=font)
        tw = bbox[2] - bbox[0]
        tx = (new_w - tw) // 2
        ty = qr_h + pad_top + border_px + 4
        draw.text((tx, ty), frame_text, fill=text_color, font=font)

    return framed


def apply_effects(img: Image.Image, opts: dict) -> Image.Image:
    """Apply shadow / glow effects."""
    shadow = opts.get('shadow', False)
    glow   = opts.get('glow',   False)

    if shadow:
        shadow_img = Image.new('RGBA', img.size, (0,0,0,0))
        shadow_layer = img.copy()
        shadow_layer.putalpha(80)
        offset = 6
        result = Image.new('RGBA', (img.width+offset, img.height+offset), (0,0,0,0))
        result.paste(shadow_layer, (offset, offset))
        result.paste(img, (0,0), img)
        img = result

    if glow:
        glow_layer = img.filter(ImageFilter.GaussianBlur(8))
        glow_layer.putalpha(120)
        result = Image.new('RGBA', img.size, (0,0,0,0))
        result.paste(glow_layer, (0,0))
        result.paste(img, (0,0), img)
        img = result

    return img


def image_to_b64(img: Image.Image, fmt='PNG') -> str:
    buf = io.BytesIO()
    if fmt == 'PNG':
        img.save(buf, format='PNG')
    else:
        img_rgb = img.convert('RGB')
        img_rgb.save(buf, format='JPEG', quality=95)
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


def image_to_bytes(img: Image.Image, fmt='PNG') -> bytes:
    buf = io.BytesIO()
    if fmt == 'PNG':
        img.save(buf, format='PNG')
    else:
        img.convert('RGB').save(buf, format='JPEG', quality=95)
    buf.seek(0)
    return buf


def make_svg(data: str, opts: dict) -> str:
    """Generate a basic SVG QR code (monochrome fallback)."""
    fg  = opts.get('fg_color','#000000')
    bg  = opts.get('bg_color','#ffffff')
    transparent = opts.get('transparent', False)
    ec  = EC_MAP.get(opts.get('error_correct','M'), qrcode.constants.ERROR_CORRECT_M)

    qr = qrcode.QRCode(error_correction=ec, box_size=10, border=4)
    qr.add_data(data)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    cell = 10
    size = n * cell
    bg_fill = 'none' if transparent else bg
    rects = []
    for r,row in enumerate(matrix):
        for c,val in enumerate(row):
            if val:
                rects.append(f'<rect x="{c*cell}" y="{r*cell}" width="{cell}" height="{cell}" fill="{fg}"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        f'width="{size}" height="{size}">'
        f'<rect width="{size}" height="{size}" fill="{bg_fill}"/>'
        + ''.join(rects) +
        '</svg>'
    )


# ─── Routes ──────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route('/generate', methods=['POST'])
def generate():
    """Main QR generation endpoint — returns JSON with base64 image."""
    try:
        form = request.get_json(force=True) or {}

        # 1. Build QR data string
        qr_type = form.get('qr_type','url')
        data    = build_qr_data(qr_type, form)
        if not data:
            return jsonify({'error': 'No data provided for this QR type.'}), 400

        # 2. Expiry / scan-limit / password wrapping
        data = apply_expiry_and_limits(data, form)

        # 3. Design opts
        opts = {
            'fg_color':        form.get('fg_color','#000000'),
            'bg_color':        form.get('bg_color','#ffffff'),
            'gradient':        form.get('gradient', False),
            'gradient_end':    form.get('gradient_end','#0066ff'),
            'transparent':     form.get('transparent', False),
            'size':            max(100, min(2000, int(form.get('size', 300)))),
            'margin':          max(0, min(20, int(form.get('margin', 4)))),
            'error_correct':   form.get('error_correct','M'),
            'body_style':      form.get('body_style','square'),
            'eye_style':       form.get('eye_style','square'),
            'eye_color':       form.get('eye_color', form.get('fg_color','#000000')),
            'logo_b64':        form.get('logo_b64',''),
            'logo_size':       form.get('logo_size', 20),
            'logo_radius':     form.get('logo_radius', 8),
            'frame_text':      form.get('frame_text',''),
            'frame_color':     form.get('frame_color','#000000'),
            'border_thickness':form.get('border_thickness', 0),
            'shadow':          form.get('shadow', False),
            'glow':            form.get('glow', False),
        }

        # 4. Generate image
        img = make_qr_image(data, opts)
        img = apply_frame(img, opts)
        img = apply_effects(img, opts)

        # 5. Contrast check
        contrast = suggest_contrast(opts['fg_color'], opts['bg_color'])

        # 6. Encode to base64
        b64 = image_to_b64(img)

        # 7. Store in session history
        entry = {
            'id': hashlib.sha256(os.urandom(8)).hexdigest()[:8],
            'label': data[:40],
            'b64': b64,
            'type': qr_type,
            'created_at': datetime.datetime.now().strftime('%H:%M:%S'),
        }
        QR_HISTORY.insert(0, entry)
        if len(QR_HISTORY) > MAX_HISTORY:
            QR_HISTORY.pop()

        return jsonify({
            'ok': True,
            'b64': b64,
            'data': data,
            'contrast': contrast,
            'history': QR_HISTORY[:MAX_HISTORY],
        })

    except Exception as e:
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@app.route('/download', methods=['POST'])
def download():
    """Return a downloadable file (PNG/SVG) with custom size."""
    try:
        form = request.get_json(force=True) or {}
        fmt  = form.get('format','PNG').upper()
        size = max(100, min(2000, int(form.get('export_size', 600))))

        qr_type = form.get('qr_type','url')
        data    = build_qr_data(qr_type, form)
        if not data:
            return jsonify({'error':'No data'}), 400

        opts = {
            'fg_color':        form.get('fg_color','#000000'),
            'bg_color':        form.get('bg_color','#ffffff'),
            'gradient':        form.get('gradient', False),
            'gradient_end':    form.get('gradient_end','#0066ff'),
            'transparent':     form.get('transparent', False),
            'size':            size,
            'margin':          int(form.get('margin', 4)),
            'error_correct':   form.get('error_correct','M'),
            'body_style':      form.get('body_style','square'),
            'eye_style':       form.get('eye_style','square'),
            'eye_color':       form.get('eye_color', form.get('fg_color','#000000')),
            'logo_b64':        form.get('logo_b64',''),
            'logo_size':       form.get('logo_size', 20),
            'logo_radius':     form.get('logo_radius', 8),
            'frame_text':      form.get('frame_text',''),
            'frame_color':     form.get('frame_color','#000000'),
            'border_thickness':form.get('border_thickness', 0),
            'shadow':          form.get('shadow', False),
            'glow':            form.get('glow', False),
        }

        if fmt == 'SVG':
            svg = make_svg(data, opts)
            buf = io.BytesIO(svg.encode())
            buf.seek(0)
            return send_file(buf, mimetype='image/svg+xml',
                             as_attachment=True, download_name='qrcode.svg')
        else:
            img = make_qr_image(data, opts)
            img = apply_frame(img, opts)
            img = apply_effects(img, opts)
            buf = image_to_bytes(img, 'PNG')
            return send_file(buf, mimetype='image/png',
                             as_attachment=True, download_name='qrcode.png')

    except Exception as e:
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@app.route('/bulk', methods=['POST'])
def bulk():
    """Bulk QR generation — accepts JSON array of {label, data} objects."""
    try:
        form  = request.get_json(force=True) or {}
        items = form.get('items', [])
        if not items:
            return jsonify({'error': 'No items provided'}), 400

        opts = {
            'fg_color':      form.get('fg_color','#000000'),
            'bg_color':      form.get('bg_color','#ffffff'),
            'gradient':      False,
            'transparent':   False,
            'size':          300,
            'margin':        4,
            'error_correct': form.get('error_correct','M'),
            'body_style':    'square',
            'eye_style':     'square',
            'eye_color':     form.get('fg_color','#000000'),
            'logo_b64':      '',
            'frame_text':    '',
            'border_thickness': 0,
            'shadow':        False,
            'glow':          False,
        }

        results = []
        for item in items[:50]:  # cap at 50
            d = item.get('data','').strip()
            if not d:
                continue
            try:
                img = make_qr_image(d, opts)
                b64 = image_to_b64(img)
                results.append({'label': item.get('label', d[:30]), 'b64': b64})
            except Exception as ex:
                results.append({'label': item.get('label','?'), 'error': str(ex)})

        return jsonify({'ok': True, 'results': results})

    except Exception as e:
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@app.route('/landing/<slug>')
def landing(slug):
    """Dynamically generated landing page for multi-link QR."""
    page = LANDING_PAGES.get(slug)
    if not page:
        return "Page not found", 404
    links_html = ''.join(
        f'<a href="{l["url"]}" class="lnk" target="_blank">{l["label"]}</a>'
        for l in page.get('links',[])
    )
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>{page['title']}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
 body{{margin:0;background:#0f0f1a;display:flex;flex-direction:column;align-items:center;
       justify-content:center;min-height:100vh;font-family:sans-serif;color:#fff}}
 h1{{font-size:2rem;margin-bottom:2rem}}
 .lnk{{display:block;width:320px;padding:1rem 2rem;margin:.6rem;border-radius:12px;
        background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;text-decoration:none;
        font-size:1.1rem;text-align:center;transition:.2s}}
 .lnk:hover{{transform:translateY(-2px);box-shadow:0 8px 20px rgba(102,126,234,.5)}}
</style></head><body>
<h1>{page['title']}</h1>{links_html}
</body></html>"""


@app.route('/scan/<token>')
def scan_redirect(token):
    """Handle protected / expiry / scan-limited QR redirects."""
    record = PROTECTED_QRS.get(token)
    if not record:
        return "QR code not found or expired.", 404

    # Expiry check
    if record['expires'] and datetime.datetime.now() > record['expires']:
        return "This QR code has expired.", 410

    # Scan limit check
    if record['scan_limit'] and record['scan_count'] >= record['scan_limit']:
        return "Scan limit reached.", 403

    # Password check
    if record['password_hash']:
        pwd = request.args.get('pw','')
        if hashlib.sha256(pwd.encode()).hexdigest() != record['password_hash']:
            return PASSWORD_PAGE.format(token=token), 200

    record['scan_count'] += 1
    return redirect(record['data'])


PASSWORD_PAGE = """
<!DOCTYPE html><html><head><title>Protected QR</title>
<style>body{{font-family:sans-serif;display:flex;align-items:center;justify-content:center;
min-height:100vh;background:#111;color:#fff}}
form{{background:#222;padding:2rem;border-radius:12px;text-align:center}}
input{{padding:.6rem 1rem;border-radius:6px;border:1px solid #555;background:#333;
color:#fff;width:200px;margin:.5rem 0}}
button{{padding:.6rem 2rem;border-radius:6px;border:none;background:#7c3aed;
color:#fff;cursor:pointer;margin-top:.5rem}}</style>
</head><body>
<form action="/scan/{token}" method="get">
  <h2>🔒 Password Protected</h2>
  <input type="password" name="pw" placeholder="Enter password" autofocus>
  <br><button type="submit">Unlock</button>
</form></body></html>
"""


@app.route('/history')
def get_history():
    return jsonify({'history': QR_HISTORY})


# ─── HTML Template ────────────────────────────────────────────────────────────
HTML_TEMPLATE = r"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>QR Designer Pro</title>

<!-- Fonts -->
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet">

<style>
/* ═══════════════════ CSS CUSTOM PROPERTIES ═══════════════════ */
:root {
  --bg:        #080812;
  --bg2:       #0e0e20;
  --bg3:       #13132b;
  --panel:     rgba(255,255,255,0.04);
  --border:    rgba(255,255,255,0.08);
  --accent:    #7c3aed;
  --accent2:   #06b6d4;
  --accent3:   #f59e0b;
  --text:      #e2e8f0;
  --text2:     #94a3b8;
  --text3:     #475569;
  --success:   #10b981;
  --danger:    #ef4444;
  --radius:    16px;
  --radius-sm: 8px;
  --glow:      0 0 40px rgba(124,58,237,0.3);
  --transition: all 0.2s cubic-bezier(0.4,0,0.2,1);
}
.light-mode {
  --bg:        #f0f4ff;
  --bg2:       #e8eeff;
  --bg3:       #dde4ff;
  --panel:     rgba(0,0,0,0.04);
  --border:    rgba(0,0,0,0.1);
  --text:      #1e293b;
  --text2:     #475569;
  --text3:     #94a3b8;
}

/* ═══════════════════ RESET & BASE ═══════════════════ */
*,*::before,*::after { box-sizing:border-box; margin:0; padding:0 }
html { font-size:16px; scroll-behavior:smooth }
body {
  font-family: 'Space Grotesk', sans-serif;
  background: var(--bg);
  color: var(--text);
  min-height: 100vh;
  overflow-x: hidden;
  transition: background .3s, color .3s;
}

/* ═══════════════════ ANIMATED BG ═══════════════════ */
.bg-anim {
  position: fixed; inset: 0; z-index: 0; pointer-events: none;
  overflow: hidden;
}
.bg-anim::before, .bg-anim::after {
  content:'';
  position:absolute;
  border-radius:50%;
  filter: blur(120px);
  opacity: 0.15;
  animation: drift 12s ease-in-out infinite;
}
.bg-anim::before {
  width:600px; height:600px;
  background:radial-gradient(circle,#7c3aed,transparent 70%);
  top:-200px; left:-200px;
}
.bg-anim::after {
  width:500px; height:500px;
  background:radial-gradient(circle,#06b6d4,transparent 70%);
  bottom:-150px; right:-150px;
  animation-delay:-6s;
}
@keyframes drift {
  0%,100% { transform:translate(0,0) scale(1) }
  50% { transform:translate(60px,40px) scale(1.1) }
}

/* ═══════════════════ LAYOUT ═══════════════════ */
.app-shell {
  position: relative; z-index: 1;
  display: grid;
  grid-template-rows: auto 1fr;
  min-height: 100vh;
}

/* ── HEADER ── */
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 1.2rem 2rem;
  background: rgba(255,255,255,0.03);
  backdrop-filter: blur(20px);
  border-bottom: 1px solid var(--border);
  position: sticky; top: 0; z-index: 100;
}
.logo {
  display: flex; align-items: center; gap: .75rem;
  font-size: 1.3rem; font-weight: 700; letter-spacing: -.5px;
}
.logo-icon {
  width:38px; height:38px;
  background: linear-gradient(135deg, var(--accent), var(--accent2));
  border-radius: 10px;
  display: flex; align-items: center; justify-content: center;
  font-size: 1.2rem;
}
.header-actions { display:flex; align-items:center; gap:.75rem }

/* ── MAIN GRID ── */
main {
  display: grid;
  grid-template-columns: 380px 1fr 340px;
  gap: 0;
  height: calc(100vh - 65px);
}
@media(max-width:1100px) {
  main { grid-template-columns: 1fr; height:auto; }
}

/* ── PANELS ── */
.panel {
  background: var(--panel);
  border-right: 1px solid var(--border);
  overflow-y: auto;
  padding: 1.5rem;
  display: flex;
  flex-direction: column;
  gap: 1.25rem;
}
.panel:last-child { border-right: none; border-left: 1px solid var(--border); }
.panel-center {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1.5rem;
  background: var(--bg2);
  position: relative;
}

/* ── SECTION HEADING ── */
.section-title {
  font-size: .7rem; font-weight: 600; letter-spacing: .12em;
  text-transform: uppercase; color: var(--text2);
  display: flex; align-items: center; gap: .5rem;
  margin-bottom: .25rem;
}
.section-title::after {
  content:''; flex:1; height:1px; background:var(--border);
}

/* ── CARDS / GROUPS ── */
.card {
  background: rgba(255,255,255,0.03);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 1.1rem 1.2rem;
  display: flex;
  flex-direction: column;
  gap: .9rem;
}
.card.collapsed .card-body { display:none }
.card-header {
  display: flex; align-items: center; justify-content: space-between;
  cursor: pointer; user-select: none;
}
.card-header h3 { font-size: .9rem; font-weight: 600 }
.card-toggle { font-size: .7rem; color: var(--text3); transition: var(--transition) }
.card.collapsed .card-toggle { transform: rotate(-90deg) }

/* ── FORM ELEMENTS ── */
label { font-size: .8rem; font-weight: 500; color: var(--text2); display:block; margin-bottom:.3rem }
input[type=text], input[type=email], input[type=tel], input[type=url],
input[type=number], input[type=datetime-local], textarea, select {
  width: 100%;
  background: rgba(255,255,255,0.05);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  color: var(--text);
  padding: .55rem .8rem;
  font-family: inherit;
  font-size: .85rem;
  outline: none;
  transition: var(--transition);
}
input:focus, textarea:focus, select:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px rgba(124,58,237,.15);
}
textarea { resize: vertical; min-height: 70px }
select option { background: #1e1e3f }

/* Color inputs */
.color-group { display:flex; align-items:center; gap:.6rem }
input[type=color] {
  width:36px; height:36px; border:none; border-radius:8px;
  padding:2px; cursor:pointer; background:transparent;
}

/* Slider */
.slider-wrap { display:flex; align-items:center; gap:.8rem }
.slider-wrap span { font-size:.8rem; color:var(--accent2); font-family:'JetBrains Mono'; min-width:38px; text-align:right }
input[type=range] {
  flex:1; -webkit-appearance:none; height:4px;
  border-radius:2px; background:var(--border); outline:none;
}
input[type=range]::-webkit-slider-thumb {
  -webkit-appearance:none; width:16px; height:16px;
  border-radius:50%; background:var(--accent); cursor:pointer;
  box-shadow: 0 0 0 3px rgba(124,58,237,.25);
}

/* Toggle switch */
.toggle-row { display:flex; align-items:center; justify-content:space-between }
.toggle { position:relative; width:42px; height:24px }
.toggle input { opacity:0; width:0; height:0 }
.toggle-slider {
  position:absolute; inset:0; border-radius:24px;
  background:rgba(255,255,255,.1); transition:.3s; cursor:pointer;
}
.toggle-slider::before {
  content:''; position:absolute; width:18px; height:18px;
  left:3px; top:3px; border-radius:50%; background:#fff; transition:.3s;
}
.toggle input:checked + .toggle-slider { background:var(--accent) }
.toggle input:checked + .toggle-slider::before { transform:translateX(18px) }

/* ── BUTTONS ── */
.btn {
  display:inline-flex; align-items:center; justify-content:center; gap:.5rem;
  padding: .6rem 1.2rem; border-radius: var(--radius-sm);
  font-family:inherit; font-size:.85rem; font-weight:600;
  border:none; cursor:pointer; transition:var(--transition);
  text-decoration: none;
}
.btn-primary {
  background:linear-gradient(135deg,var(--accent),#6d28d9);
  color:#fff;
  box-shadow: 0 4px 15px rgba(124,58,237,.4);
}
.btn-primary:hover { transform:translateY(-1px); box-shadow:0 6px 20px rgba(124,58,237,.55) }
.btn-secondary {
  background:rgba(255,255,255,.07); color:var(--text);
  border:1px solid var(--border);
}
.btn-secondary:hover { background:rgba(255,255,255,.12) }
.btn-success { background:var(--success); color:#fff }
.btn-danger  { background:var(--danger); color:#fff }
.btn-sm { padding:.4rem .8rem; font-size:.78rem }
.btn-full { width:100% }
.btn:active { transform:scale(.97) }
.btn:disabled { opacity:.5; cursor:not-allowed }

/* ── QR TYPE TABS ── */
.type-grid {
  display:grid; grid-template-columns:repeat(4,1fr); gap:.4rem;
}
.type-btn {
  background:rgba(255,255,255,.04); border:1px solid var(--border);
  border-radius:8px; padding:.5rem .3rem; text-align:center;
  cursor:pointer; font-size:.7rem; font-weight:500;
  color:var(--text2); transition:var(--transition);
  display:flex; flex-direction:column; align-items:center; gap:.25rem;
}
.type-btn .tb-icon { font-size:1.1rem }
.type-btn:hover  { border-color:var(--accent); color:var(--accent) }
.type-btn.active { background:rgba(124,58,237,.15); border-color:var(--accent); color:var(--accent) }

/* ── QR PREVIEW ── */
.qr-preview-wrap {
  position:relative;
  display:flex; align-items:center; justify-content:center;
  width:100%; flex:1;
}
.qr-preview-box {
  background: rgba(255,255,255,0.04);
  border: 1px solid var(--border);
  border-radius: 24px;
  padding: 2rem;
  display:flex; align-items:center; justify-content:center;
  min-width:280px; min-height:280px;
  backdrop-filter:blur(10px);
  position:relative;
  box-shadow: 0 20px 60px rgba(0,0,0,.4), var(--glow);
  animation: float 4s ease-in-out infinite;
}
@keyframes float {
  0%,100% { transform:translateY(0) }
  50% { transform:translateY(-8px) }
}
#qr-img {
  max-width:260px; max-height:260px;
  border-radius:8px;
  display:none;
}
.qr-placeholder {
  display:flex; flex-direction:column; align-items:center; gap:.75rem;
  color:var(--text3);
}
.qr-placeholder .ph-icon { font-size:3rem; opacity:.4 }
.qr-placeholder p { font-size:.8rem }

/* Loading spinner */
.spinner {
  display:none; width:40px; height:40px;
  border:3px solid rgba(124,58,237,.2);
  border-top-color:var(--accent);
  border-radius:50%;
  animation:spin 1s linear infinite;
  position:absolute;
}
@keyframes spin { to { transform:rotate(360deg) } }

/* ── CONTRAST BADGE ── */
.contrast-badge {
  padding:.4rem .8rem; border-radius:20px; font-size:.75rem; font-weight:600;
  background:rgba(255,255,255,.06); border:1px solid var(--border);
}
.contrast-badge.ok  { border-color:var(--success); color:var(--success) }
.contrast-badge.bad { border-color:var(--danger);  color:var(--danger) }

/* ── PREVIEW ACTION BUTTONS ── */
.preview-actions {
  display:flex; flex-wrap:wrap; gap:.5rem; justify-content:center;
}

/* ── TEMPLATES ── */
.template-grid { display:grid; grid-template-columns:1fr 1fr; gap:.5rem }
.tpl-btn {
  padding:.55rem; border-radius:8px; border:1px solid var(--border);
  cursor:pointer; font-size:.75rem; font-weight:600;
  text-align:center; transition:var(--transition);
}
.tpl-btn:hover { border-color:var(--accent) }
.t-modern  { background:linear-gradient(135deg,#1e293b,#334155); color:#e2e8f0 }
.t-neon    { background:linear-gradient(135deg,#0f0f1a,#1a0f3a); color:#39ff14 }
.t-minimal { background:linear-gradient(135deg,#f8fafc,#f1f5f9); color:#1e293b }
.t-dark    { background:linear-gradient(135deg,#000,#1a1a2e); color:#7c3aed }
.t-biz     { background:linear-gradient(135deg,#1d4ed8,#1e40af); color:#fff }
.t-sunset  { background:linear-gradient(135deg,#f59e0b,#ef4444); color:#fff }

/* ── HISTORY ── */
.history-grid { display:flex; flex-direction:column; gap:.5rem }
.hist-item {
  display:flex; align-items:center; gap:.7rem;
  background:rgba(255,255,255,.04); border:1px solid var(--border);
  border-radius:8px; padding:.5rem .7rem; cursor:pointer;
  transition:var(--transition);
}
.hist-item:hover { border-color:var(--accent); background:rgba(124,58,237,.08) }
.hist-thumb { width:40px; height:40px; border-radius:4px; object-fit:contain; flex-shrink:0 }
.hist-meta { flex:1; min-width:0 }
.hist-label { font-size:.75rem; font-weight:600; white-space:nowrap; overflow:hidden; text-overflow:ellipsis }
.hist-time  { font-size:.68rem; color:var(--text3) }
.hist-type  { font-size:.65rem; padding:.1rem .4rem; border-radius:10px; background:rgba(124,58,237,.2); color:var(--accent) }

/* ── BULK ── */
.bulk-textarea { font-family:'JetBrains Mono'; font-size:.78rem; min-height:90px }
.bulk-results { display:flex; flex-wrap:wrap; gap:.75rem; margin-top:.5rem }
.bulk-item { text-align:center }
.bulk-item img { width:80px; height:80px; border-radius:6px }
.bulk-item p   { font-size:.65rem; color:var(--text2); margin-top:.25rem }

/* ── DYNAMIC FIELDS ── */
.field-group { display:none; flex-direction:column; gap:.75rem }
.field-group.active { display:flex }

/* Multi-link rows */
.ml-row { display:flex; gap:.4rem; align-items:center }
.ml-row input { flex:1 }
.ml-row .btn { padding:.45rem .6rem; flex-shrink:0 }

/* ── TOAST ── */
.toast-wrap { position:fixed; bottom:1.5rem; right:1.5rem; z-index:999; display:flex; flex-direction:column; gap:.5rem }
.toast {
  background:var(--bg3); border:1px solid var(--border);
  border-radius:var(--radius-sm); padding:.7rem 1.1rem;
  font-size:.82rem; color:var(--text);
  display:flex; align-items:center; gap:.6rem;
  box-shadow:0 8px 24px rgba(0,0,0,.4);
  animation: slideIn .3s ease;
  max-width:300px;
}
@keyframes slideIn { from{transform:translateX(100%);opacity:0} to{transform:translateX(0);opacity:1} }
.toast.success { border-color:var(--success) }
.toast.error   { border-color:var(--danger) }

/* ── SCROLLBAR ── */
::-webkit-scrollbar { width:5px }
::-webkit-scrollbar-track { background:transparent }
::-webkit-scrollbar-thumb { background:rgba(124,58,237,.4); border-radius:10px }

/* ── GENERATE BIG BUTTON ── */
.gen-btn-wrap { padding:.25rem 0 }
#generate-btn {
  width:100%; padding:1rem; font-size:1rem; letter-spacing:.04em;
  border-radius:12px;
  background:linear-gradient(135deg,#7c3aed,#06b6d4);
  color:#fff; font-weight:700; border:none; cursor:pointer;
  position:relative; overflow:hidden; transition:var(--transition);
  box-shadow: 0 8px 30px rgba(124,58,237,.45);
}
#generate-btn::before {
  content:''; position:absolute; inset:0;
  background:linear-gradient(135deg,rgba(255,255,255,.12),transparent);
}
#generate-btn:hover { transform:translateY(-2px); box-shadow:0 12px 40px rgba(124,58,237,.6) }
#generate-btn:active { transform:scale(.98) }

/* Download buttons */
.dl-grid { display:grid; grid-template-columns:1fr 1fr; gap:.5rem }

/* copy btn animation */
.copy-flash { animation: cpFlash .4s ease }
@keyframes cpFlash { 50%{color:var(--success)} }

/* ── RESPONSIVE ── */
@media(max-width:768px) {
  header { padding:.8rem 1rem }
  main { grid-template-columns:1fr }
  .panel { border-right:none; border-bottom:1px solid var(--border) }
  .panel:last-child { border-left:none }
}
</style>
</head>

<body>
<div class="bg-anim" aria-hidden="true"></div>

<div class="app-shell">

<!-- ══════════════ HEADER ══════════════ -->
<header>
  <div class="logo" role="banner" aria-label="QR Designer Pro">
    <div class="logo-icon" aria-hidden="true">⬡</div>
    <span>QR Designer <span style="color:var(--accent2)">Pro</span></span>
  </div>
  <div class="header-actions">
    <button class="btn btn-secondary btn-sm" onclick="toggleMode()" aria-label="Toggle dark/light mode" id="mode-btn">☀️ Light</button>
    <button class="btn btn-secondary btn-sm" onclick="openBulk()" aria-label="Bulk QR generation">📦 Bulk</button>
    <button class="btn btn-secondary btn-sm" onclick="resetDesign()" aria-label="Reset all design settings">↺ Reset</button>
  </div>
</header>

<!-- ══════════════ MAIN ══════════════ -->
<main>

<!-- ═══ LEFT PANEL — Editor ═══ -->
<div class="panel" id="left-panel" role="complementary" aria-label="QR Editor">

  <!-- QR Type -->
  <div>
    <div class="section-title">📌 QR Type</div>
    <div class="type-grid" role="tablist" aria-label="QR Code type selector">
      <button class="type-btn active" data-type="url"       role="tab" aria-selected="true"><span class="tb-icon">🔗</span>URL</button>
      <button class="type-btn" data-type="text"      role="tab"><span class="tb-icon">📝</span>Text</button>
      <button class="type-btn" data-type="email"     role="tab"><span class="tb-icon">📧</span>Email</button>
      <button class="type-btn" data-type="phone"     role="tab"><span class="tb-icon">📞</span>Phone</button>
      <button class="type-btn" data-type="whatsapp"  role="tab"><span class="tb-icon">💬</span>WhatsApp</button>
      <button class="type-btn" data-type="sms"       role="tab"><span class="tb-icon">💌</span>SMS</button>
      <button class="type-btn" data-type="wifi"      role="tab"><span class="tb-icon">📶</span>WiFi</button>
      <button class="type-btn" data-type="maps"      role="tab"><span class="tb-icon">🗺️</span>Maps</button>
      <button class="type-btn" data-type="vcard"     role="tab"><span class="tb-icon">👤</span>vCard</button>
      <button class="type-btn" data-type="multilink" role="tab"><span class="tb-icon">🔀</span>Multi-link</button>
      <button class="type-btn" data-type="filelink"  role="tab"><span class="tb-icon">📎</span>File Link</button>
    </div>
  </div>

  <!-- Dynamic Fields -->
  <div>
    <div class="section-title">📋 Content</div>

    <div class="field-group active" id="f-url">
      <div><label for="inp-url">URL</label><input type="url" id="inp-url" name="url" placeholder="https://example.com" aria-label="URL to encode"/></div>
    </div>

    <div class="field-group" id="f-text">
      <div><label for="inp-text">Text Content</label><textarea id="inp-text" name="text" placeholder="Enter any text..." aria-label="Text content"></textarea></div>
    </div>

    <div class="field-group" id="f-email">
      <div><label>To</label><input type="email" id="inp-email-to" name="email_to" placeholder="recipient@example.com" aria-label="Email recipient"/></div>
      <div><label>Subject</label><input type="text" id="inp-email-subject" name="email_subject" placeholder="Subject line" aria-label="Email subject"/></div>
      <div><label>Body</label><textarea id="inp-email-body" name="email_body" placeholder="Email body..." aria-label="Email body"></textarea></div>
    </div>

    <div class="field-group" id="f-phone">
      <div><label>Phone Number</label><input type="tel" id="inp-phone" name="phone" placeholder="+1 555 000 0000" aria-label="Phone number"/></div>
    </div>

    <div class="field-group" id="f-whatsapp">
      <div><label>WhatsApp Number (with country code)</label><input type="tel" id="inp-wa-number" name="wa_number" placeholder="+1234567890" aria-label="WhatsApp number"/></div>
      <div><label>Pre-filled Message</label><textarea id="inp-wa-msg" name="wa_message" placeholder="Hey! 👋" aria-label="WhatsApp pre-filled message"></textarea></div>
    </div>

    <div class="field-group" id="f-sms">
      <div><label>Phone Number</label><input type="tel" id="inp-sms-number" name="sms_number" placeholder="+1234567890" aria-label="SMS phone number"/></div>
      <div><label>Message</label><textarea id="inp-sms-body" name="sms_body" placeholder="Your SMS text..." aria-label="SMS message body"></textarea></div>
    </div>

    <div class="field-group" id="f-wifi">
      <div><label>Network Name (SSID)</label><input type="text" id="inp-wifi-ssid" name="wifi_ssid" placeholder="MyNetwork" aria-label="WiFi SSID"/></div>
      <div><label>Password</label><input type="text" id="inp-wifi-password" name="wifi_password" placeholder="password123" aria-label="WiFi password"/></div>
      <div><label>Security Type</label>
        <select id="inp-wifi-security" name="wifi_security" aria-label="WiFi security type">
          <option value="WPA">WPA/WPA2</option>
          <option value="WEP">WEP</option>
          <option value="nopass">None (Open)</option>
        </select>
      </div>
      <div class="toggle-row">
        <label>Hidden Network</label>
        <label class="toggle"><input type="checkbox" id="inp-wifi-hidden" name="wifi_hidden" aria-label="Hidden WiFi network"><span class="toggle-slider"></span></label>
      </div>
    </div>

    <div class="field-group" id="f-maps">
      <div><label>Search Query (or use lat/lng below)</label><input type="text" id="inp-maps-query" name="maps_query" placeholder="Eiffel Tower, Paris" aria-label="Maps search query"/></div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:.5rem">
        <div><label>Latitude</label><input type="text" id="inp-maps-lat" name="maps_lat" placeholder="48.8584" aria-label="Latitude"/></div>
        <div><label>Longitude</label><input type="text" id="inp-maps-lng" name="maps_lng" placeholder="2.2945" aria-label="Longitude"/></div>
      </div>
    </div>

    <div class="field-group" id="f-vcard">
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:.5rem">
        <div><label>Full Name</label><input type="text" id="inp-vc-name" name="vc_name" placeholder="Jane Doe" aria-label="Full name"/></div>
        <div><label>Organization</label><input type="text" id="inp-vc-org" name="vc_org" placeholder="Acme Inc" aria-label="Organization"/></div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:.5rem">
        <div><label>Phone</label><input type="tel" id="inp-vc-tel" name="vc_tel" placeholder="+1234567890" aria-label="vCard phone"/></div>
        <div><label>Email</label><input type="email" id="inp-vc-email" name="vc_email" placeholder="jane@acme.com" aria-label="vCard email"/></div>
      </div>
      <div><label>Website</label><input type="url" id="inp-vc-url" name="vc_url" placeholder="https://acme.com" aria-label="vCard website"/></div>
      <div><label>Address</label><input type="text" id="inp-vc-addr" name="vc_addr" placeholder="123 Main St, City" aria-label="vCard address"/></div>
    </div>

    <div class="field-group" id="f-multilink">
      <div><label>Page Slug (URL-friendly)</label><input type="text" id="inp-ml-slug" name="ml_slug" placeholder="my-links" aria-label="Landing page slug"/></div>
      <div><label>Page Title</label><input type="text" id="inp-ml-title" name="ml_title" placeholder="My Links" aria-label="Landing page title"/></div>
      <div>
        <label>Links</label>
        <div id="ml-links-wrap" style="display:flex;flex-direction:column;gap:.4rem"></div>
        <button class="btn btn-secondary btn-sm" style="margin-top:.4rem" onclick="addMLLink()" aria-label="Add link">+ Add Link</button>
      </div>
    </div>

    <div class="field-group" id="f-filelink">
      <div><label>File URL</label><input type="url" id="inp-file-url" name="file_url" placeholder="https://example.com/file.pdf" aria-label="File URL"/></div>
    </div>
  </div><!-- end Content -->

  <!-- Smart Options -->
  <div class="card">
    <div class="card-header" onclick="toggleCard(this)">
      <h3>🔐 Smart Options</h3><span class="card-toggle">▼</span>
    </div>
    <div class="card-body">
      <div><label for="inp-expiry">Expiry Date/Time</label><input type="datetime-local" id="inp-expiry" name="expiry" aria-label="QR expiry date and time"/></div>
      <div><label for="inp-scan-limit">Scan Limit</label><input type="number" id="inp-scan-limit" name="scan_limit" placeholder="e.g. 100" min="1" aria-label="Maximum scan count"/></div>
      <div><label for="inp-qr-password">Password Protection</label><input type="text" id="inp-qr-password" name="qr_password" placeholder="Leave blank for none" aria-label="QR code password"/></div>
    </div>
  </div>

  <!-- Generate Button -->
  <div class="gen-btn-wrap">
    <button id="generate-btn" onclick="generateQR()" aria-label="Generate QR Code">⚡ Generate QR Code</button>
  </div>

</div><!-- end left panel -->


<!-- ═══ CENTER PANEL — Preview ═══ -->
<div class="panel-center" id="center-panel" role="main" aria-label="QR Code Preview">

  <div class="qr-preview-wrap" aria-live="polite" aria-label="QR Code preview area">
    <div class="qr-preview-box" id="qr-box">
      <div class="spinner" id="spinner" role="status" aria-label="Generating..."></div>
      <div class="qr-placeholder" id="qr-placeholder">
        <div class="ph-icon" aria-hidden="true">⬡</div>
        <p>Your QR code appears here</p>
      </div>
      <img id="qr-img" alt="Generated QR Code" src="" aria-label="QR Code image"/>
    </div>
  </div>

  <!-- Contrast Badge -->
  <div id="contrast-badge" class="contrast-badge" role="status" aria-live="polite" style="display:none"></div>

  <!-- Preview Actions -->
  <div class="preview-actions">
    <button class="btn btn-secondary btn-sm" onclick="copyDataLink()" aria-label="Copy QR data link" id="copy-btn">📋 Copy Link</button>
    <button class="btn btn-secondary btn-sm" onclick="downloadQR('PNG',document.getElementById('inp-export-size').value)" aria-label="Download PNG">⬇ PNG</button>
    <button class="btn btn-secondary btn-sm" onclick="downloadQR('SVG',document.getElementById('inp-export-size').value)" aria-label="Download SVG">⬇ SVG</button>
  </div>

  <!-- Export size -->
  <div style="display:flex;align-items:center;gap:.6rem;font-size:.78rem">
    <label for="inp-export-size" style="color:var(--text2)">Export size:</label>
    <input type="number" id="inp-export-size" value="600" min="100" max="2000" style="width:75px;padding:.35rem .5rem" aria-label="Export size in pixels"/>
    <span style="color:var(--text3)">px</span>
    <button class="btn btn-primary btn-sm" onclick="downloadQR('PNG',document.getElementById('inp-export-size').value)" aria-label="Export high-res PNG">⬆ Hi-Res Export</button>
  </div>

  <!-- QR data display -->
  <div id="qr-data-display" style="font-family:'JetBrains Mono';font-size:.7rem;color:var(--text3);max-width:340px;word-break:break-all;text-align:center;display:none"></div>

</div><!-- end center panel -->


<!-- ═══ RIGHT PANEL — Design ═══ -->
<div class="panel" id="right-panel" role="complementary" aria-label="Design Controls">

  <!-- Templates -->
  <div>
    <div class="section-title">🎨 Presets</div>
    <div class="template-grid">
      <button class="tpl-btn t-modern"  onclick="applyTemplate('modern')"  aria-label="Modern template">Modern</button>
      <button class="tpl-btn t-neon"    onclick="applyTemplate('neon')"    aria-label="Neon template">⚡ Neon</button>
      <button class="tpl-btn t-minimal" onclick="applyTemplate('minimal')" aria-label="Minimal template">Minimal</button>
      <button class="tpl-btn t-dark"    onclick="applyTemplate('dark')"    aria-label="Dark template">Dark</button>
      <button class="tpl-btn t-biz"     onclick="applyTemplate('business')"aria-label="Business template">Business</button>
      <button class="tpl-btn t-sunset"  onclick="applyTemplate('sunset')"  aria-label="Sunset template">🌅 Sunset</button>
    </div>
  </div>

  <!-- Colors -->
  <div class="card">
    <div class="card-header" onclick="toggleCard(this)">
      <h3>🎨 Colors</h3><span class="card-toggle">▼</span>
    </div>
    <div class="card-body">
      <div>
        <label>Foreground Color</label>
        <div class="color-group">
          <input type="color" id="fg-color" value="#000000" aria-label="Foreground color picker" oninput="onDesignChange()"/>
          <input type="text" id="fg-hex" value="#000000" style="flex:1" aria-label="Foreground hex value" oninput="syncColorFromHex('fg')"/>
        </div>
      </div>
      <div>
        <label>Background Color</label>
        <div class="color-group">
          <input type="color" id="bg-color" value="#ffffff" aria-label="Background color picker" oninput="onDesignChange()"/>
          <input type="text" id="bg-hex" value="#ffffff" style="flex:1" aria-label="Background hex value" oninput="syncColorFromHex('bg')"/>
        </div>
      </div>
      <div class="toggle-row">
        <label>Gradient</label>
        <label class="toggle"><input type="checkbox" id="use-gradient" aria-label="Enable gradient" onchange="onDesignChange()"><span class="toggle-slider"></span></label>
      </div>
      <div id="gradient-end-wrap" style="display:none">
        <label>Gradient End Color</label>
        <div class="color-group">
          <input type="color" id="gradient-end" value="#06b6d4" aria-label="Gradient end color" oninput="onDesignChange()"/>
          <input type="text" id="ge-hex" value="#06b6d4" style="flex:1" aria-label="Gradient end hex" oninput="syncColorFromHex('ge')"/>
        </div>
      </div>
      <div class="toggle-row">
        <label>Transparent Background</label>
        <label class="toggle"><input type="checkbox" id="transparent" aria-label="Transparent background" onchange="onDesignChange()"><span class="toggle-slider"></span></label>
      </div>
    </div>
  </div>

  <!-- Style -->
  <div class="card">
    <div class="card-header" onclick="toggleCard(this)">
      <h3>🔷 Shape & Style</h3><span class="card-toggle">▼</span>
    </div>
    <div class="card-body">
      <div>
        <label for="body-style">Module Style</label>
        <select id="body-style" aria-label="QR module style" onchange="onDesignChange()">
          <option value="square">■ Square</option>
          <option value="rounded">◆ Rounded</option>
          <option value="dots">● Dots</option>
          <option value="hbars">▬ Horizontal Bars</option>
          <option value="vbars">▮ Vertical Bars</option>
          <option value="gapped">□ Gapped Square</option>
        </select>
      </div>
      <div>
        <label for="eye-style">Eye (Finder) Style</label>
        <select id="eye-style" aria-label="QR eye style" onchange="onDesignChange()">
          <option value="square">Square Eyes</option>
          <option value="rounded">Rounded Eyes</option>
        </select>
      </div>
      <div>
        <label>Eye Color</label>
        <div class="color-group">
          <input type="color" id="eye-color" value="#000000" aria-label="Eye color picker" oninput="onDesignChange()"/>
          <input type="text" id="eye-hex" value="#000000" style="flex:1" aria-label="Eye color hex" oninput="syncColorFromHex('eye')"/>
        </div>
      </div>
      <div>
        <label for="error-correct">Error Correction</label>
        <select id="error-correct" aria-label="Error correction level" onchange="onDesignChange()">
          <option value="L">L — Low (7%)</option>
          <option value="M" selected>M — Medium (15%)</option>
          <option value="Q">Q — Quartile (25%)</option>
          <option value="H">H — High (30%)</option>
        </select>
      </div>
    </div>
  </div>

  <!-- Size & Spacing -->
  <div class="card">
    <div class="card-header" onclick="toggleCard(this)">
      <h3>📐 Size & Spacing</h3><span class="card-toggle">▼</span>
    </div>
    <div class="card-body">
      <div>
        <label>QR Size</label>
        <div class="slider-wrap">
          <input type="range" id="qr-size" min="100" max="800" value="300" aria-label="QR code size" oninput="onDesignChange();document.getElementById('qr-size-val').textContent=this.value+'px'"/>
          <span id="qr-size-val">300px</span>
        </div>
      </div>
      <div>
        <label>Margin (quiet zone)</label>
        <div class="slider-wrap">
          <input type="range" id="qr-margin" min="0" max="20" value="4" aria-label="QR margin" oninput="onDesignChange();document.getElementById('qr-margin-val').textContent=this.value"/>
          <span id="qr-margin-val">4</span>
        </div>
      </div>
      <div>
        <label>Border Thickness</label>
        <div class="slider-wrap">
          <input type="range" id="border-thickness" min="0" max="30" value="0" aria-label="Border thickness" oninput="onDesignChange();document.getElementById('bt-val').textContent=this.value+'px'"/>
          <span id="bt-val">0px</span>
        </div>
      </div>
    </div>
  </div>

  <!-- Logo -->
  <div class="card">
    <div class="card-header" onclick="toggleCard(this)">
      <h3>🖼 Logo</h3><span class="card-toggle">▼</span>
    </div>
    <div class="card-body">
      <div><label>Upload Logo</label><input type="file" id="logo-upload" accept="image/*" aria-label="Upload logo image" onchange="handleLogoUpload(this)"/></div>
      <div>
        <label>Logo Size (%)</label>
        <div class="slider-wrap">
          <input type="range" id="logo-size" min="10" max="40" value="20" aria-label="Logo size percentage" oninput="onDesignChange();document.getElementById('logo-size-val').textContent=this.value+'%'"/>
          <span id="logo-size-val">20%</span>
        </div>
      </div>
      <div>
        <label>Logo Corner Radius</label>
        <div class="slider-wrap">
          <input type="range" id="logo-radius" min="0" max="50" value="8" aria-label="Logo border radius" oninput="onDesignChange();document.getElementById('logo-radius-val').textContent=this.value+'px'"/>
          <span id="logo-radius-val">8px</span>
        </div>
      </div>
      <button class="btn btn-secondary btn-sm" onclick="clearLogo()" aria-label="Remove logo">✕ Remove Logo</button>
    </div>
  </div>

  <!-- Frame -->
  <div class="card">
    <div class="card-header" onclick="toggleCard(this)">
      <h3>🖼 Frame & Text</h3><span class="card-toggle">▼</span>
    </div>
    <div class="card-body">
      <div><label>Frame Label Text</label><input type="text" id="frame-text" placeholder="Scan Me" aria-label="Frame label text" oninput="onDesignChange()"/></div>
      <div>
        <label>Frame Color</label>
        <div class="color-group">
          <input type="color" id="frame-color" value="#000000" aria-label="Frame color picker" oninput="onDesignChange()"/>
        </div>
      </div>
    </div>
  </div>

  <!-- Effects -->
  <div class="card">
    <div class="card-header" onclick="toggleCard(this)">
      <h3>✨ Effects</h3><span class="card-toggle">▼</span>
    </div>
    <div class="card-body">
      <div class="toggle-row">
        <label>Drop Shadow</label>
        <label class="toggle"><input type="checkbox" id="use-shadow" aria-label="Drop shadow effect" onchange="onDesignChange()"><span class="toggle-slider"></span></label>
      </div>
      <div class="toggle-row">
        <label>Glow Effect</label>
        <label class="toggle"><input type="checkbox" id="use-glow" aria-label="Glow effect" onchange="onDesignChange()"><span class="toggle-slider"></span></label>
      </div>
    </div>
  </div>

  <!-- History -->
  <div>
    <div class="section-title">🕑 History <button class="btn btn-secondary btn-sm" style="font-size:.65rem;padding:.2rem .5rem" onclick="clearHistory()" aria-label="Clear history">Clear</button></div>
    <div class="history-grid" id="history-list" aria-label="Recent QR codes" aria-live="polite"></div>
  </div>

</div><!-- end right panel -->

</main>
</div><!-- end app-shell -->

<!-- ══════════════ BULK MODAL ══════════════ -->
<div id="bulk-modal" style="display:none;position:fixed;inset:0;z-index:500;background:rgba(0,0,0,.7);
     backdrop-filter:blur(8px);align-items:center;justify-content:center" role="dialog" aria-modal="true" aria-label="Bulk QR generation">
  <div style="background:var(--bg2);border:1px solid var(--border);border-radius:var(--radius);
       padding:2rem;max-width:600px;width:90%;max-height:80vh;overflow-y:auto">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:1rem">
      <h2 style="font-size:1.1rem">📦 Bulk QR Generation</h2>
      <button class="btn btn-secondary btn-sm" onclick="closeBulk()" aria-label="Close bulk modal">✕</button>
    </div>
    <p style="font-size:.8rem;color:var(--text2);margin-bottom:.75rem">
      Enter one item per line as <code style="color:var(--accent2)">Label | URL</code> (up to 50)
    </p>
    <textarea class="bulk-textarea" id="bulk-input" style="width:100%;min-height:100px"
              placeholder="Google | https://google.com&#10;GitHub | https://github.com" aria-label="Bulk QR input"></textarea>
    <div style="display:flex;gap:.5rem;margin-top:.75rem">
      <button class="btn btn-primary" onclick="runBulk()" aria-label="Generate bulk QR codes">⚡ Generate All</button>
      <button class="btn btn-secondary" onclick="downloadBulkZip()" id="dl-zip-btn" style="display:none" aria-label="Download all as ZIP">⬇ Download All</button>
    </div>
    <div class="bulk-results" id="bulk-results" style="margin-top:1rem" aria-live="polite"></div>
  </div>
</div>

<!-- ══════════════ TOAST CONTAINER ══════════════ -->
<div class="toast-wrap" id="toast-wrap" role="status" aria-live="polite"></div>

<script>
/* ══════════════════════════════════════════
   QR DESIGNER PRO — Frontend JavaScript
══════════════════════════════════════════ */

// ─── State ────────────────────────────────
let currentQRData    = '';
let currentB64       = '';
let logoBas64        = '';
let debounceTimer    = null;
let isDarkMode       = true;

// ─── Init ─────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  addMLLink(); // start with one multi-link row
  setupGradientToggle();
  loadHistory();
});

// ─── Theme ───────────────────────────────
function toggleMode() {
  isDarkMode = !isDarkMode;
  document.body.classList.toggle('light-mode', !isDarkMode);
  document.getElementById('mode-btn').textContent = isDarkMode ? '☀️ Light' : '🌙 Dark';
}

// ─── QR Type Tabs ────────────────────────
document.querySelectorAll('.type-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.type-btn').forEach(b => {
      b.classList.remove('active');
      b.setAttribute('aria-selected','false');
    });
    btn.classList.add('active');
    btn.setAttribute('aria-selected','true');

    const type = btn.dataset.type;
    document.querySelectorAll('.field-group').forEach(f => f.classList.remove('active'));
    const fg = document.getElementById('f-' + type);
    if (fg) fg.classList.add('active');
  });
});

function getActiveType() {
  const active = document.querySelector('.type-btn.active');
  return active ? active.dataset.type : 'url';
}

// ─── Collect form data ──────────────────
function collectFormData() {
  const type = getActiveType();
  const data = {
    qr_type:       type,
    fg_color:      document.getElementById('fg-color').value,
    bg_color:      document.getElementById('bg-color').value,
    gradient:      document.getElementById('use-gradient').checked,
    gradient_end:  document.getElementById('gradient-end').value,
    transparent:   document.getElementById('transparent').checked,
    size:          parseInt(document.getElementById('qr-size').value),
    margin:        parseInt(document.getElementById('qr-margin').value),
    error_correct: document.getElementById('error-correct').value,
    body_style:    document.getElementById('body-style').value,
    eye_style:     document.getElementById('eye-style').value,
    eye_color:     document.getElementById('eye-color').value,
    logo_b64:      logoBas64,
    logo_size:     parseInt(document.getElementById('logo-size').value),
    logo_radius:   parseInt(document.getElementById('logo-radius').value),
    frame_text:    document.getElementById('frame-text').value,
    frame_color:   document.getElementById('frame-color').value,
    border_thickness: parseInt(document.getElementById('border-thickness').value),
    shadow:        document.getElementById('use-shadow').checked,
    glow:          document.getElementById('use-glow').checked,
    expiry:        document.getElementById('inp-expiry').value,
    scan_limit:    document.getElementById('inp-scan-limit').value,
    qr_password:   document.getElementById('inp-qr-password').value,
    // type-specific
    url:           (document.getElementById('inp-url')||{}).value || '',
    text:          (document.getElementById('inp-text')||{}).value || '',
    email_to:      (document.getElementById('inp-email-to')||{}).value || '',
    email_subject: (document.getElementById('inp-email-subject')||{}).value || '',
    email_body:    (document.getElementById('inp-email-body')||{}).value || '',
    phone:         (document.getElementById('inp-phone')||{}).value || '',
    wa_number:     (document.getElementById('inp-wa-number')||{}).value || '',
    wa_message:    (document.getElementById('inp-wa-msg')||{}).value || '',
    sms_number:    (document.getElementById('inp-sms-number')||{}).value || '',
    sms_body:      (document.getElementById('inp-sms-body')||{}).value || '',
    wifi_ssid:     (document.getElementById('inp-wifi-ssid')||{}).value || '',
    wifi_password: (document.getElementById('inp-wifi-password')||{}).value || '',
    wifi_security: (document.getElementById('inp-wifi-security')||{}).value || 'WPA',
    wifi_hidden:   (document.getElementById('inp-wifi-hidden')||{}).checked || false,
    maps_query:    (document.getElementById('inp-maps-query')||{}).value || '',
    maps_lat:      (document.getElementById('inp-maps-lat')||{}).value || '',
    maps_lng:      (document.getElementById('inp-maps-lng')||{}).value || '',
    vc_name:       (document.getElementById('inp-vc-name')||{}).value || '',
    vc_org:        (document.getElementById('inp-vc-org')||{}).value || '',
    vc_tel:        (document.getElementById('inp-vc-tel')||{}).value || '',
    vc_email:      (document.getElementById('inp-vc-email')||{}).value || '',
    vc_url:        (document.getElementById('inp-vc-url')||{}).value || '',
    vc_addr:       (document.getElementById('inp-vc-addr')||{}).value || '',
    ml_slug:       (document.getElementById('inp-ml-slug')||{}).value || '',
    ml_title:      (document.getElementById('inp-ml-title')||{}).value || '',
    ml_links:      getMLLinks(),
    file_url:      (document.getElementById('inp-file-url')||{}).value || '',
  };
  return data;
}

// ─── Generate ───────────────────────────
async function generateQR() {
  showSpinner(true);
  try {
    const data = collectFormData();
    const res  = await fetch('/generate', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify(data),
    });
    const json = await res.json();
    if (!res.ok || json.error) {
      toast('❌ ' + (json.error || 'Error generating QR'), 'error');
      return;
    }
    // Show image
    const img = document.getElementById('qr-img');
    const ph  = document.getElementById('qr-placeholder');
    img.src = json.b64;
    img.style.display = 'block';
    ph.style.display  = 'none';
    currentB64    = json.b64;
    currentQRData = json.data;

    // Data display
    const dd = document.getElementById('qr-data-display');
    dd.textContent = json.data;
    dd.style.display = 'block';

    // Contrast badge
    if (json.contrast) showContrastBadge(json.contrast);

    // History
    if (json.history) renderHistory(json.history);

    toast('✅ QR generated!', 'success');
  } catch(e) {
    toast('❌ Network error: ' + e.message, 'error');
  } finally {
    showSpinner(false);
  }
}

// Real-time live preview debounced
function onDesignChange() {
  // sync gradient toggle
  document.getElementById('gradient-end-wrap').style.display =
    document.getElementById('use-gradient').checked ? 'block' : 'none';
  // sync hex inputs from color pickers
  document.getElementById('fg-hex').value = document.getElementById('fg-color').value;
  document.getElementById('bg-hex').value = document.getElementById('bg-color').value;
  document.getElementById('ge-hex').value = document.getElementById('gradient-end').value;
  document.getElementById('eye-hex').value = document.getElementById('eye-color').value;

  if (currentQRData) {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(generateQR, 600);
  }
}

function setupGradientToggle() {
  document.getElementById('use-gradient').addEventListener('change', onDesignChange);
}

function syncColorFromHex(which) {
  const map = { fg:'fg-color', bg:'bg-color', ge:'gradient-end', eye:'eye-color' };
  const hexMap = { fg:'fg-hex', bg:'bg-hex', ge:'ge-hex', eye:'eye-hex' };
  const val = document.getElementById(hexMap[which]).value;
  if (/^#[0-9a-fA-F]{6}$/.test(val)) {
    document.getElementById(map[which]).value = val;
    onDesignChange();
  }
}

// ─── Download ───────────────────────────
async function downloadQR(fmt, size) {
  if (!currentQRData) { toast('Generate a QR first!','error'); return; }
  try {
    const data = {...collectFormData(), format: fmt, export_size: parseInt(size)||600};
    const res  = await fetch('/download', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(data)
    });
    if (!res.ok) { toast('Download failed','error'); return; }
    const blob = await res.blob();
    const url  = URL.createObjectURL(blob);
    const a    = document.createElement('a');
    a.href = url; a.download = 'qrcode.' + fmt.toLowerCase(); a.click();
    URL.revokeObjectURL(url);
    toast('✅ Downloaded as ' + fmt, 'success');
  } catch(e) {
    toast('Download error: ' + e.message, 'error');
  }
}

// ─── Copy Link ──────────────────────────
function copyDataLink() {
  if (!currentQRData) { toast('Generate a QR first!','error'); return; }
  navigator.clipboard.writeText(currentQRData).then(() => {
    const btn = document.getElementById('copy-btn');
    btn.classList.add('copy-flash');
    setTimeout(() => btn.classList.remove('copy-flash'), 500);
    toast('📋 Copied to clipboard!', 'success');
  });
}

// ─── Logo ───────────────────────────────
function handleLogoUpload(input) {
  const file = input.files[0];
  if (!file) return;
  if (file.size > 2*1024*1024) { toast('Logo max 2MB','error'); return; }
  const reader = new FileReader();
  reader.onload = e => {
    logoBas64 = e.target.result;
    toast('Logo loaded ✓','success');
  };
  reader.readAsDataURL(file);
}

function clearLogo() {
  logoBas64 = '';
  document.getElementById('logo-upload').value = '';
  toast('Logo removed','success');
}

// ─── Multi-link ─────────────────────────
let mlLinkCount = 0;
function addMLLink() {
  mlLinkCount++;
  const wrap = document.getElementById('ml-links-wrap');
  const row  = document.createElement('div');
  row.className = 'ml-row';
  row.id = 'ml-row-' + mlLinkCount;
  row.innerHTML = `
    <input type="text" placeholder="Label" class="ml-label" aria-label="Link label"/>
    <input type="url"  placeholder="https://..." class="ml-url" aria-label="Link URL"/>
    <button class="btn btn-secondary btn-sm" onclick="removeMLLink(${mlLinkCount})" aria-label="Remove link">✕</button>
  `;
  wrap.appendChild(row);
}
function removeMLLink(id) {
  const el = document.getElementById('ml-row-'+id);
  if (el) el.remove();
}
function getMLLinks() {
  const rows = document.querySelectorAll('.ml-row');
  const links = [];
  rows.forEach(r => {
    const label = r.querySelector('.ml-label').value.trim();
    const url   = r.querySelector('.ml-url').value.trim();
    if (label && url) links.push({label, url});
  });
  return JSON.stringify(links);
}

// ─── Templates ──────────────────────────
const templates = {
  modern:   { fg:'#1e293b', bg:'#f8fafc', gradient:false, body_style:'rounded', eye_color:'#1e293b', frame_text:'Scan Me', frame_color:'#1e293b' },
  neon:     { fg:'#39ff14', bg:'#0a0a0a', gradient:true, gradient_end:'#00ffff', body_style:'dots', eye_color:'#39ff14', frame_text:'⚡ Scan', frame_color:'#0a0a0a' },
  minimal:  { fg:'#000000', bg:'#ffffff', gradient:false, body_style:'square', eye_color:'#000000', frame_text:'', frame_color:'#ffffff' },
  dark:     { fg:'#7c3aed', bg:'#0f0f1a', gradient:true, gradient_end:'#06b6d4', body_style:'rounded', eye_color:'#06b6d4', frame_text:'Scan Me', frame_color:'#0f0f1a' },
  business: { fg:'#ffffff', bg:'#1d4ed8', gradient:true, gradient_end:'#1e40af', body_style:'square', eye_color:'#ffffff', frame_text:'Visit Us', frame_color:'#1d4ed8' },
  sunset:   { fg:'#7f1d1d', bg:'#fff7ed', gradient:true, gradient_end:'#ef4444', body_style:'rounded', eye_color:'#dc2626', frame_text:'Scan Me', frame_color:'#92400e' },
};

function applyTemplate(name) {
  const t = templates[name];
  if (!t) return;
  document.getElementById('fg-color').value    = t.fg;
  document.getElementById('fg-hex').value      = t.fg;
  document.getElementById('bg-color').value    = t.bg;
  document.getElementById('bg-hex').value      = t.bg;
  document.getElementById('use-gradient').checked = t.gradient;
  if (t.gradient_end) {
    document.getElementById('gradient-end').value = t.gradient_end;
    document.getElementById('ge-hex').value = t.gradient_end;
  }
  document.getElementById('body-style').value  = t.body_style;
  document.getElementById('eye-color').value   = t.eye_color;
  document.getElementById('eye-hex').value     = t.eye_color;
  document.getElementById('frame-text').value  = t.frame_text;
  document.getElementById('frame-color').value = t.frame_color;
  onDesignChange();
  toast('🎨 Template applied: ' + name, 'success');
}

// ─── Reset ───────────────────────────────
function resetDesign() {
  document.getElementById('fg-color').value = '#000000';
  document.getElementById('fg-hex').value   = '#000000';
  document.getElementById('bg-color').value = '#ffffff';
  document.getElementById('bg-hex').value   = '#ffffff';
  document.getElementById('use-gradient').checked  = false;
  document.getElementById('transparent').checked   = false;
  document.getElementById('body-style').value = 'square';
  document.getElementById('eye-style').value  = 'square';
  document.getElementById('eye-color').value  = '#000000';
  document.getElementById('eye-hex').value    = '#000000';
  document.getElementById('qr-size').value    = 300;
  document.getElementById('qr-margin').value  = 4;
  document.getElementById('border-thickness').value = 0;
  document.getElementById('frame-text').value = '';
  document.getElementById('use-shadow').checked = false;
  document.getElementById('use-glow').checked   = false;
  document.getElementById('error-correct').value = 'M';
  document.getElementById('gradient-end-wrap').style.display = 'none';
  clearLogo();
  // update display values
  document.getElementById('qr-size-val').textContent  = '300px';
  document.getElementById('qr-margin-val').textContent = '4';
  document.getElementById('bt-val').textContent        = '0px';
  document.getElementById('logo-size-val').textContent = '20%';
  document.getElementById('logo-radius-val').textContent = '8px';
  toast('↺ Design reset', 'success');
}

// ─── Card Collapse ───────────────────────
function toggleCard(header) {
  const card = header.closest('.card');
  card.classList.toggle('collapsed');
}

// ─── Contrast Badge ──────────────────────
function showContrastBadge(c) {
  const el = document.getElementById('contrast-badge');
  el.textContent = c.message;
  el.className = 'contrast-badge ' + (c.ok ? 'ok' : 'bad');
  el.style.display = 'block';
}

// ─── History ─────────────────────────────
function renderHistory(list) {
  const wrap = document.getElementById('history-list');
  if (!list || !list.length) { wrap.innerHTML = '<p style="font-size:.75rem;color:var(--text3)">No history yet</p>'; return; }
  wrap.innerHTML = list.map(h => `
    <div class="hist-item" onclick="loadFromHistory('${h.id}')" role="button" tabindex="0" aria-label="Load QR: ${h.label}">
      <img class="hist-thumb" src="${h.b64}" alt="QR thumbnail" loading="lazy"/>
      <div class="hist-meta">
        <div class="hist-label">${escHtml(h.label)}</div>
        <div class="hist-time">${h.created_at}</div>
      </div>
      <span class="hist-type">${h.type}</span>
    </div>
  `).join('');
}

function loadHistory() {
  fetch('/history').then(r=>r.json()).then(j=>renderHistory(j.history)).catch(()=>{});
}

function loadFromHistory(id) {
  // find in current list and display
  const wrap = document.getElementById('history-list');
  const items = wrap.querySelectorAll('.hist-item');
  // simple: just re-render the QR from its b64
  // We'd need server-side storage to truly reload — here we just show the thumbnail
  toast('💡 Tip: re-configure fields and regenerate to tweak this QR', 'success');
}

function clearHistory() {
  QR_HISTORY = [];
  document.getElementById('history-list').innerHTML = '';
  toast('History cleared', 'success');
}

// ─── Bulk ────────────────────────────────
function openBulk() { document.getElementById('bulk-modal').style.display = 'flex'; }
function closeBulk() { document.getElementById('bulk-modal').style.display = 'none'; }

let bulkResults = [];
async function runBulk() {
  const raw = document.getElementById('bulk-input').value.trim();
  if (!raw) { toast('Enter items first','error'); return; }
  const items = raw.split('\n').map(line => {
    const parts = line.split('|').map(s=>s.trim());
    return { label: parts[0] || parts[0], data: parts[1] || parts[0] };
  }).filter(i => i.data);

  if (!items.length) { toast('No valid items','error'); return; }

  const res  = document.getElementById('bulk-results');
  res.innerHTML = '<span style="color:var(--text2);font-size:.8rem">Generating...</span>';

  try {
    const r = await fetch('/bulk', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({items, error_correct:'M'})
    });
    const json = await r.json();
    if (json.error) { toast('Bulk error: '+json.error,'error'); return; }
    bulkResults = json.results;
    res.innerHTML = json.results.map((item,i) => `
      <div class="bulk-item">
        <img src="${item.b64 || ''}" alt="${escHtml(item.label)}" loading="lazy"/>
        <p>${escHtml(item.label)}</p>
        ${item.b64 ? `<a href="${item.b64}" download="qr_${i}.png" class="btn btn-secondary btn-sm" style="margin-top:.25rem">⬇</a>` : '<span style="color:var(--danger);font-size:.7rem">Error</span>'}
      </div>
    `).join('');
    document.getElementById('dl-zip-btn').style.display = 'inline-flex';
    toast(`✅ ${json.results.length} QR codes generated!`, 'success');
  } catch(e) {
    toast('Bulk error: '+e.message,'error');
  }
}

function downloadBulkZip() {
  // Without JSZip CDN (no network), trigger individual downloads
  bulkResults.forEach((item, i) => {
    if (!item.b64) return;
    setTimeout(() => {
      const a = document.createElement('a');
      a.href = item.b64;
      a.download = `qr_${i}_${(item.label||'').replace(/\W/g,'_')}.png`;
      a.click();
    }, i * 200);
  });
  toast('Downloading each QR individually…', 'success');
}

// ─── Spinner ─────────────────────────────
function showSpinner(v) {
  document.getElementById('spinner').style.display = v ? 'block' : 'none';
  document.getElementById('generate-btn').disabled = v;
}

// ─── Toast ───────────────────────────────
function toast(msg, type='success') {
  const wrap = document.getElementById('toast-wrap');
  const el   = document.createElement('div');
  el.className = 'toast ' + type;
  el.innerHTML = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

// ─── Util ────────────────────────────────
function escHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// Keyboard accessibility for history items
document.getElementById('history-list').addEventListener('keydown', e => {
  if (e.key === 'Enter' || e.key === ' ') e.target.click();
});

// Close bulk modal on backdrop click
document.getElementById('bulk-modal').addEventListener('click', e => {
  if (e.target === document.getElementById('bulk-modal')) closeBulk();
});
</script>
</body>
</html>
"""

# ─── Run ─────────────────────────────────────────────────────────────────────
if __name__ == '__main__':
    print("""
╔══════════════════════════════════════════════════════╗
║           QR Designer Pro — Starting Up              ║
║  → Open: http://localhost:5000                       ║
║  → Stop: Ctrl+C                                      ║
╚══════════════════════════════════════════════════════╝
""")
    app.run(debug=False, host='0.0.0.0', port=5000)
