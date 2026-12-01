"""Trazado vectorial de separadores ráster y representación de los iconos resultantes."""

import collections
import functools
import html
import math
import re

import pymupdf


ICON_HEIGHT = 1.3     # em: alto de un separador hecho icono
ICON_MAX_WIDTH = 12.0  # em: tope de ancho para separadores muy alargados (rayas)


@functools.lru_cache(maxsize=64)  # el mismo adorno se repite en todo el libro
def trace_svg(data, size=128):
    """Silueta vectorial de un adorno (separador dibujado o imagen propia, PNG o JPG): sin el fondo (transparente, o
    el de las esquinas, también en degradado), sin motas sueltas, recortada y en currentColor (el color del texto,
    también en modo oscuro del lector), con hasta 3 niveles de tono acumulados por fill-opacity, curvas suaves (Q) y
    esquinas nítidas (L). "" si la imagen no se lee o no hay figura."""
    try:
        pix = pymupdf.Pixmap(data)
        if pix.width <= 0 or pix.height <= 0:
            return ""
        if pix.colorspace and pix.colorspace.n not in (1, 3):  # CMYK, paleta
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        # un adorno pequeño en un lienzo enorme (kugiri.jpg: 95×2048 casi todo blanco) se escalaba entero y perdía
        # las rayas finas: se recorta a lo que no es fondo, a resolución original, y se traza el recorte
        gray = pymupdf.Pixmap(pymupdf.csGRAY, pix)
        box = _content_box(gray)
        if box:
            x0, y0, x1, y1 = box
            n, s, gw = gray.n, gray.samples, gray.width
            crop = b"".join(s[(y * gw + x0) * n:(y * gw + x1) * n] for y in range(y0, y1))
            return trace_svg(pymupdf.Pixmap(pymupdf.csGRAY, x1 - x0, y1 - y0, crop, gray.alpha).tobytes("png"), size)
        orig_w, orig_h = pix.width, pix.height
        # trabajar a más resolución en adornos pequeños conserva rayas finas y esquinas con precisión subpíxel
        out_scale = min(size / max(orig_h, 1), size * 6 / max(orig_w, 1), 4.0)
        work_h = max(size * 2, 128)
        work_scale = max(min(work_h / max(orig_h, 1), size * 6 / max(orig_w, 1), 6.0), min(out_scale, 1.0))
        max_pixels = 85_000  # tope de píxeles aplicado al final y siempre para que sea rápido en Python puro
        if orig_w * work_scale * orig_h * work_scale > max_pixels:
            work_scale = math.sqrt(max_pixels / max(orig_w * orig_h, 1))
        target_w = max(1, round(orig_w * work_scale))
        target_h = max(1, round(orig_h * work_scale))
        while target_w * target_h > max_pixels and (target_w > 1 or target_h > 1):
            if target_w >= target_h and target_w > 1:
                target_w -= 1
            elif target_h > 1:
                target_h -= 1
            else:
                break
        # pasar a gris (con su alfa) antes de escalar ahorra memoria y acelera el remuestreo de MuPDF
        pix_orig = pymupdf.Pixmap(pymupdf.csGRAY, pix)
        if orig_w * orig_h > max_pixels or abs(work_scale - 1) > 0.05:
            pix = pymupdf.Pixmap(pix_orig, target_w, target_h, None)
        else:
            pix = pix_orig
    except Exception:
        return ""
    w, h, samples = pix.width, pix.height, pix.samples
    total = w * h
    sx = out_scale * orig_w / w
    sy = out_scale * orig_h / h
    actual_scale = w / max(orig_w, 1)
    upscaled = w > orig_w or h > orig_h

    if pix.alpha:
        gray_pre = samples[0::2]
        alpha = samples[1::2]
        has_alpha = min(alpha) < 128
    else:
        gray_pre = samples
        alpha = None
        has_alpha = False

    solid_dark = False
    if has_alpha:
        # alfa de fondo a partir de la mediana de las 4 esquinas (descarta fondos semitransparentes)
        bg_alpha = sorted((alpha[0], alpha[w - 1], alpha[(h - 1) * w], alpha[total - 1]))[1]
        if bg_alpha > 0:
            shift_lut = bytes(0 if a <= bg_alpha else a - bg_alpha for a in range(256))
            sig = alpha.translate(shift_lut)
            sig_orig = pix_orig.samples[1::2].translate(shift_lut) if upscaled else sig
        else:
            sig = alpha
            sig_orig = pix_orig.samples[1::2] if upscaled else alpha
        # PNG con transparencia: umbral mínimo bajo para no perder rayas finas antialias, combinado con media altura
        # local para que los bordes de figuras sólidas corten al ~50 % y no engorden al agrandar la imagen
        counts = [sig.count(i) for i in range(256)]
        cut = max(24, min(52, _otsu(counts) // 3))
        if max(sig) < cut:
            return ""
    else:
        # fondo opaco (también en degradado): distancia al fondo bilineal de las 4 esquinas y tono normalizado
        far, tone = _opaque_far_tone(gray_pre, w, h)
        counts = [far.count(i) for i in range(256)]
        # mitad de Otsu como piso: conserva líneas finas y rellenos grises medios dejando fuera el ruido del fondo
        cut = max(_otsu(counts) // 2, 28)
        if max(far) <= cut:
            # imagen uniformemente oscura (p. ej. raya 400×2 o 2000×1 recortada sin margen): toda la imagen es tinta
            if max(gray_pre) < 128 and (pix.alpha or max(orig_w, orig_h) >= 8 * min(orig_w, orig_h)):
                solid_dark = True
            else:
                return ""
        sig = far
        if not solid_dark:
            if upscaled:
                orig_gray = pix_orig.samples[0::2] if pix_orig.alpha else pix_orig.samples
                sig_orig = _opaque_far_tone(orig_gray, orig_w, orig_h)[0]
            else:
                sig_orig = far

    if solid_dark:
        fg = bytearray([1] * total)
        tone = bytearray(255 - g for g in gray_pre)
    else:
        # máximos y mínimos locales 3×3 a resolución original (escalados igual que la imagen) para media altura:
        # con picos sólidos (~255) corta en ~54 % (borde exacto tras interpolar); en rayas subpíxel (<1 px) baja a
        # ~36-40 % porque el remuestreo atenúa picos de 1 px; en interiores (lmin >= cut) no recorta rellenos claros
        sw, sh = (orig_w, orig_h) if upscaled else (w, h)
        lmax_b, lmin_b = _local_extrema(sig_orig, sw, sh)
        if upscaled:
            lmax = pymupdf.Pixmap(pymupdf.Pixmap(pymupdf.csGRAY, sw, sh, lmax_b, 0), w, h, None).samples
            lmin = pymupdf.Pixmap(pymupdf.Pixmap(pymupdf.csGRAY, sw, sh, lmin_b, 0), w, h, None).samples
        else:
            lmax, lmin = lmax_b, lmin_b
        half_lut = bytes(max(cut, int(m * (0.34 + 0.20 * (m / 255.0) ** 2))) for m in range(256))
        thresh = lmax.translate(half_lut)

        fg = bytearray(total)
        if has_alpha:
            # el tono es la oscuridad del color des-premultiplicado usando el alfa real de MuPDF
            tone = bytearray(total)
            for i in range(total):
                s = sig[i]
                if s >= cut and (lmin[i] >= cut or s >= thresh[i]):
                    fg[i] = 1
                    a = alpha[i]
                    lum = (gray_pre[i] * 255 + (a >> 1)) // a
                    tone[i] = 0 if lum >= 255 else 255 - lum
        else:
            for i in range(total):
                s = sig[i]
                if s > cut and (lmin[i] > cut or s >= thresh[i]):
                    fg[i] = 1

    fg = _without_specks(_bridge_diagonals(fg, w), w, h)
    # caja ajustada a la figura
    x0, y0, x1, y1 = w, h, 0, 0
    for y in range(h):
        base = y * w
        row = fg[base:base + w]
        if any(row):
            if y < y0:
                y0 = y
            y1 = y + 1
            first = row.find(1)
            if first < x0:
                x0 = first
            last = row.rfind(1) + 1
            if last > x1:
                x1 = last
    if x0 >= x1 or y0 >= y1:
        return ""

    layers = _tone_layers(fg, tone, w, h, x0, y0, x1, y1, actual_scale)
    # tolerancia en rejilla equivalente a ~0,85 unidades del viewBox final: elimina escalones del reescalado y
    # mantiene pocos nodos sin redondear esquinas ni perder curvas finas
    tol = max(0.85, min(2.4, 0.85 / max(max(sx, sy), 0.1)))
    corner_min = max(2, min(4, round(actual_scale) + 1))
    svg_paths = []
    for mask, op in layers:
        d = _trace_mask(mask, w, h, x0, y0, x1, y1, sx, sy, tol, corner_min)
        if d:
            svg_paths.append((d, op))
    if not svg_paths:
        return ""
    vw = _num((x1 - x0) * sx)
    vh = _num((y1 - y0) * sy)
    if len(svg_paths) == 1:
        # un solo tono: exactamente un <path> sin fill-opacity, igual que antes
        body = f'<path fill="currentColor" fill-rule="evenodd" d="{svg_paths[0][0]}"/>'
    else:
        parts = []
        for d, op in svg_paths:
            op_str = "1" if op is None or op >= 0.995 else f"{op:.2f}".rstrip("0").rstrip(".")
            parts.append(f'<path fill="currentColor" fill-opacity="{op_str}" fill-rule="evenodd" d="{d}"/>')
        body = "".join(parts)
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vw} {vh}">{body}</svg>'


def _opaque_far_tone(gray, w, h):
    """Distancia al fondo bilineal de las 4 esquinas (far) y oscuridad normalizada (tone) para una imagen en gris."""
    total = w * h
    if w >= 4 and h >= 4:
        c00 = (gray[0] + gray[1] + gray[w] + gray[w + 1]) * 0.25
        c10 = (gray[w - 2] + gray[w - 1] + gray[2 * w - 2] + gray[2 * w - 1]) * 0.25
        c01 = (gray[(h - 2) * w] + gray[(h - 2) * w + 1] + gray[(h - 1) * w] + gray[(h - 1) * w + 1]) * 0.25
        c11 = (gray[(h - 1) * w - 2] + gray[(h - 1) * w - 1] + gray[total - 2] + gray[total - 1]) * 0.25
    else:
        c00, c10, c01, c11 = float(gray[0]), float(gray[w - 1]), float(gray[(h - 1) * w]), float(gray[total - 1])
    if max(c00, c10, c01, c11) - min(c00, c10, c01, c11) <= 4.0:
        # fondo uniforme (caso habitual): tablas de 256 entradas en C con bytes.translate
        bg = (c00 + c10 + c01 + c11) * 0.25
        max_span = max(bg, 255.0 - bg, 1.0)
        far_lut = bytes(min(255, int(abs(g - bg))) for g in range(256))
        tone_lut = bytes(min(255, int(abs(g - bg) * 255.0 / max_span + 0.5)) for g in range(256))
        return gray.translate(far_lut), gray.translate(tone_lut)
    steps = [x / max(w - 1, 1) for x in range(w)]
    far = bytearray(total)
    tone = bytearray(total)
    inv_h = 1.0 / max(h - 1, 1)
    for y in range(h):
        v = y * inv_h
        left = c00 + (c01 - c00) * v
        right = c10 + (c11 - c10) * v
        span = right - left
        base = y * w
        row = gray[base:base + w]
        for x in range(w):
            bg = left + span * steps[x]
            d = abs(row[x] - bg)
            far[base + x] = 255 if d >= 255 else int(d)
            max_span = bg if bg >= 127.5 else 255.0 - bg
            if max_span < 1.0:
                max_span = 1.0
            ti = int(d * 255.0 / max_span + 0.5)
            tone[base + x] = 255 if ti >= 255 else ti
    return bytes(far), bytearray(tone)


def _local_extrema(buf, w, h):
    """Máximo y mínimo en vecindad 3×3 (radio 1) de un plano de bytes, por pasada separable en C con map(max/min)."""
    total = w * h
    if w > 1:
        left = bytearray(total)
        right = bytearray(total)
        left[1:] = buf[:-1]
        right[:-1] = buf[1:]
        for y in range(h):
            b = y * w
            left[b] = buf[b]
            right[b + w - 1] = buf[b + w - 1]
        hmax = bytes(map(max, left, buf, right, strict=True))
        hmin = bytes(map(min, left, buf, right, strict=True))
    else:
        hmax = hmin = buf
    if h > 1:
        omax = bytes(map(max, hmax[:w] + hmax[:-w], hmax, hmax[w:] + hmax[-w:], strict=True))
        omin = bytes(map(min, hmin[:w] + hmin[:-w], hmin, hmin[w:] + hmin[-w:], strict=True))
    else:
        omax, omin = hmax, hmin
    return omax, omin


def _tone_layers(fg, tone, w, h, x0, y0, x1, y1, scale):
    """Clasifica la tinta de fg en 1 a 3 niveles de tono acumulados [(mask, opacity), ...].
    Solo crea un nivel adicional si tiene zonas interiores gruesas (descarta el borde antialias) y área relevante."""
    # histograma de píxeles interiores localmente planos o en cresta (excluye rampas antialias)
    flat_hist = [0] * 256
    fg_area = 0
    for y in range(y0, y1):
        base = y * w
        for x in range(x0, x1):
            i = base + x
            if not fg[i]:
                continue
            fg_area += 1
            if x > x0 and x + 1 < x1 and y > y0 and y + 1 < y1:
                if fg[i - 1] and fg[i + 1] and fg[i - w] and fg[i + w]:
                    if abs(tone[i + 1] - tone[i - 1]) <= 28 and abs(tone[i + w] - tone[i - w]) <= 28:
                        flat_hist[tone[i]] += 1
    n_flat = sum(flat_hist)
    if n_flat < 16 or fg_area < 24:
        return [(fg, None)]

    # probar 2 niveles con Otsu sobre los píxeles planos
    t1 = _otsu(flat_hist)
    n1 = sum(flat_hist[:t1 + 1])
    n2 = n_flat - n1
    if n1 < n_flat * 0.04 or n2 < n_flat * 0.04:
        return [(fg, None)]
    m1 = sum(v * c for v, c in enumerate(flat_hist[:t1 + 1])) / n1
    m2 = sum(v * c for v, c in enumerate(flat_hist[t1 + 1:], t1 + 1)) / n2
    if m2 - m1 < 48.0:
        return [(fg, None)]

    # comprobar si hay un 3.er tono bien separado (k-means 1D sobre el histograma de 256 entradas)
    means = [m1, m2]
    thresholds = [t1]
    sse2 = (sum(c * (v - m1) ** 2 for v, c in enumerate(flat_hist[:t1 + 1]))
            + sum(c * (v - m2) ** 2 for v, c in enumerate(flat_hist[t1 + 1:], t1 + 1)))
    c1, c2, c3 = m1, 0.5 * (m1 + m2), m2
    for _ in range(8):
        b1 = int(0.5 * (c1 + c2))
        b2 = int(0.5 * (c2 + c3))
        s1 = sum(flat_hist[:b1 + 1])
        s2 = sum(flat_hist[b1 + 1:b2 + 1])
        s3 = n_flat - s1 - s2
        if not (s1 and s2 and s3):
            break
        c1 = sum(v * c for v, c in enumerate(flat_hist[:b1 + 1])) / s1
        c2 = sum(v * c for v, c in enumerate(flat_hist[b1 + 1:b2 + 1], b1 + 1)) / s2
        c3 = sum(v * c for v, c in enumerate(flat_hist[b2 + 1:], b2 + 1)) / s3
    else:
        b1 = int(0.5 * (c1 + c2))
        b2 = int(0.5 * (c2 + c3))
        s1 = sum(flat_hist[:b1 + 1])
        s2 = sum(flat_hist[b1 + 1:b2 + 1])
        s3 = n_flat - s1 - s2
        if (s1 >= n_flat * 0.04 and s2 >= n_flat * 0.04 and s3 >= n_flat * 0.04
                and c2 - c1 >= 44.0 and c3 - c2 >= 44.0):
            sse3 = (sum(c * (v - c1) ** 2 for v, c in enumerate(flat_hist[:b1 + 1]))
                    + sum(c * (v - c2) ** 2 for v, c in enumerate(flat_hist[b1 + 1:b2 + 1], b1 + 1))
                    + sum(c * (v - c3) ** 2 for v, c in enumerate(flat_hist[b2 + 1:], b2 + 1)))
            if sse3 < sse2 * 0.45:
                means = [c1, c2, c3]
                thresholds = [b1, b2]

    # construir capas acumuladas y validar que cada nivel más claro tenga zonas gruesas (no un halo antialias)
    erode_r = max(1, min(3, round(scale * 0.75)))
    erode_rw = erode_r * w
    while len(means) > 1:
        masks = [fg]
        for th in thresholds:
            prev = masks[-1]
            cur = bytearray(len(fg))
            for y in range(y0, y1):
                base = y * w
                for x in range(x0, x1):
                    i = base + x
                    # Otsu y k-means incluyen el bin th en la clase clara (hist[:th+1]); la oscura es estrictamente > th
                    if prev[i] and tone[i] > th:
                        cur[i] = 1
            masks.append(_without_specks(cur, w, h))
        drop = -1
        for k in range(len(means) - 1):
            lower, upper = masks[k], masks[k + 1]
            band_area = 0
            thick_area = 0
            for y in range(y0, y1):
                base = y * w
                can_y = y - erode_r >= y0 and y + erode_r < y1
                for x in range(x0, x1):
                    i = base + x
                    if lower[i] and not upper[i]:
                        band_area += 1
                        if can_y and x - erode_r >= x0 and x + erode_r < x1:
                            if (lower[i - 1] and not upper[i - 1]
                                    and lower[i + 1] and not upper[i + 1]
                                    and lower[i - w] and not upper[i - w]
                                    and lower[i + w] and not upper[i + w]
                                    and lower[i - erode_r] and not upper[i - erode_r]
                                    and lower[i + erode_r] and not upper[i + erode_r]
                                    and lower[i - erode_rw] and not upper[i - erode_rw]
                                    and lower[i + erode_rw] and not upper[i + erode_rw]):
                                thick_area += 1
            if band_area < fg_area * 0.04 or thick_area < max(10, fg_area * 0.015):
                drop = k
                break
        if drop < 0:
            # la capa más oscura puede ser fina (contorno), solo se le exige área mínima relevante
            top_area = masks[-1].count(1)
            if top_area < max(12, fg_area * 0.03):
                drop = len(means) - 2
        if drop < 0:
            break
        # fundir el nivel descartado con su vecino y recalcular su media real en el histograma
        thresholds.pop(drop)
        if not thresholds:
            return [(fg, None)]
        th = thresholds[0]
        s1 = sum(flat_hist[:th + 1])
        s2 = n_flat - s1
        if not s1 or not s2:
            return [(fg, None)]
        m1 = sum(v * c for v, c in enumerate(flat_hist[:th + 1])) / s1
        m2 = sum(v * c for v, c in enumerate(flat_hist[th + 1:], th + 1)) / s2
        if m2 - m1 < 48.0:
            return [(fg, None)]
        means = [m1, m2]

    # opacidades compuestas sin costuras: a_k = op_k + a_{k-1} * (1 - op_k) => op_k = 1 - (1 - a_k) / (1 - a_{k-1})
    alphas = [max(0.12, min(1.0, m / 255.0)) for m in means]
    if means[-1] >= 215.0:  # el tono más oscuro casi negro se lleva a opacidad 1 (contorno nítido)
        alphas[-1] = 1.0
    result = []
    prev_a = 0.0
    for mask, target_a in zip(masks, alphas):
        if prev_a >= 0.995:
            break
        op = 1.0 if target_a >= 0.995 else max(0.05, min(1.0, 1.0 - (1.0 - target_a) / (1.0 - prev_a)))
        result.append((mask, op))
        prev_a = target_a
    if len(result) <= 1:
        return [(fg, None)]
    return result


def _trace_mask(fg, w, h, x0, y0, x1, y1, sx, sy, tol, corner_min=2):
    """Recorre los bordes de la máscara fg como lazos cerrados, limpia escalones sin comerse esquinas, simplifica y
    emite el atributo d de un <path> con rectas (L) en esquinas y curvas cuadráticas (Q) en tramos curvos."""
    # aristas dirigidas con la figura a la derecha (horario fuera, antihorario en huecos)
    out = collections.defaultdict(list)
    for y in range(y0, y1):
        base = y * w
        row = fg[base:base + w]
        up = fg[base - w:base] if y > y0 else None
        dn = fg[base + w:base + 2 * w] if y + 1 < y1 else None
        for x in range(x0, x1):
            if not row[x]:
                continue
            if up is None or not up[x]:
                out[(x, y)].append((x + 1, y))
            if x + 1 >= x1 or not row[x + 1]:
                out[(x + 1, y)].append((x + 1, y + 1))
            if dn is None or not dn[x]:
                out[(x + 1, y + 1)].append((x, y + 1))
            if x <= x0 or not row[x - 1]:
                out[(x, y + 1)].append((x, y))

    paths = []
    while out:
        start = next(iter(out))
        loop, here, came = [start], start, None
        while True:
            ends = out[here]
            if came and len(ends) > 1:  # dos figuras que se tocan en una esquina: girar a la derecha, cada una aparte
                dx, dy = here[0] - came[0], here[1] - came[1]
                right = (here[0] - dy, here[1] + dx)
                nxt = right if right in ends else ends[0]
            else:
                nxt = ends[0]
            ends.remove(nxt)
            if not ends:
                del out[here]
            came, here = here, nxt
            if here == start:
                break
            loop.append(here)

        # quitar vértices colineales intermedios para quedarnos con los giros de 90° de la rejilla
        n_loop = len(loop)
        corners = [loop[i] for i in range(n_loop)
                   if (loop[i - 1][0] - loop[i][0]) * (loop[(i + 1) % n_loop][1] - loop[i][1])
                   != (loop[i - 1][1] - loop[i][1]) * (loop[(i + 1) % n_loop][0] - loop[i][0])]
        if len(corners) < 3:
            continue
        cleaned = _clean_loop(corners, x0, y0, corner_min)
        if len(cleaned) < 3:
            continue
        # limitar la tolerancia al grosor del propio lazo para no colapsar rayas de 1-2 px ni huecos de 1×1
        xs_c = [p[0] for p in cleaned]
        ys_c = [p[1] for p in cleaned]
        loop_tol = min(tol, min(max(xs_c) - min(xs_c), max(ys_c) - min(ys_c)) * 0.35)
        poly = _simplify_closed(cleaned, loop_tol)
        if len(poly) < 3:
            poly = cleaned
        # descartar solo lazos realmente degenerados (conservar huecos de 1×1 y rayas de 1 px)
        area2 = 0.0
        for i in range(len(poly)):
            ax, ay = poly[i]
            bx, by = poly[(i + 1) % len(poly)]
            area2 += ax * by - bx * ay
        if abs(area2) < 0.25:
            continue
        is_corner = _find_corners(poly, loop_tol)
        d = _path_d(poly, is_corner, sx, sy, loop_tol)
        if d:
            paths.append(d)
    return "".join(paths)


def _clean_loop(corners, x0, y0, corner_min=2):
    """Suaviza escalones cortos (diagonales y curvas, también al reescalar) sin comerse las esquinas de los lados
    rectos: un rectángulo exacto (4 vértices) o dos lados adyacentes >= corner_min conservan la esquina exacta."""
    m = len(corners)
    if m == 4:
        return [(ax - x0, ay - y0) for ax, ay in corners]
    lengths = [abs(corners[(i + 1) % m][0] - corners[i][0]) + abs(corners[(i + 1) % m][1] - corners[i][1])
               for i in range(m)]
    pts = []
    for i in range(m):
        ax, ay = corners[i]
        bx, by = corners[(i + 1) % m]
        cur_len = lengths[i]
        prev_len = lengths[i - 1]
        next_len = lengths[(i + 1) % m]
        if prev_len >= corner_min and cur_len >= corner_min:
            pts.append((ax - x0, ay - y0))
        if cur_len < corner_min:
            pts.append(((ax + bx) * 0.5 - x0, (ay + by) * 0.5 - y0))
        else:
            ux = (bx - ax) / cur_len
            uy = (by - ay) / cur_len
            if prev_len < corner_min:
                pts.append((ax + 0.5 * ux - x0, ay + 0.5 * uy - y0))
            if next_len < corner_min:
                pts.append((bx - 0.5 * ux - x0, by - 0.5 * uy - y0))
    # eliminar puntos duplicados consecutivos
    out = []
    for p in pts:
        if not out or abs(p[0] - out[-1][0]) > 1e-6 or abs(p[1] - out[-1][1]) > 1e-6:
            out.append(p)
    if len(out) > 1 and abs(out[0][0] - out[-1][0]) <= 1e-6 and abs(out[0][1] - out[-1][1]) <= 1e-6:
        out.pop()
    return out


def _simplify_closed(pts, tolerance):
    """Ramer-Douglas-Peucker sobre un polígono cerrado partiendo por los dos puntos más lejanos (diámetro), para que
    el vértice inicial arbitrario no parta un lado recto en dos."""
    n = len(pts)
    if n <= 3:
        return pts
    p0 = pts[0]
    a = max(range(n), key=lambda i: (pts[i][0] - p0[0]) ** 2 + (pts[i][1] - p0[1]) ** 2)
    pa = pts[a]
    b = max(range(n), key=lambda i: (pts[i][0] - pa[0]) ** 2 + (pts[i][1] - pa[1]) ** 2)
    if a == b:
        return pts[:3]
    if a > b:
        a, b = b, a
    chain1 = _simplify(pts[a:b + 1], tolerance)
    chain2 = _simplify(pts[b:] + pts[:a + 1], tolerance)
    poly = chain1[:-1] + chain2[:-1]
    # quitar vértices casi colineales residuales en los dos puntos de corte a y b
    changed = True
    while changed and len(poly) > 3:
        changed = False
        keep = []
        k = len(poly)
        for i in range(k):
            px, py = poly[i]
            ax, ay = poly[i - 1]
            bx, by = poly[(i + 1) % k]
            ab = math.hypot(bx - ax, by - ay)
            d = abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / ab if ab > 1e-9 else 0.0
            if d > tolerance * 0.5:
                keep.append(poly[i])
            else:
                changed = True
        if len(keep) >= 3:
            poly = keep
        else:
            break
    return poly


def _walk_point(poly, idx, step_dir, dist):
    """Punto a distancia dist desde poly[idx] caminando hacia delante (+1) o atrás (-1) por el perímetro."""
    n = len(poly)
    cx, cy = poly[idx]
    rem = dist
    i = idx
    for _ in range(n):
        j = (i + step_dir) % n
        nx, ny = poly[j]
        seg = math.hypot(nx - cx, ny - cy)
        if seg >= rem and seg > 1e-9:
            t = rem / seg
            return (cx + (nx - cx) * t, cy + (ny - cy) * t)
        rem -= seg
        cx, cy = nx, ny
        i = j
    return (cx, cy)


def _find_corners(poly, tol=1.0):
    """Distingue esquinas reales (giro marcado, irán con L) de vértices suaves (irán con curvas Q).
    Usa tres criterios: ángulo local, ángulo en un entorno de ~4 px (esquinas con bisel antialias) y desviación
    de la curva cuadrática (dos tramos rectos largos que se juntan en ángulo suave no deben abombarse)."""
    n = len(poly)
    if n <= 4:
        return [True] * n
    edge_lens = [math.hypot(poly[(i + 1) % n][0] - poly[i][0], poly[(i + 1) % n][1] - poly[i][1])
                 for i in range(n)]
    perim = sum(edge_lens)
    local_cos = []
    for i in range(n):
        ax, ay = poly[i - 1]
        px, py = poly[i]
        bx, by = poly[(i + 1) % n]
        v1x, v1y = px - ax, py - ay
        v2x, v2y = bx - px, by - py
        d1, d2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
        if d1 < 1e-9 or d2 < 1e-9:
            local_cos.append(1.0)
        else:
            c = (v1x * v2x + v1y * v2y) / (d1 * d2)
            local_cos.append(max(-1.0, min(1.0, c)))

    win = min(4.0, perim * 0.12)
    check_wide = perim > 20.0 and win >= 1.5
    max_pull = 1.6 * tol
    corners = [False] * n
    for i in range(n):
        if local_cos[i] <= 0.615:  # giro local >= ~52°: esquina nítida
            corners[i] = True
            continue
        # si redondear este vértice aparta la curva Q más de 1,6×tol, es encuentro entre dos rectas (p. ej. unión en Y)
        ax, ay = poly[i - 1]
        px, py = poly[i]
        bx, by = poly[(i + 1) % n]
        if 0.25 * math.hypot(px - 0.5 * (ax + bx), py - 0.5 * (ay + by)) > max_pull:
            corners[i] = True
            continue
        if check_wide and local_cos[i] <= local_cos[i - 1] and local_cos[i] <= local_cos[(i + 1) % n]:
            q1 = _walk_point(poly, i, -1, win)
            q2 = _walk_point(poly, i, 1, win)
            v1x, v1y = px - q1[0], py - q1[1]
            v2x, v2y = q2[0] - px, q2[1] - py
            d1, d2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
            if d1 > 1e-9 and d2 > 1e-9:
                c_wide = (v1x * v2x + v1y * v2y) / (d1 * d2)
                if c_wide <= 0.42:  # giro >= ~65° en 4 px: esquina suavizada por antialias
                    corners[i] = True
    return corners


def _path_d(poly, is_corner, sx, sy, tol=1.0):
    """Construye la cadena SVG 'M...L...Q...Z' a partir del polígono y sus marcas de esquina, escalando a (sx, sy)."""
    n = len(poly)
    pts = [(x * sx, y * sy) for x, y in poly]
    max_pull = 1.5 * tol * max(sx, sy)

    def fmt(p):
        return f"{_num(p[0])} {_num(p[1])}"

    def dist(a, b):
        return math.hypot(b[0] - a[0], b[1] - a[1])

    def lerp(a, b, t):
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

    cmds = []
    last = [None]

    def emit_l(p):
        s = fmt(p)
        if s != last[0]:
            cmds.append("L" + s)
            last[0] = s

    def emit_q(ctrl, end):
        se = fmt(end)
        if se == last[0]:
            return
        sc = fmt(ctrl)
        if sc == last[0] or sc == se:
            cmds.append("L" + se)
        else:
            cmds.append(f"Q{sc} {se}")
        last[0] = se

    # caso 1: lazo completamente curvo (sin esquinas, p. ej. un círculo u óvalo)
    if not any(is_corner):
        mids = [lerp(pts[i], pts[(i + 1) % n], 0.5) for i in range(n)]
        start = mids[-1]
        cmds.append("M" + fmt(start))
        last[0] = fmt(start)
        for i in range(n):
            emit_q(pts[i], mids[i])
        cmds.append("Z")
        return "".join(cmds) if len(cmds) > 2 else ""

    # caso 2: al menos una esquina -> rotar para empezar en una esquina
    first = is_corner.index(True)
    pts = pts[first:] + pts[:first]
    is_corner = is_corner[first:] + is_corner[:first]
    start = pts[0]
    cmds.append("M" + fmt(start))
    last[0] = fmt(start)
    for i in range(1, n):
        p = pts[i]
        if is_corner[i]:
            emit_l(p)
            continue
        prev_p = pts[i - 1]
        next_p = pts[(i + 1) % n]
        d_in = dist(prev_p, p)
        d_out = dist(p, next_p)
        if d_in < 1e-6 or d_out < 1e-6:
            continue
        # limitar las tangentes para que un tramo recto largo no se curve al entrar o salir de una curva pequeña
        s_in = min(d_in * 0.5, d_out * 1.5)
        s_out = min(d_out * 0.5, d_in * 1.5)
        a_pt = lerp(p, prev_p, s_in / d_in)
        b_pt = lerp(p, next_p, s_out / d_out)
        if is_corner[i - 1] and d_in <= 2.0 * d_out:
            if 0.5 * dist(p, lerp(prev_p, b_pt, 0.5)) <= max_pull:
                a_pt = prev_p
        if is_corner[(i + 1) % n] and d_out <= 2.0 * d_in:
            if 0.5 * dist(p, lerp(a_pt, next_p, 0.5)) <= max_pull:
                b_pt = next_p
        emit_l(a_pt)
        emit_q(p, b_pt)
    cmds.append("Z")
    return "".join(cmds) if len(cmds) > 2 else ""


def _bridge_diagonals(fg, w):
    """fg con un píxel de puente entre los que solo se tocan en diagonal: una raya de 1 px en escalera se partía en
    motas (motas y trazado van por 4 vecinos) y desaparecía."""
    last = len(fg) - w
    i = fg.find(1)
    while 0 <= i < last:
        x = i % w
        if x + 1 < w and fg[i + w + 1] and not fg[i + 1] and not fg[i + w]:
            fg[i + 1] = 1
        if x > 0 and fg[i + w - 1] and not fg[i - 1] and not fg[i + w]:
            fg[i + w] = 1
        i = fg.find(1, i + 1)
    return fg


def _content_box(pix):
    """Caja (x0, y0, x1, y1) con margen de lo que no es fondo (alfa, o gris frente a las esquinas) de un Pixmap gris;
    None si recortaría poco o el fondo es un degradado (entonces trace_svg trabaja con la imagen entera)."""
    w, h, n, s = pix.width, pix.height, pix.n, pix.samples
    ch = s[n - 1::n] if pix.alpha else s
    corners = sorted((ch[0], ch[w - 1], ch[(h - 1) * w], ch[w * h - 1]))
    if corners[3] - corners[0] > 40:
        return None
    bg = (corners[1] + corners[2]) // 2
    lut = bytes(1 if abs(v - bg) > 24 else 0 for v in range(256))  # 24: por encima del ruido de un JPG
    x0, y0, x1, y1 = w, h, 0, 0
    for y in range(h):
        row = ch[y * w:(y + 1) * w].translate(lut)
        a = row.find(1)
        if a >= 0:
            x0, x1 = min(x0, a), max(x1, row.rfind(1) + 1)
            y0, y1 = min(y0, y), y + 1
    if x1 <= x0:
        return None
    pad = max(3, (x1 - x0 + y1 - y0) // 30)  # margen de fondo: las esquinas del recorte siguen siendo fondo
    box = (max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad))
    if (box[2] - box[0]) * (box[3] - box[1]) > 0.6 * w * h:
        return None
    return box


def _otsu(counts):
    """Umbral de Otsu de un histograma: el que más separa las dos clases."""
    total = sum(counts)
    if not total:
        return 0
    sum_all, sum_low, weight_low, best, cut = sum(i * c for i, c in enumerate(counts)), 0, 0, -1.0, 0
    for i, c in enumerate(counts):
        weight_low += c
        if not weight_low or weight_low == total:
            continue
        sum_low += i * c
        mean_low, mean_high = sum_low / weight_low, (sum_all - sum_low) / (total - weight_low)
        between = weight_low * (total - weight_low) * (mean_low - mean_high) ** 2
        if between > best:
            best, cut = between, i
    return cut


def _without_specks(fg, w, h):
    """fg sin las manchas sueltas (ruido del JPEG, polvo del escaneo): las de menos del 0,5 % de la figura."""
    total = w * h
    seen = bytearray(total)
    parts = []
    for start in range(total):
        if not fg[start] or seen[start]:
            continue
        seen[start] = 1
        stack = [start]
        part = []
        while stack:
            i = stack.pop()
            part.append(i)
            x = i % w
            if x > 0:
                j = i - 1
                if fg[j] and not seen[j]:
                    seen[j] = 1
                    stack.append(j)
            if x + 1 < w:
                j = i + 1
                if fg[j] and not seen[j]:
                    seen[j] = 1
                    stack.append(j)
            j = i - w
            if j >= 0 and fg[j] and not seen[j]:
                seen[j] = 1
                stack.append(j)
            j = i + w
            if j < total and fg[j] and not seen[j]:
                seen[j] = 1
                stack.append(j)
        parts.append(part)
    keep = sum(len(p) for p in parts) * 0.005
    out = bytearray(total)
    for part in parts:
        if len(part) >= keep:
            for i in part:
                out[i] = 1
    return out


def _num(v):
    s = f"{v:.1f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _simplify(points, tolerance):
    """Ramer-Douglas-Peucker iterativo: los puntos que se apartan más de tolerance de la recta entre sus vecinos."""
    n = len(points)
    if n < 3:
        return list(points)
    keep = bytearray(n)
    keep[0] = 1
    keep[n - 1] = 1
    stack = [(0, n - 1)]
    while stack:
        lo, hi = stack.pop()
        if hi - lo < 2:
            continue
        ax, ay = points[lo]
        bx, by = points[hi]
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        far, at = -1.0, lo
        if length:
            inv = 1.0 / length
            for i in range(lo + 1, hi):
                px, py = points[i]
                d = abs(dx * (ay - py) - (ax - px) * dy) * inv
                if d > far:
                    far, at = d, i
        else:
            for i in range(lo + 1, hi):
                px, py = points[i]
                d = math.hypot(px - ax, py - ay)
                if d > far:
                    far, at = d, i
        if far > tolerance:
            keep[at] = 1
            stack.append((lo, at))
            stack.append((at, hi))
    return [points[i] for i in range(n) if keep[i]]


def icon_html(svg, alt="* * *"):
    """El SVG de trace_svg dentro del texto, ICON_HEIGHT de alto y su ancho en proporción (limitado a ICON_MAX_WIDTH
    bajando el alto en proporción para que una raya muy ancha no desborde la página)."""
    m = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg)
    height = ICON_HEIGHT
    width = height * float(m[1]) / max(float(m[2]), 1e-3) if m else height
    stretch = ""
    if width > ICON_MAX_WIDTH:
        height = height * ICON_MAX_WIDTH / width
        width = ICON_MAX_WIDTH
        if height < 0.1:  # una raya de 1 px quedaba por debajo de un píxel de pantalla (en e-ink no se ve): se engrosa
            height, stretch = 0.1, 'preserveAspectRatio="none" '
    h_str = f"{height:.2f}".rstrip("0").rstrip(".")
    return svg.replace("<svg ", f'<svg class="brk-icono" width="{width:.2f}em" height="{h_str}em" {stretch}'
                                f'role="img" aria-label="{html.escape(alt)}" ', 1)


