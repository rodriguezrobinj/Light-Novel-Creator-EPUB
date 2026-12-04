"""«Mostrar cambios» de la hoja web y la pestaña EPUB: el diff en JavaScript y lo quitado pintado en CSS."""
from lnc.editor import editor

# «Mostrar cambios» en Chromium (hoja web y pestaña EPUB), como editor.mark_changes: lo puesto con el resaltado
# lnc-change y lo quitado en un <span class="lnc-del"> vacío, que lo pinta tachado con ::after (el texto del
# párrafo no cambia). key: cómo se comparan las palabras (en el EPUB, sin la tipografía: comillas y rayas)
DIFF_JS = r"""
window.lncDiff = function (a, b, key) {  // [['add', posición en b, largo] | ['del', posición en b, texto]]
  key = key || function (t) { return t; };
  // las piezas de editor.WORDS: etiquetas, cada letra de chino o japonés, palabras y espacios
  var re = /<[^<>]*>|[⺀-鿿豈-﫿＀-￯]|[^\s<⺀-鿿豈-﫿＀-￯]+|\s+|</g;
  var x = a.match(re) || [], y = b.match(re) || [], i, j, pos = 0, out = [], last = null;
  // lo igual del principio y del final, fuera: una edición toca poco y la tabla de abajo crece con el cuadrado
  var head = 0;
  while (head < x.length && head < y.length && key(x[head]) === key(y[head])) { pos += y[head].length; head++; }
  var tail = 0;
  while (tail < x.length - head && tail < y.length - head &&
         key(x[x.length - 1 - tail]) === key(y[y.length - 1 - tail])) tail++;
  x = x.slice(head, x.length - tail); y = y.slice(head, y.length - tail);
  var n = x.length, m = y.length, L = [];
  // tope a la tabla LCS: un párrafo enorme disparaba OOM en Chromium
  if (n * m > 2000000) return m ? [['add', pos, y.join('').length]] : [];
  for (i = 0; i <= n; i++) L.push(new Int32Array(m + 1));
  for (i = n - 1; i >= 0; i--) for (j = m - 1; j >= 0; j--)
    L[i][j] = key(x[i]) === key(y[j]) ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  for (i = 0, j = 0; i < n || j < m;) {
    if (i < n && j < m && key(x[i]) === key(y[j])) { pos += y[j].length; i++; j++; last = null; }
    else if (i < n && (j >= m || L[i + 1][j] >= L[i][j + 1])) {  // lo quitado antes que lo puesto en su sitio
      if (x[i].trim()) {
        if (last && last[0] === 'del' && last[1] === pos) last[2] += x[i]; else out.push(last = ['del', pos, x[i]]);
      } else if (last && last[0] === 'del' && last[1] === pos) last[2] += x[i];
      i++;
    } else {
      if (last && last[0] === 'add') last[2] += y[j].length; else out.push(last = ['add', pos, y[j].length]);
      pos += y[j].length; j++;
    }
  }
  out.forEach(function (op) { if (op[0] === 'del') op[2] = op[2].trim(); });
  return out;
};
// Pinta los cambios de un grupo de párrafos (els) que vienen de un mismo texto before (null: todos nuevos): uno
// partido con Intro se compara entero, como editor.group_changes. Lo quitado, marcado en su sitio; devuelve los
// Range de lo puesto
window.lncPaintGroup = function (els, before, key) {
  function point(b, pos) {  // (nodo de texto, posición) del carácter pos de b
    var w = document.createTreeWalker(b, NodeFilter.SHOW_TEXT), n, from = 0, last = null;
    while ((n = w.nextNode())) { if (pos <= from + n.data.length) return [n, pos - from]; from += n.data.length; last = n; }
    return last ? [last, last.data.length] : null;
  }
  var added = [], texts = els.map(function (e) { return e.textContent; }), starts = [], at = 0;
  if (before === null || before === undefined) {
    els.forEach(function (e) { var r = document.createRange(); r.selectNodeContents(e); added.push(r); });
    return added;
  }
  texts.forEach(function (t) { starts.push(at); at += t.length + 1; });
  var joined = texts.join('\n');
  if (joined === before) return added;
  var ops = lncDiff(before, joined, key);
  ops.forEach(function (op) {
    if (op[0] !== 'add') return;
    els.forEach(function (e, k) {
      var a = Math.max(op[1], starts[k]), z = Math.min(op[1] + op[2], starts[k] + texts[k].length);
      if (z <= a || !joined.slice(a, z).trim()) return;
      var p = point(e, a - starts[k]), q = point(e, z - starts[k]);
      if (p && q) { var r = document.createRange(); r.setStart(p[0], p[1]); r.setEnd(q[0], q[1]); added.push(r); }
    });
  });
  ops.filter(function (op) { return op[0] === 'del' && op[2]; }).reverse().forEach(function (op) {  // de atrás adelante
    var k = els.length - 1;
    while (k > 0 && op[1] < starts[k]) k--;
    var b = els[k], p = point(b, Math.min(op[1] - starts[k], texts[k].length)), mark = document.createElement('span');
    mark.className = 'lnc-del'; mark.setAttribute('contenteditable', 'false'); mark.setAttribute('data-del', op[2]);
    if (!p) { b.appendChild(mark); return; }
    // sin vaciar el nodo de texto que recuerda el deshacer de Chromium: en un borde no se parte, y al partir se
    // queda con la primera mitad (normalize la vuelve a juntar en él)
    var node = p[0], at = p[1];
    if (at > 0 && at < node.data.length) node.splitText(at);
    node.parentNode.insertBefore(mark, at === 0 ? node : node.nextSibling);
  });
  return added;
};
window.lncText = function (code) {  // texto del HTML de un párrafo, como lo enseña Chromium (null sigue null)
  if (code === null || code === undefined) return null;
  // en un documento aparte y como HTML: en la página (XHTML), un fallo de XML sacaba «parsererror» encima de todo
  return new DOMParser().parseFromString('<body>' + code + '</body>', 'text/html').body.textContent;
};
window.lncClearDiff = function (root) {  // quita las marcas de lo quitado y junta el texto que partieron
  var marks = root.querySelectorAll('.lnc-del'), parents = new Set();
  marks.forEach(function (m) { parents.add(m.parentNode); m.remove(); });
  parents.forEach(function (p) { p.normalize(); });
};
"""


DEL_CSS = (".lnc-del::after { content: attr(data-del); background: %s; text-decoration: line-through; "
           "margin: 0 0.2em; padding: 0 0.1em; font-style: normal; text-indent: 0; }"  # fondo rojo, como GitHub
           # párrafos quitados enteros: en su propia línea encima (o debajo) del que los seguía, como en la hoja
           "[data-lnc-above]::before, [data-lnc-below]::after { display: block; width: fit-content; "
           "background: %s; text-decoration: line-through; font-size: 0.85em; font-style: normal; font-weight: normal; "
           "text-indent: 0; text-align: left; padding: 0 0.2em; } "
           "[data-lnc-above]::before { content: attr(data-lnc-above); margin-bottom: 0.2em; } "
           "[data-lnc-below]::after { content: attr(data-lnc-below); margin-top: 0.2em; } "
           # la ilustración o el separador puestos: recuadrados de verde, como en la hoja
           ".lnc-obj[data-lnc-added] img, .lnc-break[data-lnc-added] { outline: 3px solid %s; outline-offset: 2px; }")


def gone_css(pieces, color, dark=False, image_of=None):
    """Valor de content: del CSS con lo quitado entero (editor.removed_pieces) si lleva ilustraciones o
    separadores: la fila entera pintada como en la hoja (editor.paint_pieces), en PNG dentro del CSS: con texto
    y una imagen juntos, el fondo rojo del CSS asomaba alrededor de la imagen. dark: el modo oscuro de la hoja
    web (webview.SHEET_DARK), con su letra clara. image_of(número): la imagen de cada una. "" sin ellas."""
    pieces = [p if isinstance(p, str) else (image, p[1]) if (image := image_of and image_of(p[0])) is not None
              else p[1] for p in pieces]
    if all(isinstance(p, str) for p in pieces):
        return ""
    ink = "#ececec" if dark else "#000000"
    from PySide6.QtCore import QBuffer, QIODevice, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    key = (tuple(p if isinstance(p, str) else p[0].cacheKey() for p in pieces), color, ink)
    if key not in _GONE:
        font = QFont("Segoe UI")
        font.setPixelSize(16)  # una imagen no sigue el zoom de la hoja web: letra fija
        width = 480  # cabe en la columna de la hoja web (una imagen en content no se encoge con ella)
        row = QImage(width, round(editor.row_height(pieces, font)), QImage.Format.Format_ARGB32_Premultiplied)
        row.fill(Qt.GlobalColor.transparent)
        painter = QPainter(row)
        boxes = editor.paint_pieces(painter, 0, row.height(), pieces, font, width, color, QColor(ink),
                                    image_of=lambda image: image)  # ya son imágenes
        painter.end()
        row = row.copy(0, 0, max(1, round(max(box.right() for box, _ in boxes))) if boxes else 1, row.height())
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        row.save(buffer, "PNG")
        if len(_GONE) > 200:
            _GONE.clear()
        _GONE[key] = 'url("data:image/png;base64,%s")' % bytes(buffer.data().toBase64()).decode()
    return _GONE[key]


_GONE = {}  # (piezas, color, tinta) -> su url() de gone_css: se pide en cada cambio con «Mostrar cambios»
